"""Compose kinetic copy and measurements with existing art.

Only the caller resolves project images. An external illustrator can provide
moving artwork to the same compositor as RGBA frames, never executable prompts.
"""

from __future__ import annotations

import math
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps

from va.core.models import Camera
from va.media.camera import viewport
from va.media.ffmpeg import which
from va.media.text import font_path
from va.sourcing.typography import _block, _style, _wrap

BLUE, INK, RED, PAPER, SKY, SUN = "#3044E6", "#171632", "#FF573E", "#FFF3D6", "#AFC9FF", "#FFCC49"
PALE, GOLD = "#FFF7E6", "#FFD39A"


def ease(t):
    return 1 - (1 - max(0.0, min(1.0, t))) ** 4


def smooth(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


@lru_cache(maxsize=96)
def face(size, weight):
    prefix = "/System/Library/Fonts/"
    fonts = {
        "bold": ("Hiragino Sans GB.ttc", 2),
        "text": ("Hiragino Sans GB.ttc", 0),
        "display": ("Supplemental/Songti.ttc", 3),
        "number": ("Avenir Next.ttc", 8),
        "fine": ("HelveticaNeue.ttc", 7),
    }
    path, index = fonts[weight]
    try:
        return ImageFont.truetype(prefix + path, size, index=index)
    except OSError:
        return ImageFont.truetype(font_path(), size)


@lru_cache(maxsize=64)
def _mask(text, px, weight, tracking, stroke):
    if not text.isascii() and weight in ("fine", "number"):
        weight = "text" if weight == "fine" else "bold"
    font = face(px, weight)
    words = text if tracking else [text]
    draw_at, left = [], 0.0
    for glyph in words:
        draw_at.append((glyph, left))
        left += font.getlength(glyph) + tracking
    pad = px
    mask = Image.new("L", (max(1, round(left) + 2 * pad), 3 * px))
    d = ImageDraw.Draw(mask)
    for s, x in draw_at:
        d.text((pad + x, pad), s, font=font, fill=255, stroke_width=stroke, anchor="lm")
    return mask.crop(mask.getbbox())


@lru_cache(maxsize=6)
def _grain(size):
    rng = np.random.default_rng(17)
    return Image.fromarray(np.clip(rng.normal(128, 4.1, size[::-1]), 0, 255).astype("uint8")).convert("RGB")


def _read(path):
    with Image.open(path) as im:
        im.thumbnail((4096, 4096), Image.Resampling.LANCZOS)
        return ImageOps.exif_transpose(im).convert("RGBA")


def _art_box(size, photo):
    w, h = size
    if h > w * 1.28:
        return w, round(h * (0.68 if photo else 0.57))
    return round(w * (0.68 if photo else 0.48)), h


def _crop(art, size, camera):
    """Frame the chosen point inside the picture portion of the composition."""
    w, h = art.size
    zoom = min(3.0, max(1.0, float(camera.get("zoom") or 1.0)))
    fx, fy = camera.get("focus") or (0.5, 0.5)
    aspect = size[0] / size[1]
    cw = min(w, h * aspect) / zoom
    ch = cw / aspect
    left = max(0, min(w - cw, w * float(fx) - cw / 2))
    top = max(0, min(h - ch, h * float(fy) - ch / 2))
    return art.resize(size, Image.Resampling.LANCZOS, box=(left, top, min(w, left + cw), min(h, top + ch)))


def supported(v):
    if v.get("type") == "text_card":
        return True
    params = v.get("params")
    if v.get("type") != "animation" or not isinstance(params, dict):
        return False
    items = params.get("items")
    return v.get("template") in ("count_up", "dot_grid") or (
        v.get("template") == "bar_compare" and isinstance(items, list) and 2 <= len(items) <= 3
    )


class Graphic:
    """One full-bleed composition. Positions and font sizes use short-side units."""

    def __init__(self, visual, size, seconds, *, art=None, background=None, chip=None, camera=None):
        from va.sourcing import motion

        if not supported(visual):
            raise ValueError("unsupported graphic")
        self.v, self.size, self.seconds = visual, size, seconds
        self.t = 0.0
        self.photo = visual.get("layout") == "photo"
        if self.photo and art is None:
            raise ValueError("photo layout needs an image")
        self.template = visual.get("template") if visual.get("type") == "animation" else "text_card"
        self.a = motion.normalize(visual)[1] if self.template != "text_card" else visual
        self.bg = background or {"cinema": INK, "paper": PAPER, "studio": BLUE}.get(visual.get("theme"), BLUE)
        self.k = min(size) / 1080
        self.w, self.h = size[0] / self.k, size[1] / self.k
        self.tall = self.h > self.w * 1.28
        self.ink, self.accent = (INK, BLUE) if self.bg in (PAPER, SKY, SUN) else (PAPER, SUN)
        self.art, self.chip = art, chip
        self.left = 0.082 * self.w
        if self.template == "text_card" and (
            not str(visual.get("text") or "").strip()
            or any(len(str(visual.get(k) or "")) > 160 for k in ("text", "translation", "kicker"))
        ):
            raise ValueError("graphic needs a short title and short supporting copy")
        if self.photo:
            self.ink, self.accent = PALE, GOLD
            # Bias the subject toward the open side. A soft matte protects
            # contrast behind the typography while retaining edge detail.
            x = np.linspace(0, 1, 1024)
            self.reframe = (
                camera is not None or self.tall or abs(art.width / art.height / (self.w / self.h) - 1) > 0.16
            )
            if self.reframe:
                # Blend all the way to the same background at the crop edge.
                spread = np.clip((x - 0.32) / (0.28 if self.tall else 0.32), 0, 1)
                m = (255 - 247 * spread**2 * (3 - 2 * spread)).astype("uint8")
            else:
                matte = 1 / (1 + np.exp((x - 0.5) * 17))
                m = (244 * matte + 8).astype("uint8")
            self.matte = Image.fromarray(m[:, None] if self.tall else m[None, :]).resize(size)
            self.art = art.convert("RGB")
            if camera is not None:
                self.art = _crop(self.art, _art_box(size, True), camera)
        elif art is not None:
            self.art = _crop(art.convert("RGBA"), _art_box(size, False), camera or {})

    def u(self, x):
        return round(x * self.k)

    def draw(
        self,
        text,
        x,
        y,
        px,
        color,
        width,
        *,
        weight="bold",
        delay=0.0,
        tracking=0,
        align=0.0,
        stroke=0,
        height=None,
        reveal=True,
    ):
        """Use actual ink bounds and a stationary clipping edge as the type rises."""
        if not text:
            return 0
        rate = ease((self.t - delay) / min(0.55, self.seconds * 0.32)) if reveal else 1.0
        # Bound the raster before drawing long labels, including counting frames.
        text = str(text)
        estimate = max(0.5, len(text) * (0.5 if text.isascii() else 0.8))
        shrink = min(1.0, 1.65 * width / (px * estimate), 1.8 * (height or self.h) / px)
        size = max(4, self.u(px * shrink))
        mask = _mask(text, size, weight, self.u(tracking * shrink), self.u(stroke * shrink))
        scale = min(1.0, self.u(width) / mask.width, self.u(height or self.h) / mask.height)
        if scale < 1.0:
            mask = mask.resize(
                (max(1, round(mask.width * scale)), max(1, round(mask.height * scale))), Image.Resampling.LANCZOS
            )
        left = self.u(x) - round(align * mask.width)
        top = self.u(y) - mask.height // 2
        rise = round((1.0 - rate) * mask.height * 0.92)
        if rate > 0:
            actual = mask.crop((0, 0, mask.width, mask.height - rise)) if rise else mask
            if rate < 0.96:
                actual = actual.point(lambda b: b * rate)
            self.img.paste(color, (left, top + rise, left + actual.width, top + mask.height), actual)
        return mask.width / self.k

    def _field(self, p):
        w, h = self.size
        t = 0.75 * p + 0.25 * smooth(p)
        if self.photo:
            sw, sh = self.art.size
            if self.reframe:
                fw, fh = (w, 0.68 * h) if self.tall else (0.68 * w, h)
                zoom = (1.02 + 0.05 * t) * max(fw / sw, fh / sh)
                dx = (sw - fw / zoom) * 0.5 - (w - fw) / zoom
                dy = (sh - fh / zoom) * 0.5 - (h - fh) / zoom
            else:
                zoom = (1.08 + 0.064 * t) * max(w / sw, h / sh)
                bw, bh = w / zoom, h / zoom
                dx, dy = ((sw - bw) * 0.22 - bw * (0.356 - 0.027 * t), (sh - bh) * 0.14)
            im = self.art.transform(
                (w, h),
                Image.Transform.AFFINE,
                (1 / zoom, 0, dx, 0, 1 / zoom, dy),
                Image.Resampling.BICUBIC,
                fillcolor=(20, 17, 16),
            )
            self.img = Image.composite(Image.new("RGB", self.size, (18, 16, 16)), im, self.matte)
        else:
            self.img = Image.new("RGB", self.size, self.bg)
            if self.art is not None:
                sw, sh = self.art.size
                inset = (1 - 1 / (1 + 0.055 * t)) * 0.5
                box = (sw * inset, sh * inset, sw * (1 - inset), sh * (1 - inset))
                img = self.art.resize((sw, sh), Image.Resampling.LANCZOS, box=box)
                self.img.paste(img, (w - sw, h - sh), img)
            elif self.artwork is None:
                if self.template == "dot_grid":
                    self._dots(p)
                elif self.template != "bar_compare":
                    self._ribbons(p)

    def _dots(self, p):
        """The counts stay fixed while a wave directs the eye across the sample."""
        from va.sourcing.motion import _grid_columns

        d = ImageDraw.Draw(self.img)
        n, hi = self.a["total"], self.a["highlight"]
        w, h = self.size
        width, height = (0.84 * w, 0.255 * h) if self.tall else (0.374 * w, 0.54 * h)
        cx, cy = (0.5 * w, 0.64 * h) if self.tall else (0.72 * w, 0.45 * h)
        cols = _grid_columns(n, width, height)
        rows = math.ceil(n / cols)
        cell = min(width / cols, height / rows)
        for i in range(n):
            row, col = divmod(i, cols)
            x, y = cx + (col - (cols - 1) / 2) * cell, cy + (row - (rows - 1) / 2) * cell
            phase = row / rows * 0.54 + col / cols * 0.46
            r = cell * (0.337 + 0.058 * math.cos(2 * math.pi * (1.4 * p - phase)))
            d.ellipse((x - r, y - r, x + r, y + r), fill=self.accent if i < hi else self.ink)

    def _ribbons(self, p):
        """A moving engraved edge for shots without an illustration."""
        d = ImageDraw.Draw(self.img)
        w, h = self.size
        for i in range(46):
            t = i / 45
            pts = []
            for j in range(90):
                x = j / 89.0
                y = (
                    0.69
                    + 0.34 * t
                    + 0.074 * math.cos(x * 5 - t * 2 + p * 2.4)
                    + 0.09 * math.sin(2.7 * x + p * 1.8)
                )
                pts.append((w * x, h * y) if self.tall else (w * y, h * x))
            d.line(pts, fill=self.accent if i % 6 else self.ink, width=max(1, self.u(3.5)), joint="curve")

    def _copy(self, p):
        a, w, h = self.a, self.w, self.h
        x = self.left
        width = w * (0.845 if self.tall else 0.402)
        art_present = self.art is not None or self.artwork is not None
        center = (0.228 if art_present else 0.327) if self.tall else 0.46
        if self.photo and self.tall:
            center = 0.255
        center *= h
        text = str(a.get("text") or "").strip()
        px = min(166 if not self.photo else 149, 0.129 * h)
        # Avoid an arbitrarily small line when a long label would fit on two.
        while px > 20:
            rows = _wrap(text, face(max(1, self.u(px)), "display" if self.photo else "bold"), self.u(width))
            if len(rows) <= 2:
                break
            px *= 0.91
        rows = rows or [text]
        step = min(px * 1.17, h * 0.133, h * (0.38 if self.tall else 0.67) / (len(rows) + 1.4))
        y0 = center - (len(rows) - 1) * 0.5 * step
        kicker = a.get("kicker")
        extra = a.get("translation")
        if kicker:
            self.draw(
                kicker,
                x,
                y0 - step * 0.99,
                48 if self.tall else 38,
                self.accent,
                width,
                weight="text" if self.photo else "bold",
                tracking=7 if self.photo else 2,
            )
        for i, row in enumerate(rows):
            focus = str(a.get("focus") or "").strip()
            c = self.accent if focus and focus in row else self.ink
            self.draw(
                row,
                x,
                y0 + i * step,
                px,
                c,
                width,
                weight="display" if self.photo else "bold",
                stroke=0 if self.photo else 3,
                tracking=14 if self.photo else 0,
                delay=0.045 + i * 0.09,
                height=step * 0.89,
            )
        if extra:
            self.draw(
                extra,
                x,
                y0 + (len(rows) - 1) * step + step * 0.9,
                44 if self.tall else 37,
                self.ink,
                width,
                weight="text",
                delay=0.18,
            )

    def _number(self, p):
        from va.sourcing.motion import _share_text

        a, w, h, x = self.a, self.w, self.h, self.left
        title = a.get("kicker") or a.get("title")
        detail = a.get("label") or ""
        if self.template == "dot_grid":
            value = _share_text(a["highlight"], a["total"])
            unit = ""
            detail = f"{a['highlight']} / {a['total']}   {detail}".strip()
        else:
            q = smooth(self.t / min(0.76, self.seconds * 0.38))
            num = a["value"] if q >= 1 else a["start"] + (a["value"] - a["start"]) * q
            value, unit = f"{num:,.{a['decimals']}f}", a["unit"]
        width = w * (0.837 if self.tall else 0.41)
        y = (0.235 if self.art is not None or self.artwork is not None else 0.3) if self.tall else 0.435
        if self.tall and self.photo:
            y = 0.25
        center = y * h
        face_name = "fine" if self.photo else "number"
        span = min(330 if self.tall else 260, h * 0.224)
        dy = span * 0.72

        # Numeric claims must not appear while the count shows a partial value.
        def ready(label):
            return self.template != "count_up" or q >= 1 or not any(c.isdigit() for c in (label or ""))

        if ready(title):
            self.draw(
                title,
                x,
                center - dy,
                61 if self.tall else 44,
                self.ink,
                width,
                weight="bold",
                tracking=1.2,
                reveal=False,
            )
        if value.startswith("约 "):
            used = self.draw("约", x, center, span * 0.43, self.accent, width * 0.14, weight="text", reveal=False)
            x += used + width * 0.032
            width -= x - self.left
            value = value.removeprefix("约 ")
        used = self.draw(
            value,
            x,
            center,
            460,
            self.accent,
            width * (0.79 if unit else 1),
            weight=face_name,
            height=span,
            tracking=-9 if not self.photo else -4,
            reveal=False,
        )
        if unit:
            self.draw(unit, x + used + 20, center + span * 0.29, 91, self.ink, width * 0.18, height=span * 0.39)
        if ready(detail):
            self.draw(
                detail,
                self.left,
                center + dy,
                59 if self.tall else 43,
                self.ink,
                width + x - self.left,
                delay=0.12,
                weight="bold",
            )

    def _measures(self, p):
        a, w, h, x = self.a, self.w, self.h, self.left
        items = a["items"]
        n = len(items)
        width = w * (0.83 if self.tall else 0.394)
        top = max(i["value"] for i in items)
        gap = width * (0.14 if n == 2 else 0.08)
        slot = (width - (n - 1) * gap) / n
        y = h * (0.262 if self.tall else 0.436)
        cap = min(slot * 0.52, h * 0.148)
        if self.tall and not self.photo:
            y, cap = h * 0.23, min(slot * 0.52, h * 0.112)
        if a["title"]:
            self.draw(a["title"], x, y - cap * 1.48, 46, self.ink, width, weight="text", tracking=4, reveal=False)
        grow = 0.13 + 0.87 * smooth(self.t / min(1.18, self.seconds * 0.46))
        d = ImageDraw.Draw(self.img)
        for i, item in enumerate(items):
            start = x + (slot + gap) * i
            amount = item["value"]
            self.draw(
                item["label"],
                start,
                y - cap * 0.83,
                41,
                self.accent,
                slot,
                weight="text",
                delay=i * 0.085,
                tracking=5,
            )
            self.draw(
                format(amount, ",.15g"),
                start,
                y,
                cap * 1.5,
                self.ink,
                slot,
                weight="fine",
                delay=0.045 + i * 0.09,
                height=cap,
            )
            self.draw(
                a["unit"],
                start,
                y + cap * 0.806,
                39,
                self.ink,
                slot,
                weight="text",
                delay=0.13 + i * 0.09,
                tracking=2,
            )
            # Both bars have the same units, baseline and time function.
            length = self.u(slot * amount / top * grow)
            for j in range(0, length, max(2, self.u(7))):
                c = self.accent if j < length * 0.95 else self.ink
                l = self.u(start) + j
                d.line((l, self.u(y + cap * 1.22), l, self.u(y + cap * 1.44)), fill=c, width=max(1, self.u(2)))

    def _columns(self, p):
        a, w, h = self.a, self.w, self.h
        items = a["items"]
        top = max(i["value"] for i in items)
        gap = w * 0.028
        slot = (0.84 * w - (len(items) - 1) * gap) / len(items)
        d = ImageDraw.Draw(self.img)
        growth = 0.10 + 0.90 * ease(self.t / min(0.94, self.seconds * 0.48))
        if a["title"]:
            self.draw(
                a["title"],
                self.left,
                h * 0.171,
                105 if self.tall else 74,
                self.ink,
                0.84 * w,
                height=h * 0.089,
                stroke=1.6,
            )
        for i, it in enumerate(items):
            x = self.left + (slot + gap) * i
            highlight = it["highlight"] or (not any(v["highlight"] for v in items) and it["value"] == top)
            c = self.accent if highlight else self.ink
            y1 = h * 0.733
            y0 = y1 - h * 0.333 * growth * it["value"] / top
            if y1 > y0:
                d.rectangle((self.u(x), self.u(y0), self.u(x + slot), self.u(y1)), fill=c)
                # Printed hatching rising from a single baseline.
                depth = min(y1 - y0, h * 0.11)
                for stripe in range(math.ceil(depth / 12)):
                    j = (stripe + (p * 5) % 1) * 12
                    if j >= depth:
                        break
                    y = self.u(y1 - j)
                    d.line(
                        (self.u(x), y, self.u(x + slot), y),
                        fill=self.bg,
                        width=max(1, self.u(3 * (1 - j / depth))),
                    )
            val = format(it["value"], ",.15g")
            used = self.draw(
                val,
                x,
                y0 - h * 0.108,
                h * 0.108,
                c,
                slot * (0.72 if a["unit"] else 0.96),
                weight="number",
                height=h * 0.083,
                reveal=False,
            )
            self.draw(a["unit"], x + used + slot * 0.03, y0 - h * 0.09, 48, self.ink, slot * 0.25, reveal=False)
            self.draw(it["label"], x, y0 - h * 0.033, 52, self.ink, slot, weight="bold", reveal=False)

    def frame(self, p, artwork=None):
        self.t, self.artwork = p * self.seconds, artwork
        self._field(p)
        if artwork is not None:
            self.img.paste(artwork, (0, 0), artwork)
        if self.template == "bar_compare":
            (self._measures if self.art is not None else self._columns)(p)
        elif self.template == "text_card":
            self._copy(p)
        else:
            self._number(p)
        if not self.photo:
            self.img = ImageChops.add(self.img, _grain(self.size), offset=-128)
        if self.chip is not None:
            self.img.paste(self.chip, (0, 0), self.chip)
        return self.img


def render(visual, out: Path, seconds: float, size, images, fps=25, *, camera=None):
    name = visual.get("art_asset")
    if name not in ("", None) and (not isinstance(name, str) or name not in images):
        raise ValueError("graphic art_asset must name an available project image")
    art = _read(images[name]) if name else None
    scene = Graphic(visual, size, seconds, art=art, camera=camera or {})
    return encode(out, seconds, size, lambda p: scene.frame(p), fps)


def _headline_box(samples, size, wide, block, above):
    """Prefer clear space at both ends of a move. Compute once so type stays still."""
    w, h = size
    edge = np.zeros((160, 160))
    for view in samples:
        gy, gx = np.gradient(np.asarray(view.convert("L"), dtype=float))
        edge = np.maximum(edge, np.hypot(gx, gy))
    choices = []
    for scale in (1., .88, .76):
        tw, th = max(1, round(block.width * scale)), max(1, round(block.height * scale))
        left = round(w * .074) if wide else (w - tw) // 2
        desired = round(h * (.45 if wide else .25)) - th // 2
        first = max(above + round(.015 * h), round(.18 * h) if wide else 0)
        last = max(first, round(h * (.68 if wide else .37)) - th)
        for top in [max(first, min(last, desired)), *np.linspace(first, last, 16, dtype=int)]:
            y0, y1 = max(0, int(160 * top / h) - 1), int(160 * (top + th) / h) + 3
            x0, x1 = int(160 * left / w), int(160 * (left + tw) / w) + 2
            density = edge[y0:y1, x0:x1].mean()
            penalty = 5 * (1 - scale) + 7 * abs(top - desired) / h
            choices.append((density + penalty, left, int(top), tw, th))
    return min(choices)[1:]


def render_headline(text, picture: Path, chip: Path, out: Path, seconds: float, size, *, theme=None, camera=None):
    """Print a short title over a full-frame generated still. The art moves
    separately from the ink and attribution, both fixed to the screen."""
    mark = _read(chip)
    if not mark.getbbox() or mark.size != tuple(size):
        raise ValueError("missing or mismatched AI label")
    return _compose_title(text, _read(picture).convert("RGB"), mark, out, seconds, tuple(size),
                          theme, Camera.model_validate({"motion": "push", **(camera or {})}))


def render_frame_title(text, picture: Path, out: Path, seconds: float, size, *, theme=None) -> Path:
    """Typeset an already-labelled frame without moving or relabelling it.

    The caller must verify that the source is from an adopted, marked AI take.
    """
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("a frame title needs a positive duration")
    with Image.open(picture) as image:
        if image.size != tuple(size):
            raise ValueError("a frame title must keep the original frame size")
        source = image.convert("RGB")
    if picture.resolve() == out.with_suffix(".png").resolve():
        raise ValueError("a frame title needs its own output path")
    return _compose_title(text, source, None, out, seconds, source.size, theme, Camera())


def _title_matte(size, wide, bounds, protected_top):
    """Feather only the reading area, preserving a pre-existing source label."""
    w, h = size
    left, top, tw, th = bounds
    y, x = np.ogrid[0:1:256j, 0:1:256j]
    edge = np.clip(((x - (left + tw) / w) / .26 if wide else (y - (top + th) / h) / .21), 0., 1.)
    field = 1 - edge**2 * (3 - 2 * edge)
    if wide:
        field = field * np.clip(1 - np.maximum(0., np.abs(y - (top + .5 * th) / h) - .5 * th / h) / .39, 0, 1)
    if protected_top:
        ascent = np.clip((y * h - protected_top) / max(1, top - protected_top), 0., 1.)
        descent = np.clip((.75 * h - y * h) / max(1, .75 * h - top - th), 0., 1.)
        field = field * np.minimum(ascent, descent)
    matte = Image.fromarray((255 * field).astype("uint8")).resize(size)
    if protected_top:
        matte.paste(0, (0, 0, w, protected_top))
        matte.paste(0, (0, int(.75 * h), w, h))
    return matte


def _compose_title(text, source, mark, out, seconds, size, theme, move):
    if not isinstance(text, str) or not 0 < len(text.strip()) <= 20:
        raise ValueError("headline must be 1–20 characters")
    w, h = size
    wide, side = w > 1.2 * h, min(size)
    st = _style(theme)
    width = w * (.41 if wide else .83)
    block = _block(text.strip(), width, h * (.43 if wide else .22),
                   side * .15, min(side * .105, 1.78 * width / len(text.strip())),
                   title=True, left=wide, theme=st.theme)
    # The extracted frame already carries the original attribution. Reserve
    # the entire top band, including the chip's minimum size at low resolution.
    above = mark.getbbox()[3] if mark is not None else max(math.ceil(h * .14), round(.085 * h) + 16)
    start, end = (viewport(source.size, size, move, p) for p in (0., 1.))

    def crop(p):
        # Reach the same framing as user photos, but cap motion on quick cuts.
        t = min(1., seconds / 4) * (.58 * p + .42 * smooth(p))
        return tuple(a + t * (b - a) for a, b in zip(start, end))

    samples = (source.resize((160, 160), box=crop(p)) for p in (0., 1.))
    left, top, tw, th = _headline_box(samples, size, wide, block, above)
    mask = block.mask.resize((tw, th), Image.Resampling.LANCZOS)
    matte = _title_matte(size, wide, (left, top, tw, th), above if mark is None else 0)
    # Lift dark paper backgrounds or subdue bright highlights under light ink.
    wash = Image.new("RGB", size, st.bg_top if st.theme == "paper" else st.bg_bottom)
    strength = [max(0, 1 - 100 / max(1, 255 - v if st.theme == "paper" else v)) for v in range(256)]
    alpha = [round(255 * (.15 + .85 * a)) for a in strength]

    def frame(p):
        image = source.copy() if mark is None else source.resize(size, Image.Resampling.BICUBIC, box=crop(p))
        opacity = image.convert("L").point(alpha)
        reveal = ease(p * seconds / min(.58, seconds * .34))
        tint = matte if mark is not None or reveal >= 1 else matte.point(lambda v: round(v * reveal))
        image.paste(wash, (0, 0), ImageChops.multiply(tint, opacity))
        if reveal > 0:
            ty = top + round((1 - reveal) * side * .045)
            ink = mask if reveal >= 1 else mask.point(lambda v: round(v * reveal))
            image.paste(st.ink, (left, ty, left + tw, ty + th), ink)
        if mark is not None:
            image.paste(mark, (0, 0), mark)
        return image

    if mark is None and .08 <= seconds <= 1.5:
        # The title enters over a fixed frame. Use a lossless intermediate to
        # preserve the corner pixels. Longer holds must remain true stills.
        try:
            return encode(out.with_suffix(".mp4"), seconds, size, frame, lossless_rgb=True)
        except RuntimeError:
            # Some bundled builds only support the standard YUV encoder.
            pass
    if start == end:
        # A deliberate hold is a still, not a frozen or truncated video.
        out = out.with_suffix(".png")
        out.parent.mkdir(parents=True, exist_ok=True)
        frame(1.).save(out)
        return out
    return encode(out, seconds, size, frame)


def encode(out, seconds, size, frame, fps=25, *, lossless_rgb=False):
    w, h = size
    count = max(1, round(fps * seconds))
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile() as log:
        cmd = [
            which("ffmpeg"),
            "-loglevel",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{w}x{h}",
            "-r",
            str(fps),
            "-i",
            "-",
            "-an",
            "-c:v",
            "libx264rgb" if lossless_rgb else "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "0" if lossless_rgb else "15",
            "-pix_fmt",
            "rgb24" if lossless_rgb else "yuv420p",
            "-movflags",
            "+faststart",
            str(out),
        ]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=log) as proc:
            try:
                for i in range(count):
                    proc.stdin.write(frame(i / (count - 1) if count > 1 else 1.0).tobytes())
            except BrokenPipeError:
                pass
        if proc.returncode:
            log.seek(0)
            raise RuntimeError(log.read().decode("utf-8", "replace")[-500:])
    return out
