"""Edit operations: the ONLY way to mutate a timeline.

An op either applies cleanly (validated) or the whole batch is rejected --
there is no half-applied state. That is what makes undo, diffing and
incremental rendering possible.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Callable

from .models import (
    KIND_TO_TRACK,
    AssetMeta,
    CaptionCue,
    Clip,
    Duck,
    TextStyle,
    Timeline,
    Track,
)
from .time import TICKS
from .validate import Issue, validate_timeline


class OpError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class OpContext:
    assets: dict[str, AssetMeta] = field(default_factory=dict)
    id_factory: Callable[[str], str] | None = None
    _counter: int = 0

    def new_id(self, prefix: str = "c") -> str:
        if self.id_factory is not None:
            return self.id_factory(prefix)
        self._counter += 1
        return f"{prefix}_{uuid.uuid4().hex[:10]}"


@dataclass
class ApplyResult:
    ok: bool
    timeline: Timeline | None
    issues: list[Issue]
    changed: list[str]
    version: int

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "version": self.version,
            "changed": self.changed,
            "issues": [i.to_dict() for i in self.issues],
        }


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _track(tl: Timeline, track_id: str) -> Track:
    for t in tl.tracks:
        if t.id == track_id:
            return t
    raise OpError("TRACK_NOT_FOUND", f"track not found: {track_id}")


def _clip(tl: Timeline, clip_id: str) -> tuple[Track, Clip]:
    for t in tl.tracks:
        for c in t.clips:
            if c.id == clip_id:
                return t, c
    raise OpError("CLIP_NOT_FOUND", f"clip not found: {clip_id}")


def _default_kind(track_type: str) -> str:
    return {
        "video": "video",
        "overlay": "title",
        "voice": "voice",
        "music": "music",
        "sfx": "sfx",
    }[track_type]


def _append_start(track: Track) -> int:
    return max((c.tl_start + c.tl_dur for c in track.clips), default=0)


def _ensure_overlay(tl: Timeline) -> Track:
    for t in tl.tracks:
        if t.type == "overlay":
            return t
    t = Track(id="v2", type="overlay", z=10)
    tl.tracks.append(t)
    return t


def _require_asset(ctx: OpContext, asset_id: str) -> AssetMeta:
    if asset_id not in ctx.assets:
        raise OpError("ASSET_NOT_FOUND", f"asset not found: {asset_id}")
    return ctx.assets[asset_id]


def _original_sound(tl: Timeline, track: Track, clip: Clip) -> Clip | None:
    """Only the reserved original/live_* clips follow a picture edit."""
    if track.type != "video" or not clip.id.startswith("c_"):
        return None
    sound_id = "live_" + clip.id.removeprefix("c_")
    return next((c for t in tl.tracks if t.id == "original" and t.type == "sfx"
                 for c in t.clips if c.id == sound_id), None)


def _timing_target(tl: Timeline, clip_id: str) -> tuple[Track, Clip, Clip | None]:
    track, clip = _clip(tl, clip_id)
    if track.id == "original" and track.type == "sfx" and clip.id.startswith("live_"):
        raise OpError("SYNC_LINKED", f"edit c_{clip.id.removeprefix('live_')} to keep {clip.id} in sync")
    return track, clip, _original_sound(tl, track, clip)


def _align_sound(sound: Clip, picture: Clip) -> None:
    sound.tl_start = picture.tl_start
    sound.src_in, sound.src_out = picture.src_in, picture.src_out
    sound.tl_dur_ticks = None
    # Very short trims can be shorter than the two original edge fades.
    fades = sound.fade_in + sound.fade_out
    if 0 < sound.tl_dur < fades:
        sound.fade_in = round(sound.fade_in * sound.tl_dur / fades)
        sound.fade_out = sound.tl_dur - sound.fade_in


def _require_unlinked(sound: Clip | None) -> None:
    if sound is not None:
        raise OpError("SYNC_LINKED", f"remove {sound.id} first to change the picture source or speed")


# --------------------------------------------------------------------------
# handlers
# --------------------------------------------------------------------------

def op_insert(tl: Timeline, op: dict, ctx: OpContext) -> list[Issue]:
    track = _track(tl, op["track"])
    kind = op.get("kind") or _default_kind(track.type)
    if KIND_TO_TRACK.get(kind) != track.type:
        raise OpError(
            "KIND_TRACK_MISMATCH",
            f"{kind} clip cannot live on {track.type} track",
        )

    if kind == "title":
        text = (op.get("text") or "").strip()
        if not text:
            raise OpError("TITLE_NO_TEXT", "title clip needs text")
        dur = int(op.get("tl_dur_ticks") or op.get("dur_ticks") or 0)
        if dur <= 0:
            raise OpError("BAD_DURATION", "title clip needs tl_dur_ticks > 0")
        clip = Clip(
            id=ctx.new_id("c"),
            kind="title",
            tl_start=int(op.get("tl_start") or _append_start(track)),
            tl_dur_ticks=dur,
            text=text,
            style=TextStyle(**(op.get("style") or {})),
        )
        track.clips.append(clip)
        return []

    asset = _require_asset(ctx, op["asset_id"])
    if asset.kind == "doc":
        raise OpError("BAD_ASSET", "documents must be converted to images/video first")

    src_in = int(op.get("src_in") or 0)
    src_out = op.get("src_out")
    if src_out is None:
        if asset.kind == "image":
            raise OpError("NO_SRC_OUT", "image clips need an explicit src_out")
        src_out = asset.duration_ticks
    src_out = int(src_out)
    if src_in < 0 or src_out <= src_in:
        raise OpError("BAD_SRC_RANGE", f"invalid source range {src_in}..{src_out}")
    if asset.kind in ("video", "audio") and asset.duration_ticks > 0:
        if src_out > asset.duration_ticks + 1:
            raise OpError(
                "SRC_OUT_OF_BOUNDS",
                f"src_out {src_out} > asset duration {asset.duration_ticks}",
            )

    clip = Clip(
        id=str(op.get("id") or ctx.new_id("c")),
        kind=kind,  # type: ignore[arg-type]
        asset_id=asset.id,
        src_in=src_in,
        src_out=src_out,
        tl_start=int(op.get("tl_start") if op.get("tl_start") is not None else _append_start(track)),
        speed=float(op.get("speed") or 1.0),
    )
    track.clips.append(clip)
    return []


def op_remove(tl: Timeline, op: dict, ctx: OpContext) -> list[Issue]:
    track, clip = _clip(tl, op["clip"])
    sound = _original_sound(tl, track, clip)
    if sound is not None:
        tl.track("original").clips.remove(sound)
    track.clips.remove(clip)
    return []


def op_move(tl: Timeline, op: dict, ctx: OpContext) -> list[Issue]:
    _, clip, sound = _timing_target(tl, op["clip"])
    start = int(op["tl_start"])
    if start < 0:
        raise OpError("NEGATIVE_START", "tl_start < 0")
    clip.tl_start = start
    if sound is not None:
        sound.tl_start = start
    return []


def op_trim(tl: Timeline, op: dict, ctx: OpContext) -> list[Issue]:
    _, clip, sound = _timing_target(tl, op["clip"])
    if clip.kind == "title":
        if "tl_dur_ticks" in op:
            clip.tl_dur_ticks = int(op["tl_dur_ticks"])
        return []
    if "src_in" in op:
        clip.src_in = int(op["src_in"])
    if "src_out" in op:
        clip.src_out = int(op["src_out"])
    if clip.src_out is None or clip.src_out <= clip.src_in:
        raise OpError("BAD_SRC_RANGE", "src_out <= src_in after trim")
    if sound is not None:
        _align_sound(sound, clip)
    return []


def op_split(tl: Timeline, op: dict, ctx: OpContext) -> list[Issue]:
    track, clip, sound = _timing_target(tl, op["clip"])
    at = int(op["at_tl_ticks"])
    offset = at - clip.tl_start
    if offset <= 0 or offset >= clip.tl_dur:
        raise OpError("SPLIT_OUT_OF_RANGE", "split point outside clip")
    if clip.kind == "title":
        right = clip.model_copy(deep=True)
        right.id = ctx.new_id("c")
        right.tl_start = at
        right.tl_dur_ticks = clip.tl_dur - offset
        clip.tl_dur_ticks = offset
        track.clips.append(right)
        return []

    right = clip.model_copy(deep=True)
    right.id = ctx.new_id("c")
    right.tl_start = at
    right.transition = "cut"
    right.cutaways = []
    left_cuts = []
    for cut in clip.cutaways:
        if cut.offset < offset:
            left_cuts.append(cut.model_copy(update={"duration": min(cut.duration, offset - cut.offset)}))
        if cut.offset + cut.duration > offset:
            elapsed = max(0, offset - cut.offset)
            right.cutaways.append(cut.model_copy(update={"offset": max(0, cut.offset - offset),
                "src_in": cut.src_in + elapsed, "duration": cut.duration - elapsed}))
    clip.cutaways = left_cuts
    if clip.tl_dur_ticks is not None:
        right.tl_dur_ticks = clip.tl_dur - offset
        clip.tl_dur_ticks = offset
    right.src_in = clip.src_in + round(offset * clip.speed)
    clip.src_out = right.src_in
    if clip.kind in ("video", "image"):
        # The new edit point is continuous. Only the original outer
        # edges fade, shortened if the split falls inside either fade.
        clip.fade_out = right.fade_in = 0
        clip.fade_in = min(clip.fade_in, clip.tl_dur)
        right.fade_out = min(right.fade_out, right.tl_dur)
    track.clips.append(right)
    if sound is not None:
        if not right.id.startswith("c_"):
            right.id = f"c_{right.id}"
        other = sound.model_copy(deep=True)
        other.id = "live_" + right.id.removeprefix("c_")
        # The cut is continuous. Keep only the outer edge fades.
        sound.fade_out = other.fade_in = 0
        _align_sound(sound, clip)
        _align_sound(other, right)
        tl.track("original").clips.append(other)
    return []


def op_set_speed(tl: Timeline, op: dict, ctx: OpContext) -> list[Issue]:
    track, clip = _clip(tl, op["clip"])
    if clip.kind not in ("video", "image"):
        raise OpError("BAD_SPEED_TARGET", "speed only applies to video/image clips")
    speed = float(op["speed"])
    if not (0.25 <= speed <= 4.0):
        raise OpError("BAD_SPEED", "speed must be within [0.25, 4.0]")
    if speed != 1:
        _require_unlinked(_original_sound(tl, track, clip))
    clip.speed = speed
    return []


def op_set_transform(tl: Timeline, op: dict, ctx: OpContext) -> list[Issue]:
    _, clip = _clip(tl, op["clip"])
    for key in ("scale", "x", "y", "rotate"):
        if key in op:
            setattr(clip.transform, key, float(op[key]))
    return []


def op_set_opacity(tl: Timeline, op: dict, ctx: OpContext) -> list[Issue]:
    _, clip = _clip(tl, op["clip"])
    value = float(op["opacity"])
    if not (0.0 <= value <= 1.0):
        raise OpError("BAD_OPACITY", "opacity must be within [0,1]")
    clip.opacity = value
    return []


def op_add_title(tl: Timeline, op: dict, ctx: OpContext) -> list[Issue]:
    track = _ensure_overlay(tl)
    merged = dict(op)
    merged["track"] = track.id
    merged["kind"] = "title"
    merged.setdefault("tl_start", _append_start(track))
    return op_insert(tl, merged, ctx)


def op_update_title(tl: Timeline, op: dict, ctx: OpContext) -> list[Issue]:
    _, clip = _clip(tl, op["clip"])
    if clip.kind != "title":
        raise OpError("NOT_TITLE", "clip is not a title")
    if "text" in op:
        clip.text = str(op["text"])
    if "style" in op and op["style"]:
        base = clip.style.model_dump() if clip.style else TextStyle().model_dump()
        base.update(op["style"])
        clip.style = TextStyle(**base)
    return []


def op_add_caption(tl: Timeline, op: dict, ctx: OpContext) -> list[Issue]:
    text = (op.get("text") or "").strip()
    if not text:
        raise OpError("EMPTY_CAPTION", "caption text is empty")
    start = int(op["start"])
    end = int(op["end"])
    if end <= start:
        raise OpError("BAD_CUE_RANGE", "caption end <= start")
    cue = CaptionCue(id=ctx.new_id("cue"), text=text, start=start, end=end)
    tl.captions.cues.append(cue)
    return []


def _cue(tl: Timeline, cue_id: str) -> CaptionCue:
    for cue in tl.captions.cues:
        if cue.id == cue_id:
            return cue
    raise OpError("CUE_NOT_FOUND", f"caption cue not found: {cue_id}")


def op_update_caption(tl: Timeline, op: dict, ctx: OpContext) -> list[Issue]:
    cue = _cue(tl, op["cue"])
    if "text" in op:
        text = (op.get("text") or "").strip()
        if not text:
            raise OpError("EMPTY_CAPTION", "use remove_caption to drop a caption")
        cue.text = text
    cue.start = int(op.get("start", cue.start))
    cue.end = int(op.get("end", cue.end))
    if cue.end <= cue.start:
        raise OpError("BAD_CUE_RANGE", "caption end <= start")
    return []


def op_remove_caption(tl: Timeline, op: dict, ctx: OpContext) -> list[Issue]:
    tl.captions.cues.remove(_cue(tl, op["cue"]))
    return []


def op_set_transition(tl: Timeline, op: dict, ctx: OpContext) -> list[Issue]:
    track, clip = _clip(tl, op["clip"])
    if track.type != "video" or op.get("transition") not in ("cut", "dissolve"):
        raise OpError("BAD_TRANSITION", "use cut or dissolve on the incoming picture clip")
    clip.transition = op["transition"]
    return []


def op_set_gain(tl: Timeline, op: dict, ctx: OpContext) -> list[Issue]:
    if "track" in op:
        track = _track(tl, op["track"])
        for clip in track.clips:
            clip.gain_db = float(op["db"])
        return []
    _, clip = _clip(tl, op["clip"])
    clip.gain_db = float(op["db"])
    return []


def op_set_fade(tl: Timeline, op: dict, ctx: OpContext) -> list[Issue]:
    _, clip = _clip(tl, op["clip"])
    if "fade_in" in op:
        clip.fade_in = int(op["fade_in"])
    if "fade_out" in op:
        clip.fade_out = int(op["fade_out"])
    return []


def op_duck(tl: Timeline, op: dict, ctx: OpContext) -> list[Issue]:
    track = _track(tl, op["track"])
    for clip in track.clips:
        clip.duck = Duck(under=op.get("under", "a1"), db=float(op.get("db", -16)))
    return []


def op_mute(tl: Timeline, op: dict, ctx: OpContext) -> list[Issue]:
    if "track" in op:
        _track(tl, op["track"]).muted = bool(op.get("muted", True))
        return []
    _, clip = _clip(tl, op["clip"])
    clip.muted = bool(op.get("muted", True))
    return []


def op_replace_asset(tl: Timeline, op: dict, ctx: OpContext) -> list[Issue]:
    track, clip = _clip(tl, op["clip"])
    asset = _require_asset(ctx, op["asset_id"])
    sound = _original_sound(tl, track, clip)
    speed = float(op.get("speed", 1.0))
    if asset.id != clip.asset_id or speed != 1:
        _require_unlinked(sound)
    kind = "video" if asset.kind == "video" else "image"
    if KIND_TO_TRACK.get(kind) != track.type:
        raise OpError("KIND_TRACK_MISMATCH", "replacement asset does not fit the track")
    keep = clip.tl_dur
    clip.asset_id = asset.id
    clip.kind = kind  # type: ignore[assignment]
    if "src_in" in op:
        clip.src_in = int(op["src_in"])
    if "src_out" in op:
        clip.src_out = int(op["src_out"])
    # the old source's speed (e.g. slowed to fill a slot) means nothing for the new one
    clip.speed = speed
    if clip.src_out is None or clip.src_out <= clip.src_in:
        raise OpError("BAD_SRC_RANGE", "replace_asset needs src_out > src_in")
    if asset.kind == "video" and asset.duration_ticks and clip.src_out > asset.duration_ticks + 1:
        raise OpError("SRC_OUT_OF_BOUNDS", f"src_out {clip.src_out} > asset duration {asset.duration_ticks}")
    # a still holds for the range asked for (or its old slot); a video lasts as long as its source range
    clip.tl_dur_ticks = (clip.src_out - clip.src_in if "src_out" in op else keep) if kind == "image" else None
    if sound is not None:
        _align_sound(sound, clip)
    return []


def op_set_track_order(tl: Timeline, op: dict, ctx: OpContext) -> list[Issue]:
    _track(tl, op["track"]).z = int(op["z"])
    return []


HANDLERS: dict[str, Callable[[Timeline, dict, OpContext], list[Issue]]] = {
    "insert": op_insert,
    "remove": op_remove,
    "move": op_move,
    "trim": op_trim,
    "split": op_split,
    "set_speed": op_set_speed,
    "set_transform": op_set_transform,
    "set_opacity": op_set_opacity,
    "add_title": op_add_title,
    "update_title": op_update_title,
    "add_caption": op_add_caption,
    "update_caption": op_update_caption,
    "remove_caption": op_remove_caption,
    "set_gain": op_set_gain,
    "set_transition": op_set_transition,
    "set_fade": op_set_fade,
    "duck": op_duck,
    "mute": op_mute,
    "replace_asset": op_replace_asset,
    "set_track_order": op_set_track_order,
}


# --------------------------------------------------------------------------
# entry point
# --------------------------------------------------------------------------

def apply_ops(
    tl: Timeline,
    ops: list[dict],
    ctx: OpContext,
    expected_version: int | None = None,
) -> ApplyResult:
    if expected_version is not None and expected_version != tl.version:
        return ApplyResult(
            ok=False,
            timeline=None,
            issues=[
                Issue(
                    "TIMELINE_VERSION_CONFLICT",
                    "error",
                    f"expected version {expected_version}, current {tl.version}",
                )
            ],
            changed=[],
            version=tl.version,
        )
    if not ops:
        return ApplyResult(True, tl.model_copy(deep=True), [], [], tl.version)

    new = tl.model_copy(deep=True)
    issues: list[Issue] = []
    changed: list[str] = []

    for index, op in enumerate(ops):
        name = op.get("op")
        handler = HANDLERS.get(name)  # type: ignore[arg-type]
        if handler is None:
            issues.append(Issue("UNKNOWN_OP", "error", f"unknown op at {index}: {name!r}"))
            break
        try:
            issues.extend(handler(new, op, ctx))
        except OpError as exc:
            issues.append(Issue(exc.code, "error", f"op {index} ({name}): {exc.message}"))
            break
        except (KeyError, TypeError, ValueError) as exc:
            issues.append(Issue("OP_FAILED", "error", f"op {index} ({name}): {exc}"))
            break
        if op.get("clip"):
            changed.append(op["clip"])

    if any(i.severity == "error" for i in issues):
        return ApplyResult(False, None, issues, [], tl.version)

    new.compute_duration()
    # an edit is judged by the errors it adds: problems that were already on the
    # timeline are reported as warnings so they do not block unrelated fixes
    before = {(i.code, i.clip, i.track) for i in validate_timeline(tl, ctx.assets) if i.severity == "error"}
    for issue in validate_timeline(new, ctx.assets):
        if issue.severity == "error" and (issue.code, issue.clip, issue.track) in before:
            issue = Issue(issue.code, "warning", f"already on the timeline before this edit: {issue.message}",
                          issue.clip, issue.track)
        issues.append(issue)
    if any(i.severity == "error" for i in issues):
        return ApplyResult(False, None, issues, [], tl.version)

    new.version = tl.version + 1
    return ApplyResult(True, new, issues, sorted(set(changed)), new.version)
