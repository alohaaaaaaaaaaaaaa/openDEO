"""Shot and sound structure of a video, computed locally with ffmpeg.

Gives the model a view that scales with the video instead of 12 fixed frames:

  shots()      scene cuts -> list of shots (start/end), long shots split
  sound_map()  per-window loudness + speech coverage -> speech/music/ambient/silence
  shot_sheets() labelled phases of short takes, sampled within a fixed frame budget

All deterministic, no network. The LLM only sees the sheets and the tables.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory

from va.media.ffmpeg import capture_text, which

SCENE_THRESHOLD = 0.25
SCENE_FPS = 4            # analyse 4 frames/s at 160px: fast and enough for cuts
MIN_SHOT_SEC = 1.0       # merge cuts closer than this (flashes, fast pans)
MAX_SHOT_SEC = 20.0      # split longer shots so long takes still get looked at
MAX_SHOTS = 48           # cap what goes to the model; beyond this, sample evenly
FRAME_SAMPLING = "phases-v1"
SOUND_WINDOW_SEC = 2.0


@dataclass
class Shot:
    index: int
    start: float
    end: float
    sample_times: list[float] = field(default_factory=list)

    @property
    def mid(self) -> float:
        return (self.start + self.end) / 2

    def to_dict(self) -> dict:
        return asdict(self) | {"dur": round(self.end - self.start, 2)}


def _stderr(args: list[str], timeout: int = 1800) -> str:
    return capture_text([which("ffmpeg"), "-hide_banner", *args], timeout).stderr


def scene_cuts(video: Path, threshold: float = SCENE_THRESHOLD) -> list[float]:
    err = _stderr(["-i", str(video), "-map", "0:V:0", "-an", "-vf",
                   f"fps={SCENE_FPS},scale=160:-2,select='gt(scene\\,{threshold})',showinfo", "-f", "null", "-"])
    return [float(x) for x in re.findall(r"pts_time:([0-9.]+)", err)]


def shots(video: Path, duration: float, cuts: list[float] | None = None) -> list[Shot]:
    cuts = scene_cuts(video) if cuts is None else cuts
    bounds = [0.0]
    for t in sorted(cuts):
        if MIN_SHOT_SEC <= t <= duration - MIN_SHOT_SEC and t - bounds[-1] >= MIN_SHOT_SEC:
            bounds.append(t)
    bounds.append(duration)

    spans: list[tuple[float, float]] = []
    for a, b in zip(bounds, bounds[1:]):
        pieces = max(1, int((b - a) // MAX_SHOT_SEC) + (1 if (b - a) % MAX_SHOT_SEC > 0.5 * MAX_SHOT_SEC else 0))
        step = (b - a) / pieces
        spans += [(a + i * step, a + (i + 1) * step) for i in range(pieces)]
    return [Shot(i, round(a, 2), round(b, 2)) for i, (a, b) in enumerate(spans)]


def sample(items: list, limit: int) -> list:
    """Evenly pick at most `limit` items, always keeping the first and last."""
    if limit <= 1:
        return items[:max(0, limit)]
    if len(items) <= limit:
        return items
    step = (len(items) - 1) / (limit - 1)
    return [items[round(i * step)] for i in range(limit)]


# --------------------------------------------------------------------------
# sound
# --------------------------------------------------------------------------

@dataclass
class SoundSpan:
    start: float
    end: float
    kind: str  # speech | music_or_ambient | quiet | silence
    loudness: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def loudness_windows(media: Path, window: float = SOUND_WINDOW_SEC) -> list[tuple[float, float]]:
    """(start, momentary loudness LUFS) per window, from ebur128."""
    err = _stderr(["-i", str(media), "-vn", "-af", "ebur128=peak=none", "-f", "null", "-"])
    # e.g. "t: 19.899979  TARGET:-23 LUFS    M: -28.5 S: -27.9 ..."; digital silence reads about -120.7
    points = [(float(t), float(m)) for t, m in re.findall(r"\bt:\s*([0-9.]+)\s+TARGET:.*?\bM:\s*(-?[0-9.]+)", err)]
    buckets: dict[int, list[float]] = {}
    for t, m in points:
        buckets.setdefault(int(t // window), []).append(m)
    # ebur128 reports every 0.1 s, but stops reporting during digital silence.
    # A window with fewer than half its readings is mostly silent; otherwise use
    # the median so the ~0.4 s tail after a sound stops does not dominate.
    expected = window / 0.1
    out = []
    for k, v in sorted(buckets.items()):
        level = sorted(v)[len(v) // 2] if len(v) >= expected / 2 else -120.0
        out.append((k * window, level))
    return out


def sound_map(media: Path, duration: float, speech: list[tuple[float, float]],
              window: float = SOUND_WINDOW_SEC) -> list[SoundSpan]:
    """Label each window, then merge neighbours with the same label.

    speech: (start, end) spans from ASR. A window is `speech` when ASR covers
    at least 40% of it; otherwise it is classified by loudness only (ambient
    and music are not told apart here; the model hears neither, it reads this)."""
    levels = dict(loudness_windows(media, window))
    spans: list[SoundSpan] = []
    t = 0.0
    while t < duration - 0.01:
        end = min(duration, t + window)
        covered = sum(max(0.0, min(end, b) - max(t, a)) for a, b in speech)
        lufs = levels.get(t)
        if covered >= 0.4 * (end - t):
            kind = "speech"
        elif lufs is None or lufs < -60:
            kind = "silence"
        elif lufs < -40:
            kind = "quiet"
        else:
            kind = "music_or_ambient"
        if spans and spans[-1].kind == kind:
            spans[-1].end = round(end, 2)
            if lufs is not None and spans[-1].loudness is not None:
                spans[-1].loudness = round((spans[-1].loudness + lufs) / 2, 1)
        else:
            spans.append(SoundSpan(round(t, 2), round(end, 2), kind, None if lufs is None else round(lufs, 1)))
        t = end
    return spans


def sound_summary(spans: list[SoundSpan], duration: float) -> dict:
    share = {}
    for s in spans:
        share[s.kind] = share.get(s.kind, 0.0) + (s.end - s.start)
    return {k: round(v / max(duration, 0.01), 2) for k, v in sorted(share.items(), key=lambda kv: -kv[1])}


# --------------------------------------------------------------------------
# speech filter
# --------------------------------------------------------------------------

_WORD = re.compile(r"[\w\u4e00-\u9fff]")


def is_real_speech(text: str, start: float, end: float) -> bool:
    """Drop ASR output that is clearly not dialogue (music lyrics fragments, noise)."""
    text = (text or "").strip()
    letters = len(_WORD.findall(text))
    if letters < 2:
        return False
    if re.fullmatch(r"[\W_]*(music|音乐|♪+|\[.*?\]|\(.*?\))[\W_]*", text, re.I):
        return False
    dur = max(end - start, 0.01)
    rate = letters / dur
    return 0.5 <= rate <= 30  # chars/s; outside this the ASR is guessing


# --------------------------------------------------------------------------
# keyframe sheets
# --------------------------------------------------------------------------

def _phase_count(shown: int) -> int:
    """Spend more detail on a continuous action without increasing the long-film budget."""
    return 6 if shown == 1 else min(4, MAX_SHOTS // max(1, shown))


def _moments(candidates: list[tuple[float, Path]], count: int) -> list[tuple[float, Path]]:
    """Anchor the beginning, middle and outcome. Favor brief local changes in spare cells."""
    import numpy as np
    from PIL import Image

    if len(candidates) <= count:
        return candidates
    times = np.array([t for t, _ in candidates])
    span = times[-1] - times[0]
    if count == 1:
        return [candidates[len(candidates)//2]]
    if count == 2:
        return [candidates[0], candidates[-1]]
    chosen = [0, int(np.argmin(abs(times - (times[0] + span/2)))), len(times) - 1]
    if count > 3:
        # Measure a patch against its surroundings in time. A small gesture on a
        # mostly still background can be missed by the whole-frame scene score.
        samples = []
        for _, path in candidates:
            with Image.open(path) as frame:
                samples.append(np.asarray(frame.resize((96, 64)).convert("RGB"), dtype=np.float32))
        pixels = np.stack(samples)
        # Nearby differences alone score a flash and the quiet frame just
        # before it equally. A wider comparison favors the actual event.
        context = np.pad(pixels, ((3, 3), (0, 0), (0, 0), (0, 0)), mode="edge")
        adjacent = abs(pixels[1:-1] - (pixels[2:] + pixels[:-2]) * .5)
        wider = abs(pixels - (context[6:] + context[:-6]) * .5)
        delta = .3 * adjacent + .7 * wider[1:-1]
        patches = delta.reshape(len(delta), 8, 8, 12, 8, 3).mean(axis=(2, 4, 5))
        peaks = np.pad(patches.max(axis=(1, 2)), 1)
        while len(chosen) < count:
            distance = np.min(abs(times[:, None] - times[chosen]), axis=1)
            # Suppress adjacent frames of one gesture. On a steady pan, prefer
            # even coverage over small codec fluctuations.
            separation = min(span/(count+2), .5)
            merit = np.maximum(0, peaks - 4) + 8 * distance/span
            merit[distance < separation] = -1
            index = int(np.argmax(merit)) if merit.max() >= 0 else int(np.argmax(distance))
            chosen.append(index)
    return [candidates[i] for i in sorted(set(chosen))]


def _extract(video: Path, shot: Shot, count: int, folder: Path, width: int) -> list[tuple[float, Path]]:
    """Sample real decoded frames. Relative PTS in filenames keeps VFR labels accurate."""
    from va.media.ffmpeg import ffmpeg

    span = shot.end - shot.start
    if span <= 0:
        return []
    # Midpoint for long montages. With only a few shots, scan more candidates
    # locally and only send a small selection to the model.
    start = shot.mid if count == 1 else shot.start
    budget = {1: 1, 2: 10, 3: 15, 4: 28, 6: 96}[count]
    step = max(.08, span/budget)
    vf = (f"select='isnan(prev_selected_t)+gte(t-prev_selected_t,{step:.6f})',"
          f"scale={width}:376:force_original_aspect_ratio=decrease")
    pattern = folder / f"{shot.index}_%09d.jpg"
    ffmpeg(["-nostdin", "-ss", f"{start:.6f}", "-i", str(video), "-map", "0:V:0", "-an",
            "-t", f"{shot.end - start:.6f}", "-vf", vf, "-frames:v", str(budget),
            "-fps_mode", "passthrough", "-enc_time_base", "1:1000000", "-frame_pts", "1",
            "-q:v", "3", str(pattern)])
    candidates = []
    for frame in folder.glob(f"{shot.index}_*.jpg"):
        at = round(start + int(frame.stem.split("_")[-1]) / 1_000_000, 3)
        if shot.start <= at < shot.end:
            candidates.append((at, frame))
    candidates.sort()
    # Scene detection is coarser than decoding. Avoid assigning a neighboring
    # shot to the first or last sample when a cut falls between analysis frames.
    margin = min(.14, .06 * span)
    interior = [c for c in candidates if shot.start + margin <= c[0] < shot.end - margin]
    return _moments(interior if len(interior) >= count else candidates, count)


def shot_sheets(video: Path, shot_list: list[Shot], out_dir: Path, per_sheet: int = 16,
                cols: int = 4, width: int = 320) -> list[Path]:
    """Tile sampled phases in reading order and record their timestamps on each Shot."""
    from PIL import Image, ImageDraw, ImageFont

    from va.media.text import font_path

    if min(per_sheet, cols, width) < 1:
        raise ValueError("invalid sheet size")
    out_dir.mkdir(parents=True, exist_ok=True)
    shown = sample(shot_list, MAX_SHOTS)
    count = _phase_count(len(shown))
    if count == 6 and cols == 4 and width == 320:
        cols, width = 3, 416
    try:
        font = ImageFont.truetype(font_path(), 15)
    except (OSError, RuntimeError):
        font = ImageFont.load_default()
    sheets = []
    with TemporaryDirectory(dir=out_dir) as temp:
        frames = []
        for shot in shown:
            moments = _extract(video, shot, count, Path(temp), width)
            shot.sample_times = [at for at, _ in moments]
            frames.extend((shot.index + 1, at, f) for at, f in moments)
        if shown and not frames:
            raise ValueError("视频未解码出可定位的画面。")
        for n in range(0, len(frames), per_sheet):
            chunk = frames[n:n + per_sheet]
            with Image.open(chunk[0][2]) as first:
                tw, th = first.size
            label_h = 26
            across = min(cols, len(chunk))
            rows = (len(chunk) + across - 1) // across
            sheet = Image.new("RGB", (across * tw, rows * (th + label_h)), (18, 18, 20))
            draw = ImageDraw.Draw(sheet)
            for i, (number, at, path) in enumerate(chunk):
                x, y = (i % across) * tw, (i // across) * (th + label_h)
                with Image.open(path) as im:
                    sheet.paste(im.convert("RGB"), (x, y))
                draw.text((x + 6, y + th + 3), f"#{number}   {at:.3f}s", fill=(232, 237, 239), font=font)
            path = out_dir / f"sheet{len(sheets):02d}.jpg"
            sheet.save(path, "JPEG", quality=86)
            sheets.append(path)
    return sheets
