"""One printed cutout per observed object, with a staggered settling motion."""
from __future__ import annotations

import math
import re
from functools import lru_cache
from typing import TYPE_CHECKING

import numpy as np
from PIL import Image, ImageChops, ImageDraw

from va.sourcing.graphic import _mask

if TYPE_CHECKING:
    from va.sourcing.motion import Frame

SYMBOLS = ("book", "shirt", "plant", "car", "house", "apple", "bottle", "parcel")
DOC = ("{symbol:" + "|".join(SYMBOLS) + ", total, highlight, title?, label?, reveal_at?}："
       "用插画逐件数清真实物品，依次为书、短袖、盆栽、汽车、房屋、苹果、瓶子、包裹。"
       "每件对应一个实物，total 为 1–60 的整数，highlight 为其中需强调的件数（0–total）。"
       "title 点题，label 说明强调对象，宜各 10 字内，画面自动排出件数比。"
       "若旁白先报总数再揭晓结果，reveal_at 填从本镜头开始到揭晓的秒数（0–15），title 勿提前说出答案。"
       "省略则首帧显示结果。不能从百分比反推、虚构样本或借物喻人。")


def prepare(raw: dict) -> dict:
    from va.sourcing.motion import _prep_grid

    symbol = raw.get("symbol")
    if symbol not in SYMBOLS:
        raise ValueError(f"pictogram needs one of {SYMBOLS}")
    try:
        counts = _prep_grid({key: raw.get(key) for key in ("total", "highlight")})
    except ValueError as exc:
        raise ValueError("pictogram needs integer counts, 1 <= total <= 60 and 0 <= highlight <= total") from exc
    n, hi = counts["total"], counts["highlight"]
    if n > 60:
        raise ValueError("pictogram total must be 1-60")

    def copy(key):
        value = raw.get(key)
        if value is None:
            return ""
        if not isinstance(value, str) or len(value) > 32:
            raise ValueError(f"pictogram {key} must be a short string")
        value = " ".join(value.split())
        if re.fullmatch(rf"{hi}\s*[/／]\s*{n}", value):
            return ""
        return value

    title, label = copy("title"), copy("label")
    # If the same words were supplied twice, save them for the cue in a timed shot.
    if title == label:
        if "reveal_at" in raw:
            title = ""
        else:
            label = ""
    params = dict(symbol=symbol, total=n, highlight=hi, title=title, label=label)
    if "reveal_at" in raw:
        seconds = raw["reveal_at"]
        if type(seconds) not in (int, float) or not 0 <= seconds <= 15:
            raise ValueError("pictogram reveal_at must be a number from 0 to 15 seconds")
        params["reveal_at"] = seconds
    return params


# Artwork is drawn once at 6 pixels per design unit. A tuple of six coordinates
# is a cubic Bézier segment; short segments and seams share the same pen.
_INK, _PAPER = "#211831", "#fff4ce"
_RED, _SUN, _MINT, _SHADE = "#ff5034", "#ffbf21", "#5cdbb0", "#b92539"


class _Print:
    def __init__(self):
        self.im = Image.new("RGBA", (600, 600))
        self.d = ImageDraw.Draw(self.im)

    def path(self, *points, fill=None, ink=_INK, pen=2.5):
        xy = []
        for pt in points:
            if len(pt) == 2:
                xy.append(pt)
            else:
                x, y = xy[-1]
                a, b, c, d, e, f = pt
                for i in range(1, 21):
                    t = i / 20
                    s = 1 - t
                    xy.append((x*s**3 + 3*a*t*s*s + 3*c*t*t*s + e*t**3,
                               y*s**3 + 3*b*t*s*s + 3*d*t*t*s + f*t**3))
        line = [(round(6*x), round(6*y)) for x, y in xy]
        if fill:
            self.d.polygon(line, fill)
            line.append(line[0])
        if ink:
            self.d.line(line, ink, round(pen*6), joint="curve")

    def oval(self, x, y, rx, ry, fill, ink=_INK, pen=2.5):
        self.d.ellipse(((x-rx)*6, (y-ry)*6, (x+rx)*6, (y+ry)*6),
                       fill, ink, width=round(pen*6))

    def book(self):
        # Bound spine, curved page block, ribbon and stamped sun over a landscape.
        self.path((19, 22), (19, 12, 24, 10, 30, 10), (79, 10), (79, 76), (71, 89),
                  (25, 89), (20, 89, 18, 86, 18, 81), fill=_SHADE)
        self.path((26, 73), (77, 73), (74, 77, 74, 83, 76, 86), (27, 86),
                  (17, 86, 17, 73, 26, 73), fill=_PAPER, pen=1.7)
        self.path((27, 78), (69, 78), ink="#92594a", pen=1.2)
        self.path((52, 77), (63, 77), (63, 94), (57, 90), (52, 94), fill=_MINT, pen=1.6)
        self.path((20, 79), (20, 18), (20, 12, 24, 9, 30, 9), (80, 9), (80, 73),
                  (28, 73), (24, 73, 20, 75, 20, 79), fill=_RED)
        self.path((31, 10), (31, 72), pen=1.7)
        self.path((24, 20), (24, 65), ink=_SUN, pen=2)
        self.oval(55, 38, 15, 15, _SUN, None)
        self.path((33, 52), (49, 37), (58, 46), (66, 39), (79, 52), (79, 56),
                  (33, 56), fill=_INK, ink=None)
        self.path((43, 63), (68, 63), ink=_PAPER, pen=2.2)

    def shirt(self):
        self.path((8, 32), (19, 17), (38, 10), (62, 10), (81, 17), (92, 33),
                  (77, 44), (72, 37), (75, 84), (61, 89, 37, 89, 25, 84),
                  (28, 37), (23, 44), fill=_RED)
        self.path((38, 10), (62, 10), (60, 25, 40, 25, 38, 10), fill=_INK)
        self.path((35, 11), (38, 32, 62, 32, 65, 11), ink=_PAPER, pen=3)
        self.path((28, 37), (32, 26), (29, 80), (36, 75), (34, 85), (26, 83),
                  fill=_SHADE, ink=None)
        self.path((11, 28), (25, 39), ink=_SUN, pen=4)
        self.path((89, 29), (75, 39), ink=_SUN, pen=4)
        self.path((27, 79), (40, 83, 59, 83, 73, 79), ink=_INK, pen=1.4)
        self.path((54, 34), (67, 34), (67, 47), (61, 51), (54, 47),
                  fill=_SUN, pen=1.8)
        self.path((54, 38), (67, 38), pen=1.4)
        self.path((69, 62), (63, 71), (69, 68), fill=_SHADE, ink=None)

    def plant(self):
        self.path((51, 64), (51, 46), (46, 27), (56, 13), pen=3)
        for x, y, side in [(45, 32, -1), (52, 43, 1), (47, 55, -1), (49, 25, 1)]:
            tip = (x+29*side, y-17)
            self.path((x, y), (x+side*17, y+3, x+side*26, y-3, *tip),
                      (x+side*13, y-21, x+side*2, y-17, x, y),
                      fill=_MINT if side < 0 else "#b9e141", pen=2.4)
            self.path((x, y), (x+side*18, y-11), pen=1.7)
        self.path((28, 61), (72, 61), (66, 89), (33, 89), fill=_RED)
        self.path((31, 64), (70, 64), (69, 71), (32, 68), fill=_SHADE, ink=None)
        self.path((25, 55), (75, 55), (75, 64), (25, 64), fill=_SUN)
        self.path((34, 71), (36, 83), ink=_PAPER, pen=2.4)
        self.path((46, 73), (50, 77), (54, 73), (58, 77), (62, 73), ink=_SUN, pen=2.3)

    def car(self):
        self.path((10, 47), (16, 29), (19, 24, 22, 23, 29, 23), (52, 23),
                  (63, 23, 68, 32, 74, 43), (86, 46), (93, 47, 94, 55, 92, 65),
                  (9, 65), (7, 59), fill=_RED)
        self.path((18, 42), (23, 29), (38, 29), (38, 42), fill=_MINT, pen=2.1)
        self.path((44, 42), (44, 29), (54, 29), (60, 29, 63, 36, 67, 42),
                  fill=_MINT, pen=2.1)
        for x in (25, 50):
            self.path((x, 40), (x+6, 31), ink=_PAPER, pen=2.5)
        self.path((10, 59), (92, 59), ink=_SUN, pen=4)
        self.path((41, 43), (41, 62), pen=1.5)
        self.path((45, 48), (52, 48), pen=2.2)
        self.oval(87, 52, 5, 4, _SUN, pen=1.6)
        for x in (26, 73):
            self.oval(x, 65, 12, 12, _INK)
            self.oval(x, 65, 6, 6, _PAPER, None)
            self.oval(x, 65, 2.5, 2.5, _INK, None)

    def house(self):
        self.path((63, 15), (74, 15), (74, 40), (63, 40), fill=_SUN)
        self.path((18, 46), (50, 18), (82, 46), (82, 86), (18, 86), fill=_SUN)
        self.path((20, 46), (50, 20), (81, 46), (81, 59), (50, 32), (20, 59),
                  fill="#ec6e28", ink=None)
        self.path((8, 44), (50, 9), (92, 44), (85, 52), (50, 23), (15, 52), fill=_RED)
        self.oval(50, 41, 6, 6, _MINT, pen=2)
        self.path((29, 86), (29, 57), (46, 57), (46, 86), fill=_RED)
        self.oval(41, 72, 1.7, 1.7, _INK, None)
        self.path((55, 55), (73, 55), (73, 73), (55, 73), fill=_MINT)
        self.path((64, 56), (64, 72), pen=1.5)
        self.path((56, 64), (72, 64), pen=1.5)
        self.path((13, 86), (87, 86), pen=4)

    def apple(self):
        self.path((49, 31), (18, 16, 4, 47, 25, 80), (34, 95, 42, 88, 50, 87),
                  (61, 88, 68, 95, 77, 78), (97, 41, 78, 17, 49, 31), fill=_RED)
        self.path((51, 84), (74, 80, 80, 56, 81, 45), (85, 63, 72, 93, 61, 86),
                  fill=_SHADE, ink=None)
        self.path((49, 34), (48, 13, 63, 6, 78, 10), (75, 23, 63, 31, 49, 27), fill=_MINT)
        self.path((51, 27), (68, 16), pen=1.7)
        self.path((50, 36), (47, 24, 45, 16, 37, 12), pen=4)
        self.path((25, 51), (26, 42, 31, 37, 37, 37), ink=_PAPER, pen=5)
        self.oval(25, 58, 2.2, 2.2, _PAPER, None)
        for x, y in ((61, 67), (68, 63), (65, 57), (58, 61), (54, 70)):
            self.oval(x, y, 1.5, 1.5, _SUN, None)

    def bottle(self):
        self.path((39, 15), (61, 15), (61, 26), (61, 32, 73, 34, 73, 44),
                  (73, 82), (73, 91, 67, 91, 62, 91), (38, 91), (27, 91, 27, 87, 27, 81),
                  (27, 44), (27, 33, 39, 32, 39, 26), fill=_MINT)
        self.path((36, 8), (64, 8), (64, 18), (36, 18), fill=_RED)
        for x in range(41, 62, 5):
            self.path((x, 10), (x, 16), pen=1.2)
        self.path((34, 46), (33, 37, 44, 37, 44, 29), pen=3, ink=_PAPER)
        self.path((27, 46), (73, 46), (73, 78), (27, 78), fill=_RED, pen=2)
        self.oval(50, 62, 12, 12, _SUN, _PAPER, 2)
        for t in range(6):
            self.path((50, 62), (50+10*math.cos(t*math.pi/3), 62+10*math.sin(t*math.pi/3)),
                      pen=1.5, ink=_PAPER)
        self.path((34, 80), (34, 85), pen=3, ink=_PAPER)

    def parcel(self):
        self.path((11, 27), (50, 10), (89, 27), (89, 72), (50, 90), (11, 72), fill=_SUN)
        self.path((50, 44), (89, 27), (89, 72), (50, 90), fill="#e5822d")
        self.path((11, 27), (50, 44), (89, 27), (50, 10), fill="#ffdd82")
        self.path((24, 21), (37, 16), (76, 33), (76, 51), (70, 50), (64, 56),
                  (64, 39), fill=_RED, pen=2)
        self.path((64, 39), (76, 33), pen=1.5)
        self.path((17, 43), (39, 53), (39, 71), (17, 61), fill=_PAPER, pen=1.6)
        for i, width in enumerate((1, 3, 1, 2, 1)):
            x, y = 21+i*3.5, 49+i*1.5
            self.path((x, y), (x, y+9), pen=width)
        self.path((74, 72), (84, 67), pen=2)


@lru_cache(maxsize=16)
def _print(symbol: str, active: bool) -> Image.Image:
    art = _Print()
    getattr(art, symbol)()
    alpha = art.im.getchannel("A")
    # Cut to a warm paper edge, leaving a small offset shadow. Keep the grain
    # fixed to the print so the animation never resamples random noise in time.
    rim = Image.new("L", alpha.size)
    for i in range(12):
        t = math.pi * i / 6
        rim = ImageChops.lighter(rim, ImageChops.offset(alpha, round(13*math.cos(t)), round(13*math.sin(t))))
    sheet = Image.new("RGBA", alpha.size, (0, 0, 0, 0))
    sheet.paste((24, 12, 32, 93), mask=ImageChops.offset(rim, 7, 12))
    sheet.paste("#fffadc", mask=rim)
    sheet.paste(art.im, mask=alpha)
    data = np.array(sheet)
    rgb = data[:, :, :3].astype(np.float32)
    if not active:
        grey = rgb.mean(axis=2, keepdims=True)
        rgb = grey * [.63, .63, .60] + [45, 61, 82]
    noise = np.random.default_rng(71).normal(0, 10, (*rgb.shape[:2], 1))
    data[:, :, :3] = np.clip(rgb + noise, 0, 255)
    return Image.fromarray(data)


@lru_cache(maxsize=8)
def _cutout(symbol: str, active: bool, side: int) -> Image.Image:
    # Cache a single resolution per shot, never each intermediate zoom.
    return _print(symbol, active).resize((side, side), Image.Resampling.LANCZOS)


def _pose(symbol: str, active: bool, side: int, scale: float, angle: float, tint: float = 1.):
    src = _cutout(symbol, active, min(side, 600))
    if active and tint < 1:
        src = Image.blend(_cutout(symbol, False, src.width), src, tint)
    edge = math.ceil(1.12 * side)
    k = src.width / (side * scale)
    c, s = math.cos(math.radians(angle))*k, math.sin(math.radians(angle))*k
    dx, dy = (src.width - edge*(c-s)) / 2, (src.width - edge*(s+c)) / 2
    return src.transform((edge, edge), Image.Transform.AFFINE,
                         (c, -s, dx, s, c, dy), resample=Image.Resampling.BILINEAR)


def _objects(f: Frame, p: float, a: dict, cx, cy, width, height, reveal: float):
    from va.sourcing.motion import _grid_columns, ease, ease_io, seg

    n, hi = a["total"], a["highlight"]
    # Compact narrow bottles and low vehicles without stretching the illustration.
    pitch_x = {"bottle": .74, "book": .89, "plant": .90}.get(a["symbol"], 1.)
    pitch_y = .78 if a["symbol"] == "car" else 1.
    cols = _grid_columns(n, width / pitch_x, height / pitch_y)
    rows = math.ceil(n / cols)
    cell = min(width / (cols*pitch_x), height / (rows*pitch_y))
    for i in range(n):
        row, col = divmod(i, cols)
        count = min(cols, n-row*cols)
        x = cx + (col - (count-1)/2) * cell * pitch_x
        y = cy + (row - (rows-1)/2) * cell * pitch_y
        phase = .37 * i / max(1, n-1)
        t = seg(p, phase, phase + .29)
        rest = 1 - ease_io(t)
        jump = math.sin(math.pi*t)**2
        direction = (-1, 1, 1, -1, 1)[i % 5]
        angle = direction * (3 + 12*rest - 8*jump)
        y += cell*(.044*rest - .055*jump)
        # Colour the entire subset at once. A staggered recolouring would show
        # a smaller observation while the printed ratio already gives the answer.
        active = i < hi and reveal > 0
        if active and reveal < 1:
            pulse = math.sin(math.pi*reveal)**2
            angle -= direction * 6 * pulse
            y -= cell * .036 * pulse
        item = _pose(a["symbol"], active, max(1, f.u(cell)), .97 - .16*rest + .035*jump,
                     angle, ease(reveal * 2))
        f.img.paste(item, (f.u(x)-item.width//2, f.u(y)-item.height//2), item)


def _number(f: Frame, mask, x, y, width, height, ink):
    l, t = f.u(x), f.u(y)
    w, h = max(1, f.u(width)), max(1, f.u(height))
    f.img.paste(ink, (l, t, l+w, t+h), mask.resize((w, h), Image.Resampling.LANCZOS))


def _fraction(f: Frame, a: dict, cx, cy, width, height, reveal: float):
    from va.sourcing.motion import ease

    bottom = _mask(str(a["total"]), 300, "number", -8, 0)
    aspect = bottom.width / bottom.height
    full = min(height, width / aspect)
    if reveal == 0:
        _number(f, bottom, cx-.5*full*aspect, cy-.5*full, full*aspect, full, f.st.ink)
        return

    # Move the same total into the denominator as the numerator opens beside it.
    top = _mask(str(a["highlight"]), 300, "number", -8, 0)
    # Use the ink bounds of the two numerals so 1/1 and 59/60 share a baseline.
    left = top.width / top.height
    t = ease(reveal)
    target = min(height, width / (left + .72*aspect + .72))
    size = t * target
    denominator = .72*size + (1-t)*full
    x = cx - ((left + .72)*size + denominator*aspect) / 2
    y = cy - .5*size + .5*(1-t)*full
    red = "#cf331e" if f.st.theme == "paper" else "#ffbd3a"
    _number(f, top, x, y, size*left, size, red)
    _number(f, bottom, x+(left+.72)*size, y+size-denominator, denominator*aspect, denominator, f.st.ink)
    f.line([(x + (left+.55)*size, y), (x + (left+.17)*size, y+size)], size*.075, f.st.ink)
    # A pair of tapered brush marks directs the eye to the selected count.
    for i in range(2):
        x0, y0 = x - .06*size, y - .04*size
        f.d.polygon([(f.u(x0 + a*size), f.u(y0 + b*size)) for a, b in
                     ([(.06, .05), (-.12, -.04), (-.09, -.1)] if i == 0 else
                      [(.12, .01), (.03, -.14), (.10, -.16)])], fill=red)


def draw(f: Frame, p: float, a: dict) -> None:
    from va.sourcing.motion import clamp, ease

    w, h = f.w, f.h
    title, label = a["title"], a["label"]
    # The renderer owns the wall clock. A normalized shot position alone cannot
    # tell whether the narration has reached the cue in a long shot.
    reveal = clamp(a.get("_reveal_progress", 0)) if "reveal_at" in a else 1.
    shift = ease(reveal) if label else 0.
    if w > 1.3*h:
        _objects(f, p, a, .666*w, .417*h, .53*w, .607*h, reveal)
        cy = (.414 + .07*(bool(title)-shift)) * h
        _fraction(f, a, .226*w, cy, .285*w, .171*h, reveal)
        f.label(.226*w, cy-.187*h, title, 75, .30*w, f.st.ink, rows=2, max_h=.15*h)
        if shift:
            f.label(.226*w, cy+.187*h, label, 64, .30*w, f.st.ink, shift, rows=2, max_h=.15*h)
    else:
        top = .208 if title else .109
        _objects(f, p, a, .5*w, (top+.576)*h/2, .857*w, (.576-top)*h, reveal)
        f.label(.5*w, .141*h, title, 84, .84*w, f.st.ink, rows=2, max_h=.103*h)
        # First clear the space to the right of the count for the caption.
        cx = .5 - .227*ease(reveal*2.5) if label else .5
        _fraction(f, a, cx*w, .657*h, (.39 if label else .65)*w, .113*h, reveal)
        if label and reveal > .3:
            f.label(.699*w, .657*h, label, 67, .437*w, f.st.ink, ease((reveal-.3)/.7),
                    rows=2, max_h=.128*h)
