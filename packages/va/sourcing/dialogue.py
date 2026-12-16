"""A handheld insert. An outgoing question and up to two incoming messages."""
from __future__ import annotations

import math
from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from va.sourcing.typography import _display_font
from va.sourcing.vignette import (
    BUTTER, INK, IVORY, _Brush, _LIGHT, _beat, _ease, _print_light,
)

DOC = ("{question, reply, correction?}：手持手机特写，右边发出问题，左边收到回复。"
       "同一人更正答复时才填 correction，原回复淡下，新回复接在下方。"
       "每条 1–26 字，直接写对话，宜短。给两轮回复留足阅读时间，不冒充真实聊天记录。")


def prepare(raw: dict) -> dict:
    result = {}
    for name in ("question", "reply", "correction"):
        if name == "correction" and name not in raw:
            continue
        value = raw.get(name)
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= 26:
            raise ValueError(f"dialogue {name} needs 1–26 characters")
        result[name] = " ".join(value.split())
    return result


def draw(f, p, a):
    _Phone(f, p, a).paint()


def _round(b, color, x, y, w, h, r):
    r = min(r, w*.5, h*.5)
    u, v = x+w, y+h
    c = .448*r
    b.fill(color, x+r, y, (u-r, y), (u-c, y, u, y+c, u, y+r),
           (u, v-r), (u, v-c, u-c, v, u-r, v), (x+r, v),
           (x+c, v, x, v-c, x, v-r), (x, y+r), (x, y+c, x+c, y, x+r, y))


@lru_cache(maxsize=3)
def _desk(size, theme):
    """Defocused reverse angle of the desk, with the mug in the upper left."""
    w, h = size
    wall, _, _, _, _, _, wood, light, shade = _LIGHT[theme]
    ratio = min(size) / 1080
    canvas = Image.new("RGB", size, wood)
    b = _Brush(ImageDraw.Draw(canvas), w*.5, h*.5, ratio)
    b.fill(light, -1420, -1800, (-580, -1800), (1530, 1800), (665, 1800))
    b.fill(wood, -969, -1800, (-878, -1800), (1230, 1800), (1146, 1800))
    b.line(shade, 7, -2600, 620, (2600, -178))
    c = b.at(-741, -131, 27)
    c.oval(shade, 21, 85, 207)
    c.oval(shade, -1, 3, 188)
    _round(c, BUTTER, -44, -266, 88, 126, 37)
    _round(c, shade, -20, -241, 40, 73, 19)
    c.oval(BUTTER, 0, 10, 170)
    c.oval(IVORY, 0, -11, 166)
    c.oval("#633044", 0, -11, 146)
    c.oval("#38243A", 6, -17, 129)
    c.fill("#AD6958", -118, -50, (-82, -141, 39, -147, 74, -93), (7, -115, -56, -125, -118, -50))
    c.oval(IVORY, -107, 26, 11)
    c.oval(IVORY, -90, 51, 6)
    c = b.at(711, 132, 15)
    _round(c, shade, -161, -580, 580, 920, 33)
    _round(c, wall, -157, -606, 558, 926, 26)
    _round(c, "#F0C590" if theme == "paper" else "#B3B7CF", -144, -595, 535, 904, 15)
    for y in range(-509, 294, 55):
        c.line(light, 3, -106, y, (375, y))
    for y in range(-538, 283, 59):
        _round(c, INK, -176, y, 66, 14, 7)
    pen = c.at(97, -80, 17)
    _round(pen, shade, -16, -392, 46, 596, 5)
    _round(pen, BUTTER, -25, -409, 46, 596, 6)
    pen.line(IVORY, 8, -18, -361, (-18, 173))
    pen.fill(IVORY, -25, 185, (21, 185), (0, 254))
    pen.fill(INK, -7, 232, (8, 232), (0, 254))
    _round(pen, "#DC5544", -25, -431, 46, 48, 9)
    return canvas.filter(ImageFilter.GaussianBlur(ratio*12))


# Keep the rasterized letters at the same size throughout a take. Measure
# Chinese punctuation and mixed Latin text in the actual face used to paint.
@lru_cache(maxsize=64)
def _lettering(text, px, max_width, angle):
    for size in range(px, 0, -1):
        font = _display_font("studio", text.isascii(), size)
        if font.getlength(text) <= max_width:
            rows = [text]
            break
        candidates = []
        for i in range(1, len(text)):
            left, right = text[:i].rstrip(), text[i:].lstrip()
            if not left or not right:
                continue
            a, b = font.getlength(left), font.getlength(right)
            if max(a, b) > max_width:
                continue
            score = abs(a-b)
            if right[0] in "，。；、！？：）】」？！,.?:!" or left[-1] in "（【「":
                if size > .82*px:
                    continue
                score += max_width*2
            if text[i-1:i+1].isascii() and text[i-1:i+1].isalnum():
                score += max_width
            if left[-1] in "，。；、！？：,.?!":
                score -= max_width*.21
            candidates.append((score, [left, right]))
        if candidates:
            rows = min(candidates)[1]
            break
    else:
        raise ValueError("dialogue frame too small for text")
    advance = math.ceil(size*1.23)
    boxes = [font.getbbox(row) for row in rows]
    width = max(hi-lo for lo, _, hi, _ in boxes)
    mask = Image.new("L", (max(1, width+2), advance*len(rows)))
    pen = ImageDraw.Draw(mask)
    for i, (row, (x, y, _, v)) in enumerate(zip(rows, boxes)):
        pen.text((1-x, round(advance*(i+.5)-(v+y)*.5)), row, fill=255, font=font)
    return mask.size, mask.rotate(-angle, resample=Image.Resampling.BICUBIC, expand=True)


def _tint(c1, c2, fraction):
    return tuple(round(a+(b-a)*fraction) for a, b in zip(c1, c2))


class _Message:
    def __init__(self, b, text, outgoing, px):
        (w, h), self.mask = _lettering(text, round(px*b.k), round(636*b.k), b.degrees)
        self.width = max(114, w/b.k + 66)
        self.height = h/b.k + 39
        self.x = (368-self.width*.5) * (1 if outgoing else -1)
        self.outgoing = outgoing

    def paint(self, image, b, y, arrival, dim=0., sent=1.):
        if arrival <= 0:
            return
        direction = 1 if self.outgoing else -1
        x = self.x + direction*18*(1-arrival)
        if self.outgoing:
            x += (1-sent)*(-391+self.width*.5-x)
        y += 43*(1-arrival) - 5*math.sin(arrival*math.pi)
        w, h = self.width, self.height
        x0, y0 = x-w*.5, y-h*.5
        edge = x+direction*w*.5
        color = (48, 78, 221) if self.outgoing else _tint((255, 244, 213), (173, 184, 211), dim)
        ink = (255, 255, 250) if self.outgoing else _tint((23, 22, 47), (69, 79, 109), dim)
        shadow = "#131834"
        tail = y+h*.5-2
        if arrival < 1:
            pad = 60
            x1, y1 = b.xy(x0-pad, y0-pad)
            x2, y2 = b.xy(x0+w+pad, y0+h+pad)
            box = tuple(map(round, (x1, y1, x2, y2)))
            old = image.crop(box)
        if self.outgoing:
            color = _tint((34, 43, 71), color, min(1, sent*3))
        layers = ((7, shadow), (0, color)) if sent else ()
        for dy, fill in layers:
            _round(b, fill, x0, y0+dy, w, h, 44)
            b.fill(fill, edge-58*direction, tail+dy, (edge-26*direction, tail-46+dy),
                   (edge, tail-49+dy), (edge, tail-17+dy, edge+13*direction, tail+dy),
                   (edge+1*direction, tail+2+dy, edge-20*direction, tail-9+dy),
                   (edge-36*direction, tail+dy))
        cx, cy = b.xy(x, y)
        mask = self.mask
        image.paste(ink, (round(cx-mask.width/2), round(cy-mask.height/2)), mask)
        if arrival < 1:
            image.paste(Image.blend(old, image.crop(box), arrival), box)


_SKIN = "#FFAD7B"
_SHADE = "#D55A4B"
_RIM = "#FFD5A0"


def _grip(b, p):
    """The left palm and fingertips behind the phone."""
    b.fill(_SHADE, -492, 518, (-461, 269, 96, 156, 422, 216),
           (583, 284, 510, 774, 370, 1019), (71, 1953), (-1093, 2002),
           (-879, 1183, -732, 894, -492, 518))
    for i, (v, size) in enumerate(((300, .92), (473, 1), (633, .92), (786, .75))):
        q = b.at(427, v+4*math.sin(6*p+i), -15+i*6, size)
        q.fill(_SHADE, -83, -52, (154, -175, 191, 57, 51, 92), (-11, 104))
        q.fill(_SKIN, -59, -63, (91, -136, 163, 12, 69, 52), (29, 86), (-42, 68))
        q.line(_RIM, 9, 6, -74, (75, -88, 99, -24))
        q.line(_SHADE, 6, 80, -40, (79, 11, 27, 24))


def _thumb(b, p):
    # A close thumb follows the changing pressure on the rim.
    q = b.at(-440, 320 + 25*math.sin(5*p), 3 + 3*math.sin(6*p))
    q.fill(_SHADE, -16, -14, (45, 4, 72, 143, 37, 221), (26, 280, 1, 435, 25, 583),
           (-125, 909, -178, 1439, -181, 2000), (-700, 2061), (-396, 751, -302, 222, -104, 128))
    q.fill(_SKIN, -74, -1, (-29, -53, 47, -2, 48, 91), (46, 277, -25, 363, -17, 539),
           (-16, 760, -201, 992, -277, 1822), (-821, 1864),
           (-437, 846, -274, 435, -204, 362), (-100, 227, -161, 113, -74, -1))
    q.fill(_RIM, -72, -3, (-29, -52, 11, -11, 18, 12), (-77, 3, -98, 146, -110, 219),
           (-137, 114, -100, 26, -72, -3))
    q.fill("#F3896F", -73, 125, (-67, -34, 24, -25, 19, 103), (17, 145, -40, 161, -73, 125))
    q.fill("#FFD0AE", -67, 111, (-52, -23, 23, -28, 15, 97), (9, 133, -30, 142, -67, 111))
    q.line(IVORY, 6, -53, 93, (-49, 31, -20, 27))
    q.line(_SHADE, 6, -89, 231, (-40, 196, 9, 229))
    q.line(_SHADE, 4, -69, 249, (-42, 229, -11, 241))
    q.fill(_SHADE, -21, 347, (-161, 573, -85, 638, -266, 823), (-89, 696, 39, 528, -21, 347))
    q.line(_SHADE, 8, -192, 492, (-238, 616, -358, 721))


def _hardware(b):
    # Painted metal lip, buttons set into the rail, gasket, glass and lens.
    _round(b, INK, -452, 9, 925, 1727, 119)
    _round(b, "#4663CA", -450, 6, 919, 1716, 115)
    _round(b, "#90A5FF", -454, 0, 905, 1708, 117)
    _round(b, IVORY, -448, 2, 878, 1689, 113)
    _round(b, "#101327", -445, 10, 894, 1694, 111)
    _round(b, "#3B3D5D", -429, 25, 859, 1660, 102)
    _round(b, "#202842", -427, 27, 855, 1656, 100)
    _round(b, "#162139", -424, 37, 849, 300, 96)
    b.fill("#202842", -426, 230, (426, 132), (426, 356), (-426, 356))
    _round(b, "#0B0D1D", -119, 53, 238, 55, 27)
    b.oval("#354360", 85, 79, 18)
    b.oval("#0D1431", 85, 79, 14)
    b.oval("#6DA7F3", 80, 75, 5)
    _round(b, "#252642", -81, 76, 120, 9, 5)
    for i in range(4):
        _round(b, "#ABB7DC", -315+15*i, 88-7*i, 10, 11+7*i, 4)
    _round(b, "#B1BADC", 235, 72, 63, 28, 8)
    _round(b, "#141D33", 238, 75, 57, 22, 5)
    _round(b, "#B1BADC", 242, 79, 41, 14, 3)
    _round(b, "#B1BADC", 300, 80, 6, 11, 3)
    for y in (240, 380):
        _round(b, INK, -463, y, 12, 99, 6)
        _round(b, "#9CACFC", -460, y+7, 6, 87, 3)
    _round(b, "#293A7D", 454, 339, 18, 183, 7)
    b.line("#C4CFEC", 4, 460, 356, (460, 499))
    b.line("#6979D6", 5, 460, 730, (460, 1487))
    b.line("#A7B6FC", 3, -451, 182, (-451, 699))
    b.line("#ABB7DF", 4, -450, 120, (-449, 58, -400, 27, -368, 18))
    _round(b, "#CDD5F3", -125, 1628, 250, 10, 5)


def _composer(b, p, y, height):
    press = _beat(p, .061, .061)
    _round(b, "#47567D", -397, y-height/2, 794, height, 54)
    _round(b, "#222B47", -393, y-height/2+4, 786, height-8, 50)
    key = b.at(339, y, scale=1-.12*press)
    key.oval("#4766E8" if p < .11 else "#404D70", 0, 0, 45)
    key.line(IVORY if p < .11 else "#8291B4", 8, 0, 22, (0, -20))
    key.line(IVORY if p < .11 else "#8291B4", 8, -20, -2, (0, -22), (20, -2))


def _tap(b, p, y):
    """The visible fingertip, arrow and release share one contact point."""
    press = _beat(p, .061, .061)
    approach = _ease(p, 0, .06)
    away = _ease(p, .07, .27)
    q = b.at(339+137*(1-approach)+177*away, y+70*(1-approach)+131*away+10*math.sin(9*p),
             -47+14*away, 1+.055*press)
    q.fill(_SHADE, -80, 65, (-118, -97, 77, -115, 102, 30), (209, 487),
           (481, 712, 421, 1467, 188, 1691), (-532, 1549), (-208, 685, -80, 259, -80, 65))
    q.fill(_SKIN, -72, 18, (-73, -83, 54, -98, 82, 16), (118, 170, 107, 475, 208, 542),
           (472, 739, 330, 1273, 167, 1668), (-499, 1541), (-111, 690, -65, 338, -72, 18))
    q.fill(_RIM, -72, 21, (-71, -42, -8, -104, 64, -16), (-38, -41, -66, 55, -39, 245))
    q.fill("#ED7866", -43, 135, (-61, -48, 66, -58, 59, 131), (52, 165, -35, 161, -43, 135))
    q.fill("#FBC5A7", -40, 120, (-48, -38, 59, -44, 54, 113), (45, 144, -23, 148, -40, 120))
    q.line(IVORY, 6, -18, 83, (-13, 31, 10, 23))
    q.line(_SHADE, 6, -43, 232, (1, 207, 83, 236))
    q.line(_SHADE, 4, -20, 246, (13, 235, 48, 248))


def _typing(b, p, y, due):
    u = _ease(p, due-.164, due-.112) * (1-_ease(p, due-.038, due))
    if u > .02:
        q = b.at(-288, y+26*(1-u), scale=u)
        _round(q, "#434F70", -80, -42, 160, 84, 42)
        for i in range(3):
            pulse = .5+.5*math.sin(61*p-i*1.5)
            q.oval(_tint((156, 166, 202), (251, 245, 224), pulse), -34+i*34, -12*pulse, 10)


class _Phone:
    def __init__(self, frame, p, params):
        self.f, self.p = frame, p
        w, h = frame.w, frame.h
        self.theme = frame.st.theme if frame.st.theme in _LIGHT else "cinema"
        self.reply = .315 if params.get("correction") else .415
        self.correct = .635
        hop = _beat(p, self.reply, .055)
        if params.get("correction"):
            hop += _beat(p, self.correct, .055)
        top = (.118-.065*_ease(w/h, 1, 1.46)-.038*_ease(h/w, 1, 1.5))*h
        x = w*.5-31 + 4*math.sin(p*7)-3*hop
        y = top+4*math.cos(p*6)+8*_beat(p, .06, .065)-4*hop
        self.b = _Brush(frame.d, x*frame.k, y*frame.k, frame.k, -3.3)
        large = 57 if max(len(params[k]) for k in ("question", "reply", "correction") if params.get(k)) <= 11 else 49
        self.messages = [_Message(self.b, params[name], i == 0, large)
                         for i, name in enumerate(("question", "reply", "correction")) if params.get(name)]
        gap = 21+21*_ease(h/w, 1., 1.6)
        occupied = sum(item.height for item in self.messages) + gap*(len(self.messages)-1)
        self.bottom = .732*h - top - 26
        start = 148 + (self.bottom-148-occupied)*.54
        self.positions = []
        for item in self.messages:
            self.positions.append(start+item.height*.5)
            start += item.height+gap

    def paint(self):
        f, b, p = self.f, self.b, self.p
        f.img.paste(_desk(f.img.size, self.theme))
        _grip(b, p)
        _hardware(b)
        # The draft and outgoing bubble are the same lettering. Move it
        # out of the field as the finger releases, without duplicating it.
        draft_height = self.messages[0].height + 6
        draft_y = self.bottom-draft_height*.5
        sent = _ease(p, .061, .162)
        field_y = draft_y+(self.bottom+83-draft_y)*sent
        _composer(b, p, field_y, draft_height+(108-draft_height)*sent)
        corrected = len(self.messages) == 3
        for i, (message, y) in enumerate(zip(self.messages, self.positions)):
            if i:
                at = self.reply if i == 1 else self.correct
                _typing(b, p, y, at)
                arrival = _ease(p, at, at+.073)
            else:
                y += (1-sent)*(draft_y-y)
                arrival = 1.
            dim = _ease(p, self.correct-.047, self.correct+.066) if corrected and i == 1 else 0.
            message.paint(f.img, b, y, arrival, dim, sent)
        _thumb(b, p)
        _tap(b, p, field_y)
        f.img.paste(ImageChops.add(f.img, _print_light(f.img.size, self.theme), offset=-128))
