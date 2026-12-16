"""Kinetic type for source material and chapter titles.

Text is typeset once into supersampled masks. A virtual camera follows a
phrase, then pulls back to the complete, unabridged quotation. Its source
and translation stay in screen space so the reader can keep their place.
"""

from __future__ import annotations

import math
import re
import subprocess
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from va.media.ffmpeg import which
from va.media.text import font_path

_LATIN = "/System/Library/Fonts/HelveticaNeue.ttc"
_SONG = "/System/Library/Fonts/Supplemental/Songti.ttc"
_NOTO = "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc"
_CLOSING = "·｜、。，；：！？）》】」』’”.,!?:;)]%"
_OPENING = "《（【「『‘“(["
_WORDS = re.compile(r"[a-zA-Z0-9]+(?:[.'’/-][a-zA-Z0-9]+)*|\S|[ \t]+")


Color = tuple[int, int, int]


@dataclass(frozen=True)
class Style:
    """Shared ink, accent and surface colors for type and data graphics."""
    bg_top: Color = (14, 35, 44)
    bg_bottom: Color = (3, 6, 9)
    ink: Color = (248, 246, 234)
    mute: Color = (173, 195, 201)
    accent: Color = (250, 205, 129)
    accent2: Color = (135, 203, 195)
    line: Color = (65, 93, 104)
    box: Color = (4, 10, 12)
    theme: str = "cinema"


_STYLES = {
    "cinema": Style(),
    "paper": Style(theme="paper", bg_top=(255, 252, 241), bg_bottom=(234, 225, 207),
                   ink=(39, 36, 31), mute=(91, 79, 64), accent=(160, 58, 31),
                   accent2=(34, 92, 76), line=(186, 174, 151), box=(255, 251, 236)),
    "studio": Style(theme="studio", bg_top=(52, 99, 231), bg_bottom=(11, 29, 105),
                    ink=(255, 252, 236), mute=(215, 230, 255), accent=(255, 233, 157),
                    accent2=(146, 240, 252), line=(92, 127, 206), box=(12, 33, 123)),
}


def _style(theme) -> Style:
    return _STYLES.get(str(theme), _STYLES["cinema"])


@lru_cache(maxsize=4)
def _surface(size: tuple[int, int], style: Style) -> Image.Image:
    """Static lighting in normalized coordinates. Keep paper grain locked to the surface."""
    w, h = size
    y, x = np.ogrid[0:1:512j, 0:1:512j]
    if style.theme == "paper":
        field = .16 + .8 * np.exp(-1.2 * (x - .31) ** 2 - 1.7 * (y - .25) ** 2)
    else:
        # Raking light over the outer edge of a curved cobalt surface.
        radius = np.sqrt(((x - 1.17) * 1.25) ** 2 + (y - 1.22) ** 2)
        field = .12 + .46 * np.exp(-2.6 * (x - .13) ** 2 - 3.1 * (y - .1) ** 2)
        edge = .5 + .5 * np.tanh((radius - .835) / .009)
        field += .67 * np.exp(-8 * np.maximum(0, radius - .835)) * edge + .1 * (1 - edge)
        field += .54 * np.exp(-5 * (x - .99) ** 2 - 8 * (y - .97) ** 2)
    grad = Image.fromarray(np.clip(field * 255, 0, 255).astype("uint8")).resize(size)
    sheet = Image.composite(Image.new("RGB", size, style.bg_top), Image.new("RGB", size, style.bg_bottom), grad)
    if style.theme == "paper":
        # Generate a small monochrome tile so even a supersampled chart stays inexpensive.
        noise = np.random.default_rng(4).normal(128, 2.5, (384, 384))
        tile = Image.fromarray(noise.astype("uint8")).convert("RGB")
        for top in range(0, h, tile.height):
            for left in range(0, w, tile.width):
                box = left, top, min(left + tile.width, w), min(top + tile.height, h)
                paper = sheet.crop(box)
                sheet.paste(ImageChops.add(paper, tile.crop((0, 0, *paper.size)), offset=-128), box)
    return sheet


@lru_cache(maxsize=128)
def _display_font(theme: str, latin: bool, size: int) -> ImageFont.FreeTypeFont:
    """Prefer optical display faces; fall back to the installed CJK font."""
    size = max(1, size)
    if theme == "paper":
        choices = ([("/System/Library/Fonts/Supplemental/Baskerville.ttc", 0),
                    ("/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf", 0)] if latin else
                   [(_SONG, 1), (_NOTO, 0)])
    else:
        choices = ([("/System/Library/Fonts/Avenir Next.ttc", 2),
                    ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 0)] if latin else
                   [("/System/Library/Fonts/Hiragino Sans GB.ttc", 2),
                    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", 0)])
    for path, index in choices:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size, index=index)
            except OSError:
                continue
    return _font(font_path(), size)


@lru_cache(maxsize=64)
def _font(path: str, size: int):
    # The first face in Apple's Songti collection is Black.
    if path == _SONG:
        try:
            return ImageFont.truetype(path, size, index=1)
        except OSError:
            pass
    return ImageFont.truetype(path, size)


def _ease(t: float) -> float:
    t = max(0., min(1., t))
    return t * t * (3 - 2 * t)


def _wrap(text: str, font, width: int) -> list[str]:
    """Break on word boundaries and avoid leaving punctuation on its own."""
    lines = []
    for paragraph in text.splitlines():
        start = len(lines)
        row = ""
        for word in _WORDS.findall(paragraph.strip()):
            if not row:
                word = word.lstrip()
            if row and font.getlength(row + word) > width:
                keep = ""
                if word[0] in _CLOSING or row[-1] in _OPENING:
                    keep, row = row[-1:], row[:-1]
                if row.strip():
                    lines.append(row.rstrip())
                row = keep
                word = word.lstrip()
            if font.getlength(word) > width:
                for ch in word:
                    if row and font.getlength(row + ch) > width:
                        lines.append(row)
                        row = ""
                    row += ch
            else:
                row += word
        if row.strip():
            lines.append(row)
        # Prefer semantic breaks in a pair of lines and avoid orphan endings.
        if len(lines) - start == 2:
            best = float("inf")
            for boundary in _WORDS.finditer(paragraph):
                k = boundary.start()
                a, b = paragraph[:k].strip(), paragraph[k:].strip()
                if not a or not b or b[0] in _CLOSING or a[-1] in _OPENING:
                    continue
                wa, wb = font.getlength(a), font.getlength(b)
                if max(wa, wb) > width:
                    continue
                cost = abs(wa - wb) - (.7 * width if a[-1] in _CLOSING else 0)
                if cost < best:
                    best = cost
                    lines[start:] = [a, b]
    return lines


@dataclass
class _Block:
    mask: Image.Image
    scale: float
    focus: float
    rows: int
    focus_width: float = 0.

    @property
    def width(self) -> float:
        return self.mask.width / self.scale

    @property
    def height(self) -> float:
        return self.mask.height / self.scale


def _block(text, width, height, preferred, minimum, *, focus="", title=False, left=False, theme="cinema") -> _Block:
    """Fit all lines, including explicit breaks, at a common optical size."""
    path = font_path()
    if title:
        path = next((p for p in (_SONG, _NOTO) if Path(p).exists()), path)
    elif text.isascii() and Path(_LATIN).exists():
        path = _LATIN
    # A little extra tracking on spare chapter titles.
    track = title and theme != "studio" and len(text) <= 9 and all("\u3400" <= c <= "\u9fff" for c in text)
    density = 3
    maximum = max(1, round(preferred * density))
    floor = max(1, round(minimum * density))
    def face(px):
        return _font(path, px) if theme == "cinema" else _display_font(theme, text.isascii(), px)

    font = face(maximum)
    length = max(font.getlength(line) for line in text.splitlines())
    if track:
        length += maximum * .115 * (len(text) - 1)
    px = min(maximum, max(floor, int(maximum * width * density / max(length, 1))))
    # Do not lose the tail of a paragraph when a translation or credit is long.
    while True:
        font = face(px)
        tracking = round(px * .115) if track else 0
        lines = _wrap(text, font, max(px, int(width * density) - tracking * (len(text) - 1)))
        pitch = int(px * (1.45 if left else 1.32))
        if len(lines) * pitch <= height * density or px <= 4:
            break
        px = max(4, min(px - 1, int(px * math.sqrt(height * density / (pitch * len(lines))))))
    widths = [font.getlength(line) + tracking * (len(line) - 1) for line in lines]
    pad = px // 2 + 3
    mask = Image.new("L", (math.ceil(max(widths)) + 2 * pad, pitch * len(lines) + 2 * pad))
    draw = ImageDraw.Draw(mask)
    x_focus = None
    for i, (line, line_w) in enumerate(zip(lines, widths)):
        x = pad if left else (mask.width - line_w) * .5
        y = pad + pitch * i
        if focus and focus in line and x_focus is None:
            n = line.index(focus)
            x_focus = x + font.getlength(line[:n]) + font.getlength(focus) / 2 + tracking * (n + (len(focus) - 1) / 2)
        for part in (line if tracking else [line]):
            draw.text((x, y), part, fill=255, font=font)
            if tracking:
                x += font.getlength(part) + tracking
    box = mask.getbbox()
    if not box:
        raise ValueError("empty text layer")
    ink = mask.crop(box)
    scale = max(density, ink.width / width, ink.height / height)
    anchor = (x_focus - box[0]) / ink.width if x_focus is not None else .5
    span = (font.getlength(focus) + tracking * (len(focus) - 1)) / ink.width if x_focus is not None else 0.
    return _Block(ink, scale, anchor, len(lines), span)


@lru_cache(maxsize=4)
def _film(size: tuple[int, int], title: bool) -> Image.Image:
    # Fine fixed grain and a soft directional wash behind the reading plane.
    w, h = size
    y, x = np.ogrid[-.5:.5:complex(h), -.5:.5:complex(w)]
    field = np.exp(-4.4 * x**2 - 38 * (y + .024 + x * (.13 if title else 0))**2)
    field += .18 * np.exp(-6 * (x + .28)**2 - 4 * (y - .18)**2)
    field += np.random.default_rng(0).normal(0, .041, size=(h, w))
    tint = (28, 21, 15) if title else (15, 24, 23)
    return Image.fromarray(np.clip([4, 6, 7] + field[..., None] * tint, 0, 255).astype("uint8"))


def _paste(frame, block, x, y, color):
    w, h = max(1, round(block.width)), max(1, round(block.height))
    mask = block.mask.resize((w, h), Image.Resampling.LANCZOS)
    frame.paste(color, (round(x), round(y), round(x) + w, round(y) + h), mask)


class _Composition:
    def __init__(self, visual: dict, size: tuple[int, int], seconds: float):
        w, h = size
        small = min(size)
        title = visual["type"] == "text_card"
        self.title = title and not str(visual.get("translation") or "").strip()
        text = str(visual.get("text" if title else "quote") or "").strip()
        if not text:
            raise ValueError("type card needs readable text")
        focus = str(visual.get("focus") or "").strip()
        self.cue = .29
        if visual.get("focus_at") is not None:
            self.cue = min(.68, max(.06, float(visual["focus_at"]) / seconds))
        self.travel = min(1., max(0., (seconds - .7) / 2.1))
        self.style = _style(visual.get("theme"))
        if self.style.theme != "cinema":
            self._layout(visual, size, text, focus)
            return
        self.base = _film(size, self.title).copy()
        # Quote source, translation and title kicker share one safe margin.
        inset = w * .078
        if self.title:
            self.main = _block(text, w * .76, h * .42, small * .142, small * .061, title=True, focus=focus)
            self.cy = h * .505
            kicker = str(visual.get("kicker") or "").strip()
            if kicker:
                label = _block(kicker, w * .72, h * .075, small * .033, small * .023)
                _paste(self.base, label, (w - label.width) / 2, self.cy - self.main.height * .62
                       - small * .066 - label.height, (223, 182, 139))
        else:
            source = str(visual.get("kicker" if title else "source") or "").strip()
            tr = str(visual.get("translation") or "").strip()
            if tr == text:
                tr = ""
            self.main = _block(text, w * .85, h * .29, small * .083, small * .043, focus=focus)
            self.cy = h * (.455 if tr and self.main.rows > 1 else .492)
            if source:
                label = _block(source, w - 2 * inset, h * .1, small * .024, small * .02, left=True)
                _paste(self.base, label, inset, h * .065, (161, 176, 171))
            if tr:
                tr_block = _block(tr, w - 2 * inset, h * .205, small * .049, small * .041, left=True)
                _paste(self.base, tr_block, inset, h * .665, (235, 236, 227))

        self.bloom = max(1, small * .012)

    def _layout(self, visual: dict, size: tuple[int, int], text: str, focus: str) -> None:
        """Optically center the whole reading group, including its byline and translation."""
        st = self.style
        w, h = size
        small = min(size)
        self.base = _surface(size, st).copy()
        centered = st.theme == "paper" and self.title
        preferred = (.165 if centered else .192) if self.title else .12
        minimum = .085 if self.title else (.075 if w < h else .066)
        self.main = _block(text, .79*w, (.36 if self.title else .29)*h, preferred*small, minimum*small,
                           focus=focus, left=not centered, title=self.title, theme=st.theme)
        caption = str(visual.get("translation") or "").strip()
        source = str(visual.get("source" if visual["type"] == "quote_card" else "kicker") or "").strip()
        label = _block(source, .78*w, .085*h, (.036 if w >= h else .042)*small, .027*small,
                       left=not centered) if source else None
        tr = _block(caption, .78*w, .165*h, .053*small, .039*small, left=True) if caption and caption != text else None
        before = label.height + .062*small if label else 0
        after = tr.height + .078*small if tr else 0
        top = .49*h - (before + self.main.height + after)/2
        self.cy = top + before + self.main.height/2
        self.left = (w-self.main.width)/2 if centered else .105*w
        if label:
            x = (w-label.width)/2 if centered else self.left
            _paste(self.base, label, x, top, st.accent if st.theme == "paper" else st.accent2)
        if tr:
            _paste(self.base, tr, self.left, self.cy + self.main.height/2 + .078*small, st.ink)

    def _themed_frame(self, p: float) -> Image.Image:
        frame = self.base.copy()
        m, st = self.main, self.style
        small = min(frame.size)
        paper = st.theme == "paper"
        if paper:
            # A slow approach to the printed line. The selected word stays registered.
            z = 1 - (.017 + .03*self.travel) * (1 - p)
            x = self.left + m.width * m.focus * (1 - z)
            y = self.cy - m.height*z/2
        else:
            # Set the headline on its baseline with a short, decelerating glide.
            settle = (1 - min(1., p/.42)) ** 3
            z = 1 - .017 * (1 - p)
            x = self.left - small * (.034*self.travel*settle + .007*(1-p))
            y = self.cy - m.height*z/2 + small * .026*self.travel*settle
        pad = max(3, round(small*.006))
        x0, y0 = int(x) - pad, int(y) - pad
        width, height = math.ceil(m.width*z) + 2*pad, math.ceil(m.height*z) + 2*pad
        # Filter at half-pixel intervals before reduction to keep moving serifs smooth.
        k = m.scale / z
        mask = m.mask.transform((width*2, height*2), Image.Transform.AFFINE,
                                (k/2, 0, (x0-x)*k, 0, k/2, (y0-y)*k), Image.Resampling.BICUBIC)
        mask = mask.resize((width, height), Image.Resampling.LANCZOS)
        if paper:
            if p < .18:
                mask = mask.filter(ImageFilter.GaussianBlur(small*.0012*(1 - _ease(p/.18))))
            frame.paste(st.ink, (x0, y0), mask)
            # A single restrained annotation, only when its target is unambiguous.
            if m.rows == 1 and (m.focus_width or self.title):
                extent = min(m.focus_width*m.width, .36*small) if m.focus_width else .104*small
                anchor = x + m.focus*m.width*z
                a = anchor - extent/2
                b = a + extent*_ease((p - self.cue + .15)/.3)
                baseline = self.cy + m.height/2 + small*.029
                if b-a >= 1:
                    ImageDraw.Draw(frame).line((a, baseline, b, baseline), fill=st.accent, width=max(1, round(small*.003)))
        else:
            # Cool reflected light follows the phrase, without hiding any letters.
            center = m.focus + .62 * (p-self.cue)
            u = (np.arange(width) + x0 - x - m.width*z*center) / (.175*small)
            strength = np.exp(-u**2) * (1 - _ease((p-self.cue)/.32))
            ramp = Image.fromarray((strength*255).astype("uint8")[None, :])
            wash = Image.composite(Image.new("RGB", ramp.size, st.accent2), Image.new("RGB", ramp.size, st.ink), ramp)
            frame.paste(wash.resize(mask.size), (x0, y0), mask)
        return frame

    def frame(self, p: float) -> Image.Image:
        if self.style.theme != "cinema":
            return self._themed_frame(p)
        frame = self.base.copy()
        w, h = frame.size
        m = self.main
        # Keep a short credit or a wrapped paragraph completely in frame.
        # For a wide line pause at the phrase, then reveal its full context.
        single = m.rows == 1 and not self.title
        peak = min(2.48, h * .136 / m.height) if single else 1.09
        if m.width < .6 * w or not single:
            peak = min(peak, .92 * w / m.width, 1.21)
        settle = _ease((p - self.cue * .62) / (.83 - self.cue * .62))
        z = 1 + self.travel * (peak - 1) * (1 - settle) + .018 * (1 - p)
        width = m.width * z
        location = m.focus + .16 * (_ease(p / self.cue) - 1) + .18 * _ease((p - self.cue) / .38)
        offset = max(0., (width - w) / 2 + .04 * w)
        cx = .5 * w + max(-offset, min(offset, (.5 - location) * width))
        x = cx - width / 2
        y = self.cy - m.height * z / 2
        halo = round(self.bloom * 3)
        x0, y0 = max(0, int(x) - halo), max(0, int(y) - halo)
        x1, y1 = min(w, int(x + width) + halo + 1), min(h, int(y + m.height * z) + halo + 1)
        # Fractional source positions avoid a one-pixel staircase on slow moves.
        k = m.scale / z
        mask = m.mask.transform((x1 - x0, y1 - y0), Image.Transform.AFFINE,
                                (k, 0, (x0 - x) * k, 0, k, (y0 - y) * k), Image.Resampling.BICUBIC)
        beam = x + width * location
        u = np.arange(x0, x1) - beam
        shade = .4 + .6 * np.exp(-(u / (w * .215))**2)
        clear = (.9 if self.title else .79) * settle
        shade = clear + (1 - clear) * shade
        if self.title:
            # Let the key light travel through the title instead of a hard wipe.
            shade *= .52 + .48 * _ease(p / .28)
        brightness = Image.fromarray((shade * 255).astype("uint8")[None, :])
        frame.paste((255, 217, 165) if self.title else (178, 251, 221), (x0, y0, x1, y1),
                    mask.filter(ImageFilter.GaussianBlur(self.bloom)).point(lambda a: a * .37))
        ink = ImageChops.multiply(mask, brightness.resize(mask.size))
        frame.paste((255, 243, 217) if self.title else (246, 251, 241), (x0, y0, x1, y1), ink)
        return frame


def render_type(visual: dict, out: Path, seconds: float, size: tuple[int, int] = (1920, 1080),
                fps: int = 25) -> Path:
    """Render a silent H.264 title or quotation. Optional focus_at is in seconds."""
    if visual.get("type") not in {"text_card", "quote_card"}:
        raise ValueError("expected text_card or quote_card")
    if min(size) < 32 or any(v % 2 for v in size) or fps <= 0 or not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("two even dimensions >= 32 and positive duration and fps required")
    scene = _Composition(visual, size, seconds)
    w, h = size
    count = max(1, round(fps * seconds))
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile() as log:
        args = [which("ffmpeg"), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-an", "-c:v", "libx264",
                "-preset", "veryfast", "-crf", "15", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]
        with subprocess.Popen(args, stdin=subprocess.PIPE, stderr=log) as enc:
            try:
                for i in range(count):
                    enc.stdin.write(scene.frame(i / (count - 1) if count > 1 else 1.).tobytes())
            except BrokenPipeError:
                pass
        if enc.returncode:
            log.seek(0)
            raise RuntimeError(f"type card encode failed: {log.read().decode('utf8','replace')[-500:]}")
    return out
