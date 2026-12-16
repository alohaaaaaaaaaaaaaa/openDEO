"""Contact sheet: the cheapest way for a human/model to 'watch' a video."""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path

from PIL import Image, ImageDraw

from va.core.time import timecode
from va.media.ffmpeg import ffmpeg, ffprobe_json
from va.media.text import font_path


def contact_sheet(
    video: str | Path,
    out: str | Path,
    count: int = 12,
    cols: int = 4,
    thumb_width: int = 320,
) -> Path:
    video, out = Path(video), Path(out)
    data = ffprobe_json(video)
    stream = next((x for x in data["streams"] if x["codec_type"] == "video"), {})
    duration = float(stream.get("duration") or data.get("format", {}).get("duration") or 0)
    try:
        fps = float(Fraction(stream.get("avg_frame_rate", "0")))
    except (ValueError, ZeroDivisionError):
        fps = 0
    if count < 1 or cols < 1:
        raise ValueError("contact sheet count and columns must be positive")
    times = [duration * (i + .5) / count for i in range(count)]
    if fps > 0:
        n = max(1, int(stream.get("nb_frames") or round(duration * fps)))
        times = [min(n-1, int(t*fps)) / fps for t in times]
    if duration <= 0:
        raise ValueError(f"cannot read duration of {video}")

    out.parent.mkdir(parents=True, exist_ok=True)
    frames_dir = out.parent / f".{out.stem}_frames"
    frames_dir.mkdir(exist_ok=True)

    files: list[Path] = []
    for index in range(count):
        ts = times[index]
        frame = frames_dir / f"{index:03d}.jpg"
        ffmpeg(
            [
                "-ss",
                f"{ts:.6f}",
                "-i",
                str(video),
                "-frames:v",
                "1",
                "-vf",
                f"scale={thumb_width}:-2",
                str(frame),
            ]
        )
        files.append(frame)

    probe_thumb = Image.open(files[0])
    tw, th = probe_thumb.size
    probe_thumb.close()
    rows = (count + cols - 1) // cols
    label_h = 26
    sheet = Image.new("RGB", (cols * tw, rows * (th + label_h)), (18, 18, 20))
    draw = ImageDraw.Draw(sheet)

    from PIL import ImageFont

    try:
        font = ImageFont.truetype(font_path(), 16)
    except OSError:
        font = ImageFont.load_default()

    for index, file in enumerate(files):
        image = Image.open(file).convert("RGB")
        x = (index % cols) * tw
        y = (index // cols) * (th + label_h)
        sheet.paste(image, (x, y))
        ts = times[index]
        draw.text(
            (x + 8, y + th + 4),
            timecode(round(ts * 90_000)),
            fill=(220, 220, 220),
            font=font,
        )
        image.close()

    sheet.save(out, "JPEG", quality=88)
    for file in files:
        file.unlink(missing_ok=True)
    frames_dir.rmdir()
    return out
