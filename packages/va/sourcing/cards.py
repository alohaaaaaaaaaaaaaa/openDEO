"""Low-cost generators: text cards, quote cards, source chips.

render_type produces an animated MP4, the still helpers produce PNGs. They become ordinary assets
(origin=generated) and go through the same timeline, render and QC as user
footage. The model only chooses a generator and fills its parameters.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from va.media.text import balance_lines, font_path
from va.sourcing.typography import _wrap, render_type


@dataclass(frozen=True)
class Theme:
    background: tuple[int, int, int] = (14, 14, 16)
    ink: tuple[int, int, int] = (236, 234, 228)
    mute: tuple[int, int, int] = (150, 148, 142)
    accent: tuple[int, int, int] = (214, 120, 92)


DARK = Theme()
LIGHT = Theme(background=(244, 242, 236), ink=(28, 28, 26), mute=(110, 108, 102), accent=(180, 70, 43))


def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(font_path(), size)


def _lines(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> list[str]:
    """Wrap by measured width (works for mixed CJK and Latin)."""
    out: list[str] = []
    for para in text.split("\n"):
        line = ""
        for ch in para:
            trial = line + ch
            if draw.textlength(trial, font=font) <= max_width or not line:
                line = trial
            else:
                cut = line.rfind(" ")
                if cut > 0 and ch != " ":
                    out.append(line[:cut])
                    line = line[cut + 1:] + ch
                else:
                    out.append(line)
                    line = ch.lstrip()
        out.append(line)
    return balance_lines(out)



def text_card(text: str, out: Path, size: tuple[int, int] = (1920, 1080), theme: Theme = DARK,
              kicker: str | None = None) -> Path:
    """A full-frame statement card: one short sentence, optional small label above."""
    w, h = size
    img = Image.new("RGB", size, theme.background)
    d = ImageDraw.Draw(img)
    body = _font(int(h * 0.07))
    margin = int(w * 0.12)
    lines = _lines(d, text, body, w - 2 * margin)
    line_h = int(h * 0.07 * 1.45)
    y = (h - line_h * len(lines)) // 2
    if kicker:
        k = _font(int(h * 0.026))
        d.text((margin, y - int(h * 0.07)), kicker, font=k, fill=theme.accent)
    for line in lines:
        d.text((margin, y), line, font=body, fill=theme.ink)
        y += line_h
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return out


def quote_card(original: str, out: Path, translation: str | None = None, source: str | None = None,
               size: tuple[int, int] = (1920, 1080), theme: Theme = DARK) -> Path:
    """Original quote, optional translation below, source line in the top-left corner."""
    w, h = size
    img = Image.new("RGB", size, theme.background)
    d = ImageDraw.Draw(img)
    margin = int(w * 0.1)
    orig_font = _font(int(h * 0.05))
    tr_font = _font(int(h * 0.042))
    orig = _lines(d, original, orig_font, w - 2 * margin)
    tr = _lines(d, translation, tr_font, w - 2 * margin) if translation else []
    oh, th = int(h * 0.05 * 1.5), int(h * 0.042 * 1.6)
    block = oh * len(orig) + (int(h * 0.05) + th * len(tr) if tr else 0)
    y = (h - block) // 2
    for line in orig:
        d.text((margin, y), line, font=orig_font, fill=theme.mute if tr else theme.ink)
        y += oh
    if tr:
        y += int(h * 0.05)
        for line in tr:
            d.text((margin, y), line, font=tr_font, fill=theme.ink)
            y += th
    if source:
        d.text((int(w * 0.03), int(h * 0.04)), source, font=_font(int(h * 0.022)), fill=theme.mute)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return out


def source_chip(text: str, out: Path, size: tuple[int, int] = (1920, 1080), corner: str = "top-left") -> Path:
    img = chip_image(text, size, corner)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return out


def chip_image(text: str, size: tuple[int, int], corner: str = "top-left") -> Image.Image:
    """Two lines at most, away from the subtitle area. Keep the licence suffix."""
    w, h = size
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    text = " ".join(text.split())
    if text:
        side = min(size)
        font = _font(max(8, round(side * (.026 if h > w else .023))))
        pad = max(2, round(side * .011))
        limit = int(w * .72)
        rows = _wrap(text, font, limit)
        if len(rows) > 2:
            # Keep both the source identifier and the author/licence at the end.
            # The full, unshortened attribution accompanies the project.
            rows = [rows[0], rows[-1]]
            for i in (0, 1):
                while rows[i] and font.getlength(rows[i] + "…") > limit:
                    rows[i] = rows[i][1:] if i else rows[i][:-1]
            rows[0] = rows[0].rstrip() + "…"
        tw = max(round(font.getlength(line)) for line in rows) + 2 * pad
        step = round(font.size * 1.34)
        th = step * len(rows) + pad
        mx, my = round(w * .05), round(h * (.085 if h > w else .055))
        x = mx if "left" in corner else w - mx - tw
        y = h - my - th if "bottom" in corner else my
        d.rounded_rectangle((x, y, x + tw, y + th), radius=pad // 2, fill=(3, 8, 9, 152))
        for i, line in enumerate(rows):
            d.text((x + pad, y + pad // 2 + (i + .5) * step), line,
                   font=font, anchor="lm", fill=(242, 243, 237, 246))
    return img


__all__ = ["DARK", "LIGHT", "Theme", "quote_card", "render_type", "source_chip", "text_card"]
