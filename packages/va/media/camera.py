"""One continuous, sub-pixel camera move on a still. Focus is in source coordinates."""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageOps

from va.core.models import Camera


def viewport(size: tuple[int,int], frame: tuple[int,int], camera: Camera, p: float) -> tuple[float,...]:
    sw, sh = size
    w, h = frame
    u = p * p * (3 - 2 * p)
    fx, fy = (max(0, min(1, x)) for x in camera.focus)
    if camera.motion in ("pan_left", "pan_right"):
        shift = (u - .5) * (1 if camera.motion == "pan_right" else -1)
        fx += shift * min(.18, .42 * (w / h) / (sw / sh))
        zoom = 1.13
    else:
        zoom = 1 + .105 * {"push": u, "pull": 1-u}.get(camera.motion, 0)
    s = min(sw / w, sh / h) / (zoom * camera.zoom)
    cw, ch = w * s, h * s
    x = max(0, min(sw - cw, fx * sw - cw / 2))
    y = max(0, min(sh - ch, fy * sh - ch / 2))
    return x, y, min(sw, x + cw), min(sh, y + ch)


def move_still(src: str, camera: Camera, size: tuple[int,int], fps: str, frames: int,
               encoder: list[str], binary: str, out: Path) -> None:
    with Image.open(src) as original:
        picture = ImageOps.exif_transpose(original).convert("RGB")
    # zoompan rounds origins to chroma samples. A floating crop avoids the
    # two-pixel steps most visible on small, deliberate movements.
    with tempfile.TemporaryFile() as errors:
        proc = subprocess.Popen([binary, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{size[0]}x{size[1]}", "-r", fps, "-i", "-", *encoder, str(out)],
            stdin=subprocess.PIPE, stderr=errors)
        try:
            for i in range(frames):
                box = viewport(picture.size, size, camera, i / max(1, frames-1))
                frame = picture.resize(size, Image.Resampling.BILINEAR, box=box)
                proc.stdin.write(frame.tobytes())
        finally:
            proc.stdin.close()
            if proc.wait():
                errors.seek(0)
                raise RuntimeError(errors.read().decode(errors="replace")[-500:])
