"""On-demand stills for self-contained visuals on the current storyboard."""
from __future__ import annotations

import io
import math
from functools import lru_cache
from pathlib import Path
from threading import BoundedSemaphore

from PIL import Image

from va.studio.projects import Workspace, load


# Only admit renderers that never resolve a filename from their input.
_DRAWINGS = {
    "count_up", "bar_compare", "path_trace", "illustration", "vignette", "dialogue",
    "mechanism", "walkthrough", "pictogram", "flow", "timeline", "dot_grid",
}
_SLOTS = BoundedSemaphore(2)


def _draw(visual: dict, seconds: float, size: tuple[int, int]) -> Image.Image | None:
    from va.sourcing import graphic, motion, typography, walkthrough

    kind = visual.get("type")
    if visual.get("art_asset") or visual.get("layout") == "photo":
        return None
    if kind == "animation":
        if visual.get("template") not in _DRAWINGS:
            return None
        visual = {**visual, "params": motion.model_params(visual)}
    elif kind in ("text_card", "quote_card"):
        if any(len(str(visual.get(k) or "")) > 512 for k in ("text", "quote", "kicker", "source", "translation")):
            return None
    else:
        return None

    phase = .68
    if visual.get("layout") == "poster":
        return graphic.Graphic(visual, size, seconds).frame(phase)
    if kind != "animation":
        return typography._Composition(visual, size, seconds).frame(phase)

    name, params = motion.normalize(visual)
    if name == "pictogram":
        # A still has no narration clock. Show the settled count, including a
        # timed reveal, so a partial result never represents the whole shot.
        phase = 1.
        params["_reveal_progress"] = 1.
    style = typography._style(visual.get("theme"))
    frame = motion.Frame(motion._background(*size, style), style)
    motion.TEMPLATES[name].draw(frame, phase, params)
    if params["illustrative"] and name != "mechanism":
        frame.chip(walkthrough.disclosure(params) if name == "walkthrough" else "示意")
    return frame.img


@lru_cache(maxsize=64)
def _render(path: Path, stamp: tuple[int, int, int], shot: str) -> bytes | None:
    # The file identity and timestamp invalidate a cached JPEG when a plan changes.
    plan = load(path)
    line = next((row for row in plan["lines"] if row.get("id") == shot), None)
    if not line:
        return None
    w, h = plan.get("frame_size") or (1920, 1080)
    if any(type(n) is not int or n <= 0 for n in (w, h)) or max(w, h) > 4 * min(w, h):
        return None
    seconds = float(line.get("est_sec", 4))
    if not math.isfinite(seconds) or seconds <= 0:
        return None
    size = (round(480 * w / max(w, h)), round(480 * h / max(w, h)))
    image = _draw(line["visual"], seconds, (size[0] * 2, size[1] * 2))
    if image is None:
        return None
    output = io.BytesIO()
    image.resize(size, Image.Resampling.LANCZOS).convert("RGB").save(output, "JPEG", quality=88)
    return output.getvalue()


def board_still(ws: Workspace, pid: str, run: str, shot: str) -> bytes | None:
    try:
        project = ws.project(pid)
        if load(project / "project.json")["run"] != run:
            return None
        path = project / "runs" / run / "m3" / "plan.json"
        if path.resolve() != path or not path.is_file():
            return None
        stat = path.stat()
        if stat.st_size > 16 * 1024 * 1024:
            return None
        with _SLOTS:
            return _render(path, (stat.st_ino, stat.st_mtime_ns, stat.st_size), shot)
    except (OSError, ValueError, LookupError, ArithmeticError, AttributeError, TypeError, RuntimeError):
        # An incomplete draft or an unsupported graphic should not block editing.
        return None
