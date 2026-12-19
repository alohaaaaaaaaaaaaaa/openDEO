"""Compile picture-only callbacks after assembly has fixed the actual shot lengths."""

from __future__ import annotations

from va.core.models import Clip, Cutaway, Fps, Timeline
from va.core.time import frames_to_ticks
from va.sourcing import original_only


def _aligned(spec: dict, field: str, fps: Fps) -> int:
    value = spec.get(field)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise ValueError(f"{field} must be non-negative seconds")
    try:
        frames = round(value * fps.num / fps.den)
        return frames_to_ticks(frames, fps.num, fps.den)
    except (OverflowError, ValueError):
        raise ValueError(f"{field} is out of range") from None


def _parse(spec: dict, target: Clip, earlier: dict[str, Clip], fps: Fps) -> Cutaway:
    if not isinstance(spec, dict):
        raise ValueError("expected an object")
    ref = spec.get("from")
    source = earlier.get(ref.strip()) if isinstance(ref, str) else None
    if not source or source.tl_start + source.tl_dur > target.tl_start:
        raise ValueError("from must name an earlier adopted shot other than a title or quote card")
    reason = spec.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("reason is required")

    offset = _aligned(spec, "at", fps)
    src_in = _aligned(spec, "in", fps)
    duration = _aligned(spec, "duration", fps)
    if not duration:
        raise ValueError("duration must span at least one frame")
    # Both ranges are on normalized shots, including any changes in playback speed.
    if src_in + duration > source.tl_dur:
        raise ValueError(f"excerpt extends past the end of {source.id}")
    if offset + duration > target.tl_dur:
        raise ValueError("excerpt extends past the current shot")
    if any(offset < c.offset + c.duration and c.offset < offset + duration for c in target.cutaways):
        raise ValueError("overlaps another cutaway")
    return Cutaway(source=source.id, offset=offset, src_in=src_in, duration=duration, reason=reason.strip())


def attach_cutaways(tl: Timeline, plan: dict) -> None:
    """Keep valid requests in plan order on conflict, then store them in playback order."""
    pictures = {c.id: c for _, c in tl.video_clips() if c.kind in ("video", "image") and c.asset_id}
    earlier: dict[str, Clip] = {}
    issues = [i for i in plan.get("issues", []) if i.get("code") != "BAD_CUTAWAY"]
    for line in plan.get("lines") or []:
        lid = line["id"]
        clip = pictures.get(f"c_{lid}")
        specs = line.get("cutaways", [])
        if clip:
            clip.cutaways = []
        if not isinstance(specs, list):
            issues.append({"line": lid, "code": "BAD_CUTAWAY", "detail": "cutaways must be a list"})
        else:
            for index, spec in enumerate(specs):
                try:
                    if not clip:
                        raise ValueError("no adopted picture for this line")
                    if original_only(line.get("visual")):
                        raise ValueError("本镜要求保留原件，跳过遮盖原件的插镜。")
                    clip.cutaways.append(_parse(spec, clip, earlier, tl.format.fps))
                except ValueError as exc:
                    issues.append({"line": lid, "code": "BAD_CUTAWAY", "detail": f"cutaways[{index}]: {exc}"})
        if clip:
            clip.cutaways.sort(key=lambda cut: cut.offset)
            if (line.get("visual") or {}).get("type") not in ("text_card", "quote_card"):
                earlier[lid] = clip
    if issues or "issues" in plan:
        plan["issues"] = issues
