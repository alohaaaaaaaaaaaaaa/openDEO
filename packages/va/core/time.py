"""Time model: integer ticks at 90kHz.

Why 90kHz: it is the MPEG presentation timebase and divides evenly by all
common frame rates (24/25/30/50/60 -> 3750/3600/3000/1800/1500 ticks/frame),
so frame-accurate edits never accumulate floating point drift.
"""

from __future__ import annotations

TICKS = 90_000


def sec_to_ticks(seconds: float) -> int:
    return round(seconds * TICKS)


def ticks_to_sec(ticks: int) -> float:
    return ticks / TICKS


def frames_to_ticks(frames: int, fps_num: int, fps_den: int = 1) -> int:
    return round(frames * TICKS * fps_den / fps_num)


def ticks_to_frames(ticks: int, fps_num: int, fps_den: int = 1) -> int:
    return round(ticks * fps_num / (TICKS * fps_den))


def ticks_to_ms(ticks: int) -> int:
    return round(ticks * 1000 / TICKS)


def timecode(ticks: int) -> str:
    """HH:MM:SS.mmm, for human-facing digests and logs."""
    if ticks < 0:
        sign = "-"
        ticks = -ticks
    else:
        sign = ""
    total_ms = ticks_to_ms(ticks)
    ms = total_ms % 1000
    total_s = total_ms // 1000
    s = total_s % 60
    m = (total_s // 60) % 60
    h = total_s // 3600
    return f"{sign}{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def parse_timecode(value: str) -> int:
    """Accepts HH:MM:SS.mmm, MM:SS.mmm or seconds (float string)."""
    value = value.strip()
    if ":" not in value:
        return sec_to_ticks(float(value))
    parts = value.split(":")
    if len(parts) == 2:
        m, s = parts
        return sec_to_ticks(int(m) * 60 + float(s))
    if len(parts) == 3:
        h, m, s = parts
        return sec_to_ticks(int(h) * 3600 + int(m) * 60 + float(s))
    raise ValueError(f"invalid timecode: {value!r}")


def display_duration(ticks: int) -> str:
    """Human friendly: 3.4s / 1m02s."""
    seconds = ticks_to_sec(ticks)
    if seconds < 60:
        return f"{seconds:.1f}s"
    return f"{int(seconds // 60)}m{seconds % 60:04.1f}s"
