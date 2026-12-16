"""ffprobe -> AssetMeta."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from va.core.models import AssetMeta
from va.core.time import sec_to_ticks
from va.media.ffmpeg import ffprobe_json


@dataclass
class Probe:
    path: str
    duration_ticks: int
    width: int
    height: int
    fps_num: int
    fps_den: int
    has_audio: bool
    video_codec: str | None
    audio_codec: str | None
    kind: str

    def to_asset(self, asset_id: str) -> AssetMeta:
        return AssetMeta(
            id=asset_id,
            path=self.path,
            kind=self.kind,  # type: ignore[arg-type]
            duration_ticks=self.duration_ticks,
            width=self.width,
            height=self.height,
            has_audio=self.has_audio,
        )


def _ratio(value: str | None) -> tuple[int, int]:
    if not value or "/" not in value:
        return 30, 1
    num, den = value.split("/", 1)
    try:
        return int(num), int(den)
    except ValueError:
        return 30, 1


def probe(path: str | Path) -> Probe:
    data = ffprobe_json(path)
    fmt = data.get("format", {})
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)

    duration = float(fmt.get("duration") or (video or {}).get("duration") or 0)
    if duration <= 0 and video and video.get("tags", {}).get("DURATION"):
        duration = 0  # unknown; caller decides

    width = int((video or {}).get("width") or 0)
    height = int((video or {}).get("height") or 0)
    num, den = _ratio((video or {}).get("avg_frame_rate") or (video or {}).get("r_frame_rate"))

    suffix = Path(path).suffix.lower()
    if suffix in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
        kind = "image"
    elif video and not audio and duration > 0:
        kind = "video"
    elif video:
        kind = "video"
    elif audio:
        kind = "audio"
    else:
        kind = "doc"

    if kind == "image" and duration <= 0:
        duration = 0

    return Probe(
        path=str(Path(path).resolve()),
        duration_ticks=sec_to_ticks(duration),
        width=width,
        height=height,
        fps_num=num,
        fps_den=den,
        has_audio=audio is not None,
        video_codec=(video or {}).get("codec_name"),
        audio_codec=(audio or {}).get("codec_name"),
        kind=kind,
    )
