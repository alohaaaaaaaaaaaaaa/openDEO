"""Canonical timeline models (v1).

Contract:
  * all times are int64 ticks at 90kHz
  * clips reference analysed assets by id and a source range
  * titles live on an ``overlay`` track; captions live on the timeline, not a track
  * ops are the only way to mutate a timeline (see core/ops.py)
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

ClipKind = Literal["video", "image", "title", "voice", "music", "sfx"]
TrackType = Literal["video", "overlay", "voice", "music", "sfx"]

KIND_TO_TRACK: dict[str, str] = {
    "video": "video",
    "image": "video",
    "title": "overlay",
    "voice": "voice",
    "music": "music",
    "sfx": "sfx",
}


class Fps(BaseModel):
    num: int = 30
    den: int = 1


class Format(BaseModel):
    width: int = 1920
    height: int = 1080
    fps: Fps = Field(default_factory=Fps)
    sample_rate: int = 48000
    channels: int = 2


class Transform(BaseModel):
    scale: float = 1.0
    x: float = 0.0
    y: float = 0.0
    rotate: float = 0.0


class Camera(BaseModel):
    """Focus in the source, normalized from its upper left corner."""
    motion: Literal["hold", "push", "pull", "pan_left", "pan_right"] = "hold"
    focus: tuple[float, float] = (0.5, 0.5)
    zoom: float = Field(default=1, ge=1, le=3)


class Duck(BaseModel):
    under: str = "a1"
    db: float = -16.0


class TextStyle(BaseModel):
    """Title style. Positions are fractions of the frame (0..1)."""

    font: str = "auto"
    font_size: int = 96
    color: str = "#FFFFFF"
    stroke_color: str = "#000000"
    stroke_width: int = 4
    pos_x: float = 0.5
    pos_y: float = 0.5
    align: Literal["left", "center", "right"] = "center"
    background: str | None = None
    padding: int = 24


class CaptionStyle(BaseModel):
    font: str = "auto"
    font_size: int = 54
    color: str = "#FFFFFF"
    stroke_color: str = "#000000"
    stroke_width: int = 2
    background: str = "rgba(0,0,0,0.55)"
    max_chars_per_line: int = 18
    max_lines: int = 2
    pos_y: float = 0.86
    padding: int = 18
    line_spacing: int = 8


class CaptionCue(BaseModel):
    id: str
    text: str
    start: int
    end: int


class Captions(BaseModel):
    enabled: bool = True
    burn_in: bool = True
    style: CaptionStyle = Field(default_factory=CaptionStyle)
    cues: list[CaptionCue] = Field(default_factory=list)


class Loudness(BaseModel):
    target_lufs: float = -14.0
    true_peak_db: float = -1.0
    lra: float = 11.0


class Cutaway(BaseModel):
    """A picture-only excerpt from an earlier, normalized shot. Times are local ticks."""
    source: str
    offset: int = Field(ge=0)
    src_in: int = Field(ge=0, default=0)
    duration: int = Field(gt=0)
    reason: str = ""


class Clip(BaseModel):
    id: str
    kind: ClipKind = "video"
    asset_id: str | None = None
    src_in: int = 0
    src_out: int | None = None
    tl_start: int = 0
    # only for source-less clips (titles)
    tl_dur_ticks: int | None = None
    speed: float = 1.0
    transform: Transform = Field(default_factory=Transform)
    camera: Camera | None = None
    transition: Literal["cut", "dissolve"] = "cut"
    cutaways: list[Cutaway] = Field(default_factory=list)
    opacity: float = 1.0
    muted: bool = False
    filters: list[str] = Field(default_factory=list)
    gain_db: float = 0.0
    fade_in: int = 0
    fade_out: int = 0
    duck: Duck | None = None
    text: str | None = None
    style: TextStyle | None = None

    @property
    def tl_dur(self) -> int:
        if self.tl_dur_ticks is not None:
            return self.tl_dur_ticks
        src = (self.src_out or self.src_in) - self.src_in
        return round(src / max(self.speed, 0.01))

    @property
    def src_dur(self) -> int:
        return (self.src_out or self.src_in) - self.src_in


class Track(BaseModel):
    id: str
    type: TrackType
    z: int = 0
    muted: bool = False
    clips: list[Clip] = Field(default_factory=list)


class Timeline(BaseModel):
    schema_version: int = 1
    version: int = 0
    project_id: str = ""
    format: Format = Field(default_factory=Format)
    tracks: list[Track] = Field(default_factory=list)
    captions: Captions = Field(default_factory=Captions)
    loudness: Loudness = Field(default_factory=Loudness)
    intentional_silence: bool = False
    duration_ticks: int = 0

    # ---- lookups -------------------------------------------------------
    def track(self, track_id: str) -> Track:
        for t in self.tracks:
            if t.id == track_id:
                return t
        raise KeyError(f"track not found: {track_id}")

    def find_clip(self, clip_id: str) -> tuple[Track, Clip]:
        for t in self.tracks:
            for c in t.clips:
                if c.id == clip_id:
                    return t, c
        raise KeyError(f"clip not found: {clip_id}")

    def all_clips(self) -> list[tuple[Track, Clip]]:
        return [(t, c) for t in self.tracks for c in t.clips]

    def video_clips(self) -> list[tuple[Track, Clip]]:
        return [(t, c) for t in self.tracks if t.type == "video" for c in t.clips]

    def overlay_clips(self) -> list[tuple[Track, Clip]]:
        return [(t, c) for t in self.tracks if t.type == "overlay" for c in t.clips]

    def audio_clips(self) -> list[tuple[Track, Clip]]:
        return [
            (t, c)
            for t in self.tracks
            if t.type in ("voice", "music", "sfx")
            for c in t.clips
        ]

    # ---- derived -------------------------------------------------------
    def compute_duration(self) -> int:
        ends = [c.tl_start + c.tl_dur for _, c in self.all_clips()]
        ends += [cue.end for cue in self.captions.cues]
        self.duration_ticks = max(ends, default=0)
        return self.duration_ticks

    def audio_duration(self) -> int:
        return max(
            (c.tl_start + c.tl_dur for _, c in self.audio_clips()),
            default=0,
        )


class AssetMeta(BaseModel):
    """What the renderer/validator needs to know about a source file."""

    id: str
    path: str
    kind: Literal["video", "image", "audio", "doc"] = "video"
    duration_ticks: int = 0
    width: int = 0
    height: int = 0
    has_audio: bool = False
    generator: str = ""
    rights: dict = Field(default_factory=dict)
    label: str = ""
