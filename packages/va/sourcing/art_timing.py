"""Pace the existing final action of an illustration before visual proofing."""
from __future__ import annotations

import copy
import math
import re

# Explicit times, sustained pauses and action/sound links belong to the
# director. An object simply arriving at rest still gets a readable end pose.
_SYNC = (
    r"卡点|同步|(?:对齐|跟随|跟着|配合)(?:旁白|声音|音效|鼓点|节拍)|(?:旁白|解说)(?:说|念)到"
    r"|(?:[0-9]+(?:[.．][0-9]+)?|[一二三四五六七八九十百零两半点]+)\s*(?:毫?秒|帧|拍|[%％]|m?s(?![a-z]))"
    r"|[0-9]+[:：][0-9]+|百分之|前半段|后半段"
    r"|\b(?:sync|seconds?|frames?|beats?)\b")
_TIMED = re.compile(_SYNC, re.I)
_AUTHORED = re.compile(
    r"定格|停顿|停留|长停|静帧|静候|长时间|驻留|静止不动|保持不动|停住不动|停一会|停一停"
    r"|(?:画面|整镜|镜头|全程)(?:保持)?静止|(?:静止|不动|停住)(?:直到|至|到)(?:结束|最后|片尾)"
    r"|\b(?:hold|pause|freeze|frozen|still frame)\b|" + _SYNC, re.I)


def _locked(row, pattern=_AUTHORED):
    visual = row.get("visual") or {}
    text = [row.get(k) for k in ("action", "viewer_task", "transition_reason", "narration", "reason")]
    text.extend((visual.get(k) or {}).get("action") for k in ("params", "illustration"))
    return row.get("animation_timing") or any(pattern.search(s) for s in text if isinstance(s, str))


def _last_action(layers):
    """Find the final uninterrupted motion across all parts of the set."""
    intervals = []
    for layer in layers:
        keys = layer["keys"]
        for a, b in zip(keys, keys[1:]):
            # Changes while a layer is fully transparent or collapsed don't
            # count. Both the uniform and two-axis formats end in opacity.
            if a[1:] != b[1:] and all(max(a[i], b[i]) > 0 for i in (4, -2, -1)):
                intervals.append((a[0], b[0]))
    if not intervals:
        return None
    intervals.sort()
    start, end = intervals[0]
    for a, b in intervals[1:]:
        if a > end:
            start = a
        end = max(end, b)
    return start, end


def fit_recording(row: dict, planned: float) -> None:
    """A longer narration must not stretch a short held pose into a frozen shot.

    Preserve the planned hold in seconds. Only the last moving interval after
    the sound cue may expand. A second pass over an aligned board is a no-op.
    """
    from va.sourcing import artwork

    visual, seconds = row["visual"], row["est_sec"]
    if (seconds <= planned or visual.get("type") != "animation" or visual.get("template") != "illustration"
            or not isinstance(visual.get("params"), dict) or not visual["params"].get("layers")
            or _locked(row, _TIMED)):
        return
    try:
        art = artwork.prepare(visual["params"])
    except ValueError:
        # Source validation will report an invalid drawing with the shot ID.
        return
    if "camera_end" in art and art["camera_end"] != art.get("camera", [500, 500, 1]):
        return
    span = _last_action(art["layers"])
    if not span:
        return
    start, end = span
    if (1-end)*seconds <= 1.4 or (1-end)*planned > 1.4:
        return
    sound = row.get("sound") or {}
    cue = sound.get("at_s")
    if cue is not None:
        if type(cue) not in (int, float) or not 0 <= cue < end*planned:
            return
        start = max(start, cue/planned)
    elif sound.get("ambience") not in (None, "none", "wind", "water"):
        return
    extra = seconds-planned
    if extra > (end-start)*planned + 1e-8:
        return
    for layer in art["layers"]:
        keys = layer["keys"]
        if keys[0][0] < start < keys[-1][0] and not any(abs(p[0]-start) < 1e-8 for p in keys):
            if len(keys) >= 24:
                return
            keys = sorted([*keys, [start, *artwork._pose(keys, start)]])
        shifted = [[(t*planned + extra*max(0., min(1., (t-start)/(end-start))))/seconds, *pose]
                   for t, *pose in keys]
        if any(a[0] >= b[0] for a, b in zip(shifted, shifted[1:])):
            return
        layer["keys"] = shifted
    visual["params"] = artwork.prepare(art)


def _paced(take, row):
    seconds = row.get("est_sec")
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0 or _locked(row):
        return take
    if "camera_end" in take and take["camera_end"] != take.get("camera", [500, 500, 1]):
        return take

    span = _last_action(take["layers"])
    if not span:
        return take
    start, end = span
    if (1-end)*seconds <= 1.4:
        return take

    # Don't move an impact, including when foley uses an implicit offset.
    sound = row.get("sound") or {}
    at = sound.get("at_s")
    if at is not None:
        if type(at) not in (float, int) or not 0 <= at < start*seconds-.08:
            return take
    elif sound.get("ambience") not in (None, "none", "water", "wind"):
        return take

    # Give the final pose just over a second. A tiny gesture followed by
    # several seconds of dead space needs a new drawing or a shorter cut.
    # Never turn it into slow motion, loop it or synthesize a camera move.
    target = 1-1.08/seconds
    stretch = (target-start)/(end-start)
    if stretch > 1.75:
        return take

    def time(t):
        if t <= start or t == 1:
            return t
        if t <= end:
            return start + (t-start)*stretch
        return target + (t-end)*(1-target)/(1-end)

    layers = []
    for layer in take["layers"]:
        # One time map for the whole scene keeps linked parts in contact.
        keys = [[time(t), *pose] for t, *pose in layer["keys"]]
        if any(a[0] >= b[0] for a, b in zip(keys, keys[1:])):
            return take
        layers.append({**layer, "keys": keys})
    return {**take, "layers": layers}


def adjust(takes: dict[str, dict], rows: list[dict]) -> dict[str, dict]:
    """Return independent prepared poses used for both proofing and encoding."""
    by_id = {row["id"]: row for row in rows}
    return {lid: _paced(take, by_id[lid]) if lid in by_id else take
            for lid, take in copy.deepcopy(takes).items()}
