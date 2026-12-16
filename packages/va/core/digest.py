"""Compact text view of a timeline -- what the Editor agent actually reads."""

from __future__ import annotations

from va.core.models import Timeline
from va.core.time import display_duration, timecode


def timeline_digest(tl: Timeline, max_clips: int = 200) -> str:
    lines: list[str] = []
    lines.append(
        f"timeline v{tl.version} | {tl.format.width}x{tl.format.height} "
        f"@{tl.format.fps.num}/{tl.format.fps.den} | "
        f"duration {display_duration(tl.compute_duration())}"
    )
    shown = 0
    for track in tl.tracks:
        if not track.clips:
            continue
        lines.append("")
        lines.append(f"{track.id} ({track.type}{', muted' if track.muted else ''})")
        lines.append("  #  id          start      dur    kind   source")
        for index, clip in enumerate(sorted(track.clips, key=lambda c: c.tl_start), start=1):
            if shown >= max_clips:
                lines.append("  ... (truncated)")
                return "\n".join(lines)
            source = ""
            if clip.asset_id:
                source = f"{clip.asset_id}[{ticks_s(clip.src_in)}..{ticks_s(clip.src_out or 0)}]"
            if clip.kind == "title":
                source = f"text={clip.text!r}"
            if track.type == "video":
                if clip.transition != "cut":
                    source += f" transition={clip.transition}"
                if clip.fade_in or clip.fade_out:
                    source += f" fade_in={ticks_s(clip.fade_in)} fade_out={ticks_s(clip.fade_out)}"
            if track.type in ("voice", "music", "sfx", "audio"):
                source += f" gain={clip.gain_db:g}dB fade_in={ticks_s(clip.fade_in)} fade_out={ticks_s(clip.fade_out)}"
                if clip.duck:
                    source += f" duck={clip.duck.db:g}dB under={clip.duck.under}"
            if clip.speed != 1:
                source += f" speed={clip.speed:.3f}x"
            lines.append(
                f"  {index:<2} {clip.id:<11} {timecode(clip.tl_start)} {display_duration(clip.tl_dur):>6} "
                f"{clip.kind:<6} {source}"
            )
            for cut in clip.cutaways:
                lines.append(f"    {timecode(clip.tl_start + cut.offset)} picture from {cut.source}"
                             f"+{ticks_s(cut.src_in)}s for {display_duration(cut.duration)} {cut.reason}")
            shown += 1
    if tl.captions.enabled and tl.captions.cues:
        lines.append("")
        lines.append(f"captions ({len(tl.captions.cues)})")
        for cue in sorted(tl.captions.cues, key=lambda c: c.start):
            lines.append(
                f"  {cue.id:<11} {timecode(cue.start)} {display_duration(cue.end - cue.start):>6} "
                f"[{cue.start},{cue.end}) ticks {cue.text}"
            )
    return "\n".join(lines)


def ticks_s(ticks: int) -> str:
    return f"{ticks / 90_000:.2f}s"
