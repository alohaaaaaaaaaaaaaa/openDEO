"""Text -> transparent PNG overlays.

We render titles/captions ourselves instead of relying on libass so the
pipeline works on any ffmpeg build (the local Homebrew build has no
``subtitles``/``drawtext`` filters). It also gives us exact control over
line breaking and safe areas, which QC can then verify.
"""

from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from va.core.models import CaptionStyle, TextStyle
from va.media.captions import caption_rows, compact_clause

_FONT_CANDIDATES = [
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]

_CJK = re.compile(r"[\u3000-\u9fff\uf900-\ufaff]")


def _windows_fonts():
    windir = os.environ.get("WINDIR") or os.environ.get("SystemRoot")
    local = os.environ.get("LOCALAPPDATA")
    folders = []
    if windir:
        folders.append(Path(windir) / "Fonts")
    if local:
        folders.append(Path(local) / "Microsoft/Windows/Fonts")
    for name in ("msyh.ttc", "msyh.ttf", "NotoSansCJKsc-Regular.otf", "NotoSansCJK-Regular.ttc",
                 "Deng.ttf", "simhei.ttf", "simsun.ttc"):
        for folder in folders:
            yield str(folder / name)


@lru_cache(maxsize=1)
def font_path() -> str:
    for candidate in (*_windows_fonts(), *_FONT_CANDIDATES):
        if Path(candidate).is_file():
            return candidate
    raise RuntimeError(
        "no CJK font found; install Microsoft YaHei or Noto Sans CJK or set a font in the style"
    )


@lru_cache(maxsize=64)
def _font(path: str, size: int, index: int = 0) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size=size, index=index)


@lru_cache(maxsize=1)
def _caption_face() -> tuple[str, int]:
    """Prefer a heavier face for white captions over moving footage."""
    path = Path(font_path())
    if path.name == "Hiragino Sans GB.ttc":
        return str(path), 2
    bold = {"msyh.ttc": "msyhbd.ttc", "msyh.ttf": "msyhbd.ttf",
            "NotoSansCJK-Regular.ttc": "NotoSansCJK-Bold.ttc",
            "NotoSansCJKsc-Regular.otf": "NotoSansCJKsc-Bold.otf"}.get(path.name)
    if bold and path.with_name(bold).is_file():
        return str(path.with_name(bold)), 0
    return str(path), 0


def parse_color(value: str, default=(255, 255, 255, 255)) -> tuple[int, int, int, int]:
    value = (value or "").strip()
    if not value:
        return default
    if value.startswith("#"):
        hexv = value[1:]
        if len(hexv) == 6:
            return (int(hexv[0:2], 16), int(hexv[2:4], 16), int(hexv[4:6], 16), 255)
        if len(hexv) == 8:
            return (
                int(hexv[0:2], 16),
                int(hexv[2:4], 16),
                int(hexv[4:6], 16),
                int(hexv[6:8], 16),
            )
    m = re.match(r"rgba?\(([^)]+)\)", value)
    if m:
        parts = [p.strip() for p in m.group(1).split(",")]
        r, g, b = (int(float(p)) for p in parts[:3])
        a = 255
        if len(parts) >= 4:
            alpha = float(parts[3])
            a = round(alpha * 255) if alpha <= 1 else round(alpha)
        return (r, g, b, a)
    return default


def is_cjk_heavy(text: str) -> bool:
    letters = [ch for ch in text if not ch.isspace()]
    if not letters:
        return False
    return len(_CJK.findall(text)) / len(letters) > 0.25


def wrap_text(text: str, max_chars: int) -> list[str]:
    """Wrap CJK by characters, Latin by words, mixed by a simple hybrid."""
    text = text.strip()
    if not text:
        return []
    if is_cjk_heavy(text):
        lines, current = [], ""
        for ch in text:
            current += ch
            if len(current) >= max_chars:
                lines.append(current)
                current = ""
        if current:
            lines.append(current)
        return balance_lines(lines)

    words, lines, current = text.split(), [], ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if len(candidate) <= max_chars or not current:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines

_NO_LINE_START = set("，。！？；：、,.!?;:）)》」』”’")


_BREAK_AFTER = set("，。！？；：、,.!?;:")


def balance_lines(lines: list[str]) -> list[str]:
    """Readable line breaks: prefer breaking right after punctuation in the last two-thirds
    of the line; never start a line with punctuation; never
    leave a last line of 1-2 characters."""
    for i in range(len(lines) - 1):
        line = lines[i]
        cut = max((j for j, ch in enumerate(line) if ch in _BREAK_AFTER and j >= len(line) // 3), default=-1)
        if 0 <= cut < len(line) - 1:
            lines[i + 1] = line[cut + 1:].lstrip() + lines[i + 1]
            lines[i] = line[:cut + 1]
    for i in range(1, len(lines)):
        while lines[i] and lines[i][0] in _NO_LINE_START and len(lines[i - 1]) > 1:
            lines[i] = lines[i - 1][-1] + lines[i]
            lines[i - 1] = lines[i - 1][:-1]
    if len(lines) >= 2 and 0 < len(lines[-1].strip()) <= 2 and len(lines[-2]) > 4:
        move = max(1, (len(lines[-2]) - len(lines[-1])) // 3)
        lines[-1] = lines[-2][-move:] + lines[-1]
        lines[-2] = lines[-2][:-move]
    return lines



def _draw_block(
    draw: ImageDraw.ImageDraw,
    lines: list[str],
    font: ImageFont.FreeTypeFont,
    width: int,
    height: int,
    *,
    color: tuple[int, int, int, int],
    stroke_fill: tuple[int, int, int, int],
    stroke_width: int,
    pos_x: float,
    pos_y: float,
    align: str,
    background: tuple[int, int, int, int] | None = None,
    padding: int = 18,
    line_spacing: int = 8,
) -> None:
    metrics = [draw.textbbox((0, 0), line, font=font, stroke_width=stroke_width) for line in lines]
    line_heights = [m[3] - m[1] for m in metrics]
    text_w = max((m[2] - m[0] for m in metrics), default=0)
    text_h = sum(line_heights) + line_spacing * (len(lines) - 1)

    anchor_x = pos_x * width - text_w / 2
    anchor_y = pos_y * height - text_h / 2

    if background:
        pad = int(padding * height / 1080)
        draw.rounded_rectangle(
            [
                anchor_x - pad,
                anchor_y - pad,
                anchor_x + text_w + pad,
                anchor_y + text_h + pad,
            ],
            radius=max(8, pad // 2),
            fill=background,
        )

    y = anchor_y
    for line, m, lh in zip(lines, metrics, line_heights):
        w = m[2] - m[0]
        if align == "left":
            x = anchor_x
        elif align == "right":
            x = anchor_x + text_w - w
        else:
            x = anchor_x + (text_w - w) / 2
        draw.text(
            (x - m[0], y - m[1]),
            line,
            font=font,
            fill=color,
            stroke_width=stroke_width,
            stroke_fill=stroke_fill,
        )
        y += lh + line_spacing


def render_title(text: str, style: TextStyle, width: int, height: int) -> Image.Image:
    scale = height / 1080
    size = max(12, round(style.font_size * scale))
    font = _font(font_path(), size)
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    max_chars = max(6, round(width / max(size * 0.95, 1)))
    lines = wrap_text(text, max_chars)[:3]
    _draw_block(
        draw,
        lines,
        font,
        width,
        height,
        color=parse_color(style.color),
        stroke_fill=parse_color(style.stroke_color),
        stroke_width=round(style.stroke_width * scale),
        pos_x=style.pos_x,
        pos_y=style.pos_y,
        align=style.align,
        background=parse_color(style.background, (0, 0, 0, 0)) if style.background else None,
        padding=round(style.padding * scale),
    )
    return image


def _layout_rows(text: str, style: CaptionStyle) -> list[str]:
    """Fit a legacy or hand-edited cue intact, including its final words."""
    n = max(1, style.max_lines)
    lines = [part.strip() for part in text.splitlines() if part.strip()]
    if len(lines) > n:
        lines = [" ".join(lines)]
    limit = max(1, style.max_chars_per_line)
    while True:
        rows = [row.strip() for part in lines for row in caption_rows(part, limit)]
        if len(rows) <= n:
            return rows
        # An edited cue can exceed the nominal column count. Increase the
        # measure and fit the font to the canvas instead of slicing off text.
        limit = max((len(text) + n - 1) // n, limit + max(1, limit // 6))


def render_caption(text: str, style: CaptionStyle, width: int, height: int) -> Image.Image:
    image = Image.new("RGBA", (width, height))
    lines = _layout_rows(text, style)
    if not lines:
        return image
    # Supersample only the label. Width and stroke scale with the shorter
    # dimension so a portrait proxy has the same type as its final render.
    factor = 2
    scale = min(width, height) * factor / 1080
    bg = parse_color(style.background, (0, 0, 0, 140))
    path, index = style.font, 0
    if style.font == "auto":
        path, index = (font_path(), 0) if bg[3] else _caption_face()
    size = max(12 * factor, round(style.font_size * scale))
    stroke = max(1, round(style.stroke_width * scale)) if style.stroke_width else 0
    spacing = round(style.line_spacing * scale)
    pad = round(style.padding * scale) if bg[3] else 0
    margin = max(2, round(12 * scale))
    available = max(1, int(width * factor * .88) - 2 * (margin + pad))
    # Prefer one line for a compact clause with a time, name or quantity.
    # Check the actual font before merging. Never shrink type for this or
    # override a line break the editor entered.
    compact = (len(lines) > 1 and len(text.splitlines()) == 1
               and compact_clause(text, style.max_chars_per_line))
    while True:
        try:
            font = _font(path, size, index)
        except OSError:
            # A project can move to another machine without its custom font
            # or with a different version of the system's font collection.
            path, index = font_path(), 0
            font = _font(path, size, index)
        if compact:
            left, _, right, _ = font.getbbox(text, stroke_width=stroke)
            if right - left <= available:
                lines = [text]
            compact = False
        metrics = [font.getbbox(line, stroke_width=stroke) for line in lines]
        tw = max(m[2] - m[0] for m in metrics)
        th = sum(m[3] - m[1] for m in metrics) + spacing * (len(lines) - 1)
        if tw <= available or size <= 2:
            break
        size = max(2, min(size - 1, int(size * available / tw)))
    label = Image.new("RGBA", (tw + (margin + pad) * 2, th + (margin + pad) * 2))
    draw = ImageDraw.Draw(label)
    if bg[3]:
        draw.rounded_rectangle((margin, margin, label.width - margin, label.height - margin),
                               radius=max(4, pad // 2), fill=bg)
    y = margin + pad
    for line, (left, top, right, bottom) in zip(lines, metrics):
        draw.text(((label.width - (right - left)) / 2 - left, y - top), line, font=font,
                  fill=parse_color(style.color), stroke_width=stroke, stroke_fill=parse_color(style.stroke_color))
        y += bottom - top + spacing
    if not bg[3]:
        shadow = Image.new("RGBA", label.size)
        # Carry contrast a little beyond the thin keyline. This keeps the
        # white lettering readable on bright images without a solid plaque.
        shade = label.getchannel("A").filter(ImageFilter.GaussianBlur(max(1, 3.3 * scale)))
        shade = shade.point(lambda alpha: min(205, alpha * 1.45))
        shadow.paste((0, 0, 0, 255), (0, round(1.4 * scale)), shade)
        label = Image.alpha_composite(shadow, label)
    label = label.resize((max(1, round(label.width / factor)), max(1, round(label.height / factor))),
                         Image.Resampling.LANCZOS)
    centre = round(style.pos_y * height)
    offset = min(max(0, centre - label.height // 2), max(0, height - label.height))
    image.alpha_composite(label, ((width - label.width) // 2, offset))
    return image


def save_png(image: Image.Image, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, "PNG")
    return path
