"""Timeline validation. Errors block a commit; warnings ride along."""

from __future__ import annotations

from dataclasses import dataclass

from .models import KIND_TO_TRACK, AssetMeta, Timeline
from .time import TICKS


@dataclass
class Issue:
    code: str
    severity: str  # "error" | "warning"
    message: str
    clip: str | None = None
    track: str | None = None

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "clip": self.clip,
            "track": self.track,
        }


def _err(code: str, msg: str, clip: str | None = None, track: str | None = None) -> Issue:
    return Issue(code, "error", msg, clip, track)


def _warn(code: str, msg: str, clip: str | None = None, track: str | None = None) -> Issue:
    return Issue(code, "warning", msg, clip, track)


def validate_timeline(tl: Timeline, assets: dict[str, AssetMeta]) -> list[Issue]:
    issues: list[Issue] = []

    if not tl.tracks:
        issues.append(_err("NO_TRACKS", "timeline has no tracks"))
        return issues

    track_ids = [t.id for t in tl.tracks]
    if len(track_ids) != len(set(track_ids)):
        issues.append(_err("DUP_TRACK_ID", "duplicate track id"))

    clip_ids: set[str] = set()
    total_end = 0

    for track in tl.tracks:
        if track.type not in ("video", "overlay", "voice", "music", "sfx"):
            issues.append(_err("BAD_TRACK_TYPE", f"unknown track type {track.type}", track=track.id))

        prev_end = None
        ordered = sorted(track.clips, key=lambda c: c.tl_start)
        for clip in ordered:
            if clip.id in clip_ids:
                issues.append(_err("DUP_CLIP_ID", f"duplicate clip id {clip.id}", clip.id))
            clip_ids.add(clip.id)

            issues.extend(_validate_clip(track, clip, assets))

            if prev_end is not None and clip.tl_start < prev_end:
                issues.append(
                    _err(
                        "OVERLAP",
                        f"clip starts at {clip.tl_start} but previous ends at {prev_end}",
                        clip.id,
                        track.id,
                    )
                )
            prev_end = max(prev_end or 0, clip.tl_start + clip.tl_dur)
            total_end = max(total_end, clip.tl_start + clip.tl_dur)

    issues.extend(validate_cutaways(tl, assets))
    issues.extend(validate_sync(tl, assets))
    issues.extend(_validate_captions(tl))
    if tl.captions.enabled:
        for cue in tl.captions.cues:
            total_end = max(total_end, cue.end)

    if total_end <= 0:
        issues.append(_err("EMPTY_TIMELINE", "timeline has no duration"))

    # duration drift is a warning: ops keep it authoritative, but a stale
    # caller may hand us a timeline that was not recomputed.
    if tl.duration_ticks and abs(tl.duration_ticks - total_end) > 1:
        issues.append(
            _warn(
                "DURATION_DRIFT",
                f"duration_ticks={tl.duration_ticks} but content ends at {total_end}",
            )
        )
    return issues


def _validate_clip(track, clip, assets) -> list[Issue]:
    out: list[Issue] = []
    expected = KIND_TO_TRACK.get(clip.kind)
    if expected != track.type:
        out.append(
            _err(
                "KIND_TRACK_MISMATCH",
                f"{clip.kind} clip cannot live on {track.type} track",
                clip.id,
                track.id,
            )
        )
        return out

    if clip.tl_start < 0:
        out.append(_err("NEGATIVE_START", "tl_start < 0", clip.id, track.id))
    if clip.tl_dur <= 0:
        out.append(_err("ZERO_DURATION", "clip duration <= 0", clip.id, track.id))

    if clip.kind == "title":
        if not clip.text:
            out.append(_err("TITLE_NO_TEXT", "title clip has no text", clip.id))
        if clip.tl_dur < 2 * TICKS:
            out.append(_warn("TITLE_SHORT", f"title {clip.tl_dur / TICKS:.2f}s < 2s", clip.id))
        return out

    if not clip.asset_id:
        out.append(_err("NO_ASSET", "clip has no asset_id", clip.id))
        return out
    if clip.asset_id not in assets:
        out.append(_err("MISSING_ASSET", f"asset not found: {clip.asset_id}", clip.id))
        return out

    asset = assets[clip.asset_id]
    if clip.kind in ("video", "image") and asset.kind not in ("video", "image"):
        out.append(_err("BAD_ASSET_KIND", f"{clip.kind} clip needs visual asset", clip.id))
    if clip.kind in ("voice", "music", "sfx") and asset.kind != "audio":
        out.append(_err("BAD_ASSET_KIND", f"{clip.kind} clip needs audio asset", clip.id))
    if clip.src_in < 0:
        out.append(_err("NEGATIVE_SRC", "src_in < 0", clip.id))
    if clip.src_out is None:
        out.append(_err("NO_SRC_OUT", "src_out is required for media clips", clip.id))
        return out
    if clip.src_out <= clip.src_in:
        out.append(_err("BAD_SRC_RANGE", "src_out <= src_in", clip.id))
    if asset.kind in ("video", "audio") and asset.duration_ticks > 0:
        if clip.src_out > asset.duration_ticks + 1:
            out.append(
                _err(
                    "SRC_OUT_OF_BOUNDS",
                    f"src_out {clip.src_out} > asset duration {asset.duration_ticks}",
                    clip.id,
                )
            )
    if clip.speed <= 0:
        out.append(_err("BAD_SPEED", "speed must be > 0", clip.id))
    if not (0.0 <= clip.opacity <= 1.0):
        out.append(_err("BAD_OPACITY", "opacity outside [0,1]", clip.id))
    if clip.fade_in < 0 or clip.fade_out < 0:
        out.append(_err("BAD_FADE", "fade must be >= 0", clip.id))
    if clip.fade_in + clip.fade_out > clip.tl_dur:
        out.append(_err("FADE_TOO_LONG", "fades longer than clip", clip.id, track.id))
    if not (-60.0 <= clip.gain_db <= 12.0):
        out.append(_err("BAD_GAIN", "gain_db outside [-60, 12]", clip.id))
    return out


def _validate_captions(tl: Timeline) -> list[Issue]:
    out: list[Issue] = []
    if not tl.captions.enabled:
        return out
    style = tl.captions.style
    seen: set[str] = set()
    prev_end = None
    for cue in sorted(tl.captions.cues, key=lambda c: c.start):
        if cue.id in seen:
            out.append(_err("DUP_CUE_ID", f"duplicate caption cue id {cue.id}"))
        seen.add(cue.id)
        if cue.start < 0 or cue.end <= cue.start:
            out.append(_err("BAD_CUE_RANGE", f"caption cue {cue.id} has invalid range"))
        dur = cue.end - cue.start
        if dur < TICKS // 2 or dur > 6 * TICKS:
            out.append(
                _warn("CUE_DURATION", f"caption cue {cue.id} is {dur / TICKS:.2f}s (expected 0.5-6s)")
            )
        if prev_end is not None and cue.start < prev_end:
            out.append(_warn("CUE_OVERLAP", f"caption cue {cue.id} overlaps the previous one"))
        prev_end = cue.end
        max_chars = style.max_chars_per_line * style.max_lines
        if len(cue.text) > max_chars:
            out.append(
                _err(
                    "CUE_TOO_LONG",
                    f"caption cue {cue.id} has {len(cue.text)} chars > {max_chars}",
                )
            )
    return out


def validate_sync(tl: Timeline, assets: dict[str, AssetMeta]) -> list[Issue]:
    """Check the original sound pairs created by score_timeline, including muted takes.

    Picture and sound have distinct asset IDs for the same file. A picture may
    intentionally have no original sound, so the sound side defines the link.
    """
    pictures = {clip.id: clip for _, clip in tl.video_clips()}
    issues: list[Issue] = []
    for track, sound in tl.audio_clips():
        if track.id != "original" or track.type != "sfx" or not sound.id.startswith("live_"):
            continue
        ref = "c_" + sound.id.removeprefix("live_")
        picture = pictures.get(ref)
        video = assets.get(picture.asset_id) if picture and picture.asset_id else None
        audio = assets.get(sound.asset_id) if sound.asset_id else None
        if (not picture or picture.kind != "video" or not video or video.kind != "video"
                or not video.has_audio or not audio or audio.kind != "audio" or sound.kind != "sfx"
                or not video.path or audio.path != video.path):
            issues.append(_err("SYNC_SOURCE", f"{sound.id} needs its original video {ref} with audio",
                               sound.id, track.id))
        elif (picture.speed != 1 or sound.speed != 1 or sound.src_in != picture.src_in
              or sound.src_out != picture.src_out or sound.tl_start != picture.tl_start
              or picture.tl_dur != picture.src_dur or sound.tl_dur != picture.src_dur):
            issues.append(_err("SYNC_DRIFT", f"{sound.id} is out of sync with {ref}",
                               sound.id, track.id))
    return issues


def validate_cutaways(tl: Timeline, assets: dict[str, AssetMeta]) -> list[Issue]:
    """A trim, move or replacement must leave any dependent picture excerpts valid."""
    pictures = {clip.id: clip for _, clip in tl.video_clips()}
    issues = []
    for track, host in tl.all_clips():
        end = 0
        for cut in sorted(host.cutaways, key=lambda x: x.offset):
            source = pictures.get(cut.source)
            if (host.id not in pictures or not source or source.tl_start + source.tl_dur > host.tl_start
                    or cut.src_in + cut.duration > source.tl_dur or cut.offset < end
                    or cut.offset + cut.duration > host.tl_dur):
                issues.append(_err("BAD_CUTAWAY", f"invalid picture excerpt from {cut.source}", host.id, track.id))
            else:
                meta = assets.get(source.asset_id)
                if meta and meta.generator in ("quote_card", "text_card"):
                    issues.append(_err("BAD_CUTAWAY", "source replaced by a reading card", host.id, track.id))
            end = cut.offset + cut.duration
    return issues
