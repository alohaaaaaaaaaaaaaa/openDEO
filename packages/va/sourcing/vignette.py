"""Wordless desk vignettes. A character acts on a prop and responds to it."""
from __future__ import annotations

import math
from functools import lru_cache

import numpy as np
from PIL import Image, ImageChops, ImageDraw

DOC = ("{prop:laptop|book|phone|notebook, reaction:focus|think|surprise|realize|relief, actor?:bob|crop}"
       "：无字插画小剧场，桌前的人操作电脑、翻书、看手机或写笔记，继而专注、思索、吃惊、恍然大悟或松一口气。"
       "bob 齐耳发（默认），crop 短发。同一角色保持一致。仅用于具象操作和情绪转折，不能充当真实人物、事件或软件演示。")
PROPS = ("laptop", "book", "phone", "notebook")
REACTIONS = ("focus", "think", "surprise", "realize", "relief")
ACTORS = ("bob", "crop")


def prepare(raw: dict) -> dict:
    prop, reaction, actor = raw.get("prop"), raw.get("reaction"), raw.get("actor", "bob")
    if prop not in PROPS or reaction not in REACTIONS or actor not in ACTORS:
        raise ValueError("vignette needs a supported prop, reaction and actor")
    return dict(prop=prop, reaction=reaction, actor=actor)


def draw(f, p, a):
    _draw_scene(f, p, **{key: a[key] for key in ("prop", "reaction", "actor")})


# All dimensions below are in drawing units, with the origin at the back
# edge of the desk. Local brushes pivot on the actor's and props' joints.
INK, HAIR, SHINE = "#191935", "#242144", "#42416C"
IVORY, BUTTER, VERMILION = "#FFF4D8", "#FFD456", "#F24E35"


def _ease(t, start, end):
    u = max(0., min(1., (t - start) / (end - start)))
    return u * u * (3 - 2 * u)


def _beat(t, peak, width):
    return _ease(width - abs(t - peak), 0., width)


# Cache the Bernstein weights, not the moving control points.
_CURVE = tuple(((1-t)**3, 3*t*(1-t)**2, 3*t*t*(1-t), t**3)
               for t in (i / 14 for i in range(1, 15)))


class _Brush:
    def __init__(self, d, x, y, scale=1, degrees=0):
        self.d, self.x, self.y, self.k, self.degrees = d, x, y, scale, degrees
        self.c = scale * math.cos(math.radians(degrees))
        self.s = scale * math.sin(math.radians(degrees))
        self.shear = 0.

    def xy(self, u, v):
        return self.x + self.c*u - (self.s-self.shear)*v, self.y + self.s*u + self.c*v

    def at(self, u, v, degrees=0, scale=1):
        return _Brush(self.d, *self.xy(u, v), self.k*scale, self.degrees+degrees)

    def path(self, u, v, parts):
        points = [self.xy(u, v)]
        for part in parts:
            if len(part) == 2:
                u, v = part
                points.append(self.xy(u, v))
                continue
            if len(part) == 4:
                a, b, x, y = part
                c, d = (x + 2*a)/3, (y + 2*b)/3
                a, b = (u + 2*a)/3, (v + 2*b)/3
            else:
                a, b, c, d, x, y = part
            points.extend(self.xy(u*i + a*j + c*k + x*l, v*i + b*j + d*k + y*l)
                          for i, j, k, l in _CURVE)
            u, v = x, y
        return points

    def fill(self, color, u, v, *parts):
        self.d.polygon(self.path(u, v, parts), fill=color)

    def line(self, color, width, u, v, *parts):
        self.d.line(self.path(u, v, parts), fill=color, width=max(1, round(width*self.k)), joint="curve")

    def oval(self, color, u, v, rx, ry=None):
        ry = rx if ry is None else ry
        if rx <= 0 or ry <= 0:
            return
        if self.shear or (self.degrees and rx != ry):
            a, b = .5523*rx, .5523*ry
            self.fill(color, u+rx, v, (u+rx, v+b, u+a, v+ry, u, v+ry),
                      (u-a, v+ry, u-rx, v+b, u-rx, v),
                      (u-rx, v-b, u-a, v-ry, u, v-ry),
                      (u+a, v-ry, u+rx, v-b, u+rx, v))
            return
        x, y = self.xy(u, v)
        w, h = rx*self.k, ry*self.k
        self.d.ellipse((x-w, y-h, x+w, y+h), fill=color)


def _spark(b, color, x, y, r):
    b.fill(color, x, y-r, (x+2, y-2, x+r*.72, y), (x+2, y+2, x, y+r),
           (x-2, y+2, x-r*.72, y), (x-2, y-2, x, y-r))


# Morning, dusk and daylight. The lightest area stays behind the silhouette.
_LIGHT = {
    # wall, shade, window, sun, hills, skyline, desk, reflection, shadow
    "paper": ("#F2CA92", "#D58C67", "#FFEAC0", "#FF7E43", "#F7AE72", "#CB735B",
              "#DA744C", "#F49D57", "#883947"),
    "studio": ("#3355C9", "#203793", "#94DAFF", "#FFFADE", "#608FF0", "#465FD2",
               "#203189", "#4765D5", "#141F62"),
    "cinema": ("#1B3D51", "#14293A", "#588599", "#FFE9AA", "#366077", "#214058",
               "#43334A", "#7F4C4A", "#292137"),
}


@lru_cache(maxsize=2)
def _room(size, theme):
    w, h = size
    wall, shade, sky, sun, ridge, city, *_ = _LIGHT[theme]
    canvas = Image.new("RGB", size, wall)
    # Tall frames look farther up through the skylight.
    b = _Brush(ImageDraw.Draw(canvas), w*.5, _horizon(w, h), min(w/860, h/1080))
    left, right = -w/(2*b.k), w/(2*b.k)
    top = -b.y/b.k
    x = max(left + 46, -658)
    r = min(right - 60, 502)
    b.fill(shade, left, -138, (right, -276), (right, 40), (left, 40))
    b.fill(shade, x-18, 0, (x-18, top+452), (x-18, top+28, (x+r)/2, top+28),
           (r+34, top+28, r+34, top+452), (r+34, 0))
    b.fill(sky, x, 0, (x, top+429), (x, top+41, (x+r)/2, top+41),
           (r, top+41, r, top+429), (r, 0))
    sx = -.51*abs(x)
    sy = min(-443, top + 312)
    b.oval(sun, sx, sy, 109)
    if theme == "cinema":
        b.oval(sky, sx+50, sy-33, 102)
        for i, (u, v) in enumerate(((x+125, top+315), (-120, sy-76), (71, top+185),
                                    (r-86, top+300), (sx+19, sy-189), (-53, -343))):
            _spark(b, IVORY, u, v, 7 + (i % 3)*4)
    else:
        for u, v, scale in ((x+24, sy+27, .76), (r-365, sy-67, .67), (-102, sy-146, .42)):
            c = b.at(u, v, scale=scale)
            c.fill(IVORY, 0, 0, (65, -14, 83, -10), (99, -39, 143, -32),
                   (170, -92, 236, -36), (264, -38, 286, -16), (374, -2), (54, 4))
    b.fill(ridge, x, -243, (x*.77, -391, x*.5, -328, -102, -287),
           (44, -236, 189, -456, r, -361), (r, 0), (x, 0))
    b.fill(city, x, -132, (r, -132), (r, 0), (x, 0))
    u = x
    for i in range(24):
        width = min((71, 42, 50, 31, 66, 33)[i % 6], r-u)
        if width < 2:
            break
        v = -(155 + i*71 % 126)
        b.fill(city, u, -128, (u, v), (u+width, v), (u+width, -128))
        if i%4 == 1:
            b.line(city, 3, u+width/2, v, (u+width/2, v-63))
            b.oval(sun, u+width/2, v-63, 3)
        for k in range(1, int(width//13)):
            for j in range(3):
                if (i*7 + k*3 + j*3) % 7 < 2:
                    b.line(sun if theme == "cinema" else sky, 5, u+13*k, v+13+15*j, (u+13*k, v+20+15*j))
        u += width
    # A broad sill, narrow muntins and raking shadows.
    for u in (x*.77, r*.77):
        b.line(wall, 16, u, top+91, (u, -74))
    b.line(shade, 30, x-51, -94, (r+52, -94))
    b.line(wall, 17, x-51, -108, (r+52, -108))
    return canvas


def _horizon(w, h):
    return .425*h + 252*min(w/860, h/1080)


def _foliage(b, theme, t):
    dark = "#173542" if theme != "paper" else "#165552"
    leaf = "#356363" if theme != "studio" else "#2FA4AF"
    shine = "#579578" if theme == "paper" else "#49A9A1"
    for i, (x, y, angle, size) in enumerate(((74, -75, -36, .8), (97, -195, -13, .77),
                                             (192, -120, -64, .91), (188, -296, 21, .73),
                                             (230, -183, 58, .83), (130, -277, -31, .84))):
        q = b.at(x, y, angle + 3*math.sin(t*6.4+i), size)
        b.line(leaf, 8, 143, -10, (x+26, y+134, x, y))
        q.fill(dark, 0, 26, (-47, -33, -87, -73, 0, -189), (84, -104, 58, -32, 0, 26))
        q.fill(leaf if i%2 else shine, 0, 26, (-47, -33, -87, -73, 0, -189), (-6, -80, 0, 26))
        q.line(shine, 3, -3, -18, (-4, -76, -2, -129))
        for j in range(3):
            q.line(leaf, 3, -2, -15-j*26, (28, -57-j*26))


class _Act:
    """Anticipation, decision, follow-through. Eyes lead the wrist and shoulders."""

    def __init__(self, p, prop, reaction, actor):
        self.p, self.prop, self.actor = p, prop, actor
        self.bob = actor == "bob"
        if self.bob:
            self.skin, self.rose, self.light = "#FFB384", "#E96853", "#FFE0A6"
            self.shirt, self.fold, self.rim = "#F44832", "#AF2C38", "#FF9D4E"
        else:
            self.skin, self.rose, self.light = "#D48358", "#9B4641", "#FFBD77"
            self.shirt, self.fold, self.rim = "#FFBE36", "#E07335", "#FFE798"
        self.start = _ease(p, 0, .31)
        windup = _beat(p, .33, .146)
        snap = _beat(p, .488, .119)
        self.surprise = float(reaction == "surprise") * (_ease(p, .36, .49) + .36*snap - .33*_ease(p, .58, .9))
        self.relief = float(reaction == "relief") * _ease(p, .36, .76)
        self.think = float(reaction == "think") * _ease(p, .3, .6)
        self.aha = float(reaction == "realize") * (_ease(p, .39, .60) + .22*_beat(p, .582, .099))
        self.focus = float(reaction == "focus") * _ease(p, .33, .76)
        self.blink = max(_beat(p, .19, .029), _beat(p, .83, .036), .98*self.relief)
        self.turn = self.aha + self.think + self.relief
        self.work = self.start - .7*self.turn - .76*self.surprise
        self.lean = self.work + .72*self.focus + .42*windup - .8*self.surprise
        self.x = 128 - 38*self.lean + 6*math.sin(p*10)
        self.y = (-425 + 19*self.lean - 12*self.aha - 5*self.relief
                  + 6*math.sin(p*10+1) - 6*_beat(p, .975, .1))
        self.tilt = -8 - 6*self.lean + 14*self.turn + 7*self.surprise + 2*math.sin(p*13)
        self.cx = 164 - 26*self.lean + 12*self.relief
        self.cy = -243 + 9*self.lean + 11*self.relief - 23*self.surprise - 8*self.aha + 4*math.sin(p*9)
        self.lag = 13*math.sin(19*p)*_beat(p, .57, .31)


def _hair_back(b, a):
    if a.bob:
        swing = a.lag + 4*math.sin(a.p*10)
        b.fill(INK, -82, 153, (-113, 166, -156, 161, -182, 130), (-136, 97, -175, 12, -170, -48),
               (-168, -148, -89, -194, -25, -177), (52, -213, 181, -165, 167, -7),
               (164, 51, 183+swing, 123, 208+swing, 133), (196+swing, 141, 176, 145),
               (188, 159, 204+swing, 166), (139, 193, 79, 179), (-82, 153))
        b.fill(SHINE, -172, 132, (-139, 88, -176, -29, -146, -76),
               (-150, 17, -116, 64, -172, 132))
        b.fill(HAIR, 116, -99, (188, -13, 125, 68, 195+swing, 160),
               (116, 168, 65, 110, 81, 5))
        b.line(SHINE, 4, 140, -32, (131, 96, 159, 122))
        b.line(INK, 5, 171, -18, (183, 95, 213+swing, 117))
    else:
        b.fill(INK, -130, -4, (-163, -68, -148, -114, -138, -133), (-62, -171, 126, -148),
               (190, -117, 146, 28, 99, 87), (70, 92), (-2, -62))


def _head(b, a):
    skin, red, light = a.skin, a.rose, a.light
    # Asymmetric three-quarter silhouette and a warm key light on the cheek.
    b.fill(skin, -117, -100, (-143, -38, -131, 49, -102, 114),
           (-94, 131, -73, 147, -50, 143),
           (8, 133, 68, 106, 80, 43), (128, -68), (11, -144))
    b.fill(light, -117, -99, (-143, -38, -131, 49, -102, 114),
           (-94, 131, -73, 147, -50, 143), (-122, 130, -117, 25, -117, -9), (-100, -76))
    b.fill(red, 71, 48, (69, 89, 25, 117, -16, 130), (11, 124, 51, 100, 52, 52))
    b.fill(red, -121, -85, (-79, -41, -18, -48, 4, -83), (51, -38, 55, 6),
           (84, 23), (77, -126))
    if a.bob:
        b.fill(INK, -146, -48, (-140, -153, -63, -196, 2, -156),
               (87, -181, 138, -109, 124, -14), (82, 0), (66, 39), (57, 5, 54, -19),
               (25, -46, 7, -72, 2, -107), (-15, -71, -52, -57, -81, -63),
               (-57, -69, -52, -89), (-88, -61, -125, -53, -157, -68))
        b.fill(HAIR, -151, -81, (-115, -139, -33, -167, -4, -154),
               (-38, -152, -42, -94, -151, -81))
        b.fill(SHINE, -141, -98, (-99, -159, -56, -167, -29, -161),
               (-53, -148, -66, -131), (-82, -136), (-123, -107), (-115, -123))
        b.fill(SHINE, 35, -161, (116, -153, 137, -74, 126, -58),
               (116, -85), (101, -82), (94, -108), (81, -111), (78, -125))
        b.line(INK, 5, 4, -126, (-32, -84, 11, -38, 45, -24))
        b.line(INK, 5, -164, -72, (-148, -193, -60, -201, -17, -169))
        b.line(IVORY, 8, 41, -96, (68, -119))
        b.line(BUTTER, 6, 51, -83, (79, -105))
    else:
        b.fill(INK, -133, -52, (-170, -46, -191, -89, -167, -126),
               (-215, -184, -104, -220, -72, -172),
               (-37, -219, 39, -218, 58, -166),
               (122, -194, 145, -115, 137, -98), (124, 4), (72, 39),
               (43, 20, 44, -65), (28, -82), (-24, -40, -41, -76), (-80, -32, -133, -52))
        b.fill(SHINE, -162, -123, (-179, -154, -117, -195, -85, -149),
               (-114, -157, -119, -133), (-142, -140))
        b.fill(SHINE, -71, -116, (-32, -219, 52, -184, 42, -151),
               (13, -173, -27, -142, -24, -132), (-43, -144))
        b.line(INK, 5, -114, -177, (-109, -217, -38, -184, -23, -114))
        b.line(SHINE, 4, 83, -112, (136, -127, 120, -49))
    b.oval(skin, 82, 27, 27, 32)
    b.fill(red, 72, 33, (74, 2, 102, 8, 99, 34), (94, 20, 86, 24), (94, 41, 77, 44))
    if a.bob:
        d = b.at(84, 52, -b.degrees + a.lag)
        d.oval(BUTTER, 0, 2, 8)
        d.line(BUTTER, 4, 0, 4, (0, 17))
        _spark(d, IVORY, 0, 28, 16)
    b.oval(red, 20, 48, 25, 13)
    b.oval(red, -112, 43, 10, 8)
    for x, y in ((-5, 44), (0, 52), (4, 42), (13, 50)):
        b.oval(INK, x, y, 1.45)
    nose = -78 + 4*a.turn
    b.fill(red, nose, 1, (nose-20, 35), (nose-4, 44), (nose+5, 34))
    b.line(INK, 3.8, nose, 6, (nose-20, 35), (nose-6, 42))
    _eyes(b, a)
    # Lips part on the inhale, then settle into a smile or a held vowel.
    smile = 1.3*a.aha + a.relief + .25*a.focus
    if a.surprise > .12:
        b.oval(INK, -58, 82, 5+9*a.surprise, 3+14*a.surprise)
        b.oval(red, -56, 86+6*a.surprise, 3+6*a.surprise, 3+2*a.surprise)
    else:
        b.fill(INK, -81, 79, (-61, 79 + 3*smile, -39, 75-11*smile+4*a.think),
               (-49, 86 + 19*smile, -69, 83 + 4*smile, -81, 79))
        if smile > .6:
            b.fill(IVORY, -74, 81, (-63, 83, -46, 79-9*smile), (-58, 90, -74, 81))
        b.line(INK, 4, -83, 79, (-62, 80 + 3*smile, -38, 75-11*smile+4*a.think))
    b.line(red, 4, -64, 98, (-55, 100, -49, 96))


def _eyes(b, a):
    scan = math.sin(14*a.p)
    gaze = min(1., a.think + a.aha)
    lift = 16*a.surprise + 13*a.aha + 7*a.relief
    for idx, (x, y, width) in enumerate(((-105, -4, 15), (-18, -3, 26))):
        h = (19 + 11*a.surprise + 3*a.aha - 4*a.focus - 4*a.think) * (1-a.blink)
        q = b.at(x+3*gaze, y)
        if h > 4:
            q.oval(IVORY, 0, 0, width, h)
            ix = -width*.31 + 2*scan + gaze*3
            iy = h*(.29 - .55*gaze)
            q.oval(INK, ix, iy, width*.45, h*.64)
            q.oval(IVORY, ix-1.4, iy-h*.32, min(h/5, 3.3))
        q.line(INK, 5, -width, 0, (-width*.92, -1.42*h-1, width*.55, -1.35*h-1, width, 0))
        if idx and a.bob:
            q.fill(INK, width-12, -h*.76, (width+1, -h*.21, width+10, -h*.73), (width, 1), (width-5, -3))
        z = -31-lift + (4-idx*13)*a.think
        q.fill(INK, -width+2, z, (-width*.56, z-14+idx*8*a.think, width*.66, z-13, width, z-2),
               (width-8, z-6, -width+2, z+6))


def _body(b, a):
    head = b.at(a.x, a.y, a.tilt, 1.05)
    _hair_back(head, a)
    q = b.at(a.cx, a.cy)
    s, f, r = a.shirt, a.fold, a.rim
    # Back sleeve leads toward the prop; the other elbow sits on the desk.
    ex, ey = _elbow(a)
    b.fill(f, a.cx-82, a.cy+11, (a.cx-167, a.cy+27, ex-77, ey-58, ex-48, ey+27),
           (ex+46, ey+27), (a.cx-23, a.cy+120), (a.cx+26, a.cy+69))
    b.line(r, 6, a.cx-119, a.cy+35, (a.cx-162, a.cy+52, ex-43, ey-33))
    q.fill(s, -166, 320, (-164, 155, -199, 59, -98, 18),
           (-65, 3), (49, -9), (184, 31, 176, 83), (194, 320))
    q.fill(f, 29, 263, (42, 163, 100, 79), (134, 46), (124, 265))
    q.fill(r, -173, 136, (-172, 72, -146, 31, -65, 6), (-57, 36), (-119, 37, -152, 77, -173, 136))
    q.fill(f, -90, 10, (-91, 42, -35, 83, -7, 87), (41, 64, 85, -1))
    q.fill(IVORY, -85, 13, (-27, 31), (78, 8), (-38, 112))
    # A continuous neck spans the independently timed head and torso.
    x, y = a.x - a.cx, a.y - a.cy
    q.fill(a.skin, x-16, y+102, (x+79, y+52), (61, 1),
           (51, 38, -20, 66, -51, 33), (-64, 8))
    q.fill(a.rose, x-16, y+102, (x+80, y+50), (x+79, y+116), (-63, 9))
    q.fill(r, -73, -16, (-46, 30), (-36, 59), (-98, 34), (-95, 0))
    q.fill(r, -33, 60, (22, 26, 58, -25), (90, 5), (67, 75))
    q.line(f, 4, -37, 57, (-46, 219))
    for v in (99, 164):
        q.oval(IVORY, -23, v, 5.4)
    _head(head, a)


def _sleeve(b, a, elbow, wrist, near):
    dx, dy = wrist[0]-elbow[0], wrist[1]-elbow[1]
    length = math.hypot(dx, dy)
    angle = math.degrees(math.atan2(-dy, -dx))
    s, f, r = a.shirt, a.fold, a.rim
    if near:
        q = b.at(*elbow, angle)
    else:
        q = b.at(*elbow, angle, .82)
        length /= .82
        s, r, f = f, s, "#8D2739" if a.bob else "#BA5139"
    q.fill(a.skin, -length-4, -23, (-32, -42), (-59, 42), (-length-4, 22))
    q.fill(a.rose, -length, 16, (-36, 23), (-40, 40), (-length, 23))
    c = -length*.70
    q.fill(s, c, -47, (c+36, -72, c+48, -48), (-24, -59, 0, -62),
           (82, -80, 88, 61, 0, 58), (c+39, 47), (c+28, 63, c, 46))
    q.fill(f, c, 20, (c+38, 44, -26, 25, 46, 40), (42, 55, 0, 58),
           (c+39, 47), (c+28, 63, c, 46))
    q.fill(r, c-4, -49, (c+24, -54), (c+6, 3, c+31, 52), (c+2, 55),
           (c-11, 15, c-4, -49))
    q.line(f, 4, c+37, -46, (c+20, -12, c+59, 33))
    q.line(f, 3, c+64, -46, (c+53, -26, c+64, -11))


def _hand(b, a, lift, tap):
    # The outer fingers close while the index extends. Finger joints stay
    # attached to the same palm on the way from the keys to the chin.
    s, red = a.skin, a.rose
    spread = min(1., a.surprise)
    typing = (1-lift) if a.prop == "laptop" else 0.
    tapping = (1-lift) if a.prop == "phone" else 0.
    point = min(1., a.think+a.aha)
    b.fill(s, -21, 9, (-23, -6, -42, -37, -30, -60), (28, -59),
           (39, -38, 19, -10, 19, 7))
    b.fill(red, -22, -7, (-39, -28, -38, -56, -29, -58), (-16, -17, -7, -2))
    for i in range(3, -1, -1):
        x = -24 + i*15
        curl = point * (i > 0)
        bend = 5*(1-lift) - typing*(12+7*tap*(i%2 == 0))
        tip = -95 + (6, -9, -4, 8)[i] - lift*13 - 14*point + 73*curl
        tip += 48*tapping*(i > 0)
        middle = -77 + 16*curl + 20*tapping*(i > 0)
        dx = (i-1.4)*17*spread + (13+8*math.sin(i*2+tap))*typing
        end = x+dx+bend
        joint = x + dx*.43 + typing*13
        b.line(red, 19, x, -49, (joint, middle), (end, tip))
        b.line(s, 16, x+1, -44, (joint+1, middle), (end+1, tip))
        b.oval(s, end+1, tip, 8)
        if i:
            b.line(red, 2, x-7, -53, (x-6, -40))
    thumb = 21*spread - 9*(1-lift)
    b.line(s, 19, 0, -15, (-23, -24), (-38-thumb, -54+19*spread))
    b.oval(s, -38-thumb, -54+19*spread, 9.5)
    b.line(red, 3, -31, -32, (-20, -37, -11, -33))


def _front_arm(b, a):
    p = a.p
    tap = math.sin(48*p)
    hit = min(1., a.surprise)
    up = min(1., a.aha)
    look = a.think
    rest = a.relief
    lift = min(1., hit + up + look + rest)
    # All trajectories begin at a point of contact with the object.
    px, py = _phone_center(a)
    x, y = {
        "laptop": (52+11*math.sin(27*p), 5+8*tap),
        "phone": (px+122+4*tap, py+54+tap*5),
        "book": (69-26*a.start, 5),
        "notebook": (57, 17),
    }[a.prop]
    x = (1-lift)*x + hit*313 + up*353 + look*(a.x+4) + rest*(a.cx+75)
    y = (1-lift)*y - hit*227 - up*248 + look*(a.y+245) + rest*(a.cy+89)
    angle = ((1-lift)*(-86 if a.prop != "phone" else -57)
             + hit*17 + up*4 - look*14 - rest*59)
    # The elbow rolls in from the side as the hand rises.
    ex = 305 - 19*a.lean - look*41 - rest*4 - 50*(1-lift)*(a.prop == "phone")
    ey = 4 - 25*lift
    sx, sy = a.cx+92, a.cy+15
    b.fill(a.shirt, sx-47, sy+48, (sx-22, sy-23, sx+78, sy+6, sx+80, sy+58),
           (ex+62, ey-92, ex+65, ey-5, ex+56, ey+20), (ex-61, ey+30),
           (sx-47, sy+91, sx-47, sy+48))
    b.fill(a.fold, sx-41, sy+34, (sx-66, sy+81, ex-89, ey-57, ex-54, ey+3),
           (ex-21, ey-17), (sx-28, sy+105, sx-41, sy+34))
    b.line(a.fold, 4, sx-27, sy+53, (sx-25, sy+73, sx+4, sy+114))
    b.line(a.rim, 4, sx+3, sy+18, (sx+44, sy+30, sx+54, sy+54))
    _sleeve(b, a, (ex, ey), (x, y), True)
    _hand(b.at(x, y, angle), a, lift, tap)


def _laptop(b, a):
    # Perspective: the rear hand lands behind the display, the front one
    # remains visible on the keys. The hinge settles under the first tap.
    b.fill(INK, -364, 47, (-59, 0), (69, 0), (86, 65), (74, 76), (-364, 76))
    b.fill("#9FB8F8", -356, 58, (-300, -5), (38, -5), (86, 57))
    b.fill(SHINE, -191, 50, (-144, 5), (34, 5), (66, 49))
    for i in range(4):
        b.line(HAIR, 6, -138, 9+i*10, (32+i*6, 9+i*10))
    b.line("#7797EF", 8, -174, 63, (81, 63))
    q = b.at(-95, 64, scale=.96)
    # Shear just the vertical axis so the panel sits flush on its hinge.
    q.shear = q.k*(.14+.046*a.start)
    q.fill(INK, -254, 15, (-274, -1), (-269, -247), (-268, -265, -249, -265),
           (15, -265), (34, -265, 34, -247), (28, 6))
    q.fill("#84A7FF", -255, 0, (-263, -249), (-264, -261, -249, -261),
           (14, -261), (30, -261, 30, -246), (24, 4))
    q.fill("#415DDF", -249, 0, (-257, -244), (-257, -256, -241, -256),
           (12, -256), (24, -256, 24, -242), (20, 0))
    q.fill("#3447BB", -249, -2, (-253, -117), (23, -206), (20, 0))
    # Enamel sun sticker with an offset paper edge.
    q.oval(IVORY, -199, -197, 32)
    q.oval(BUTTER, -199, -197, 28)
    q.fill(VERMILION, -226, -193, (-184, -193), (-172, -197), (-178, -164, -218, -157, -226, -193))
    q.line(IVORY, 3, -226, -189, (-173, -189))
    q.line(IVORY, 2, -221, -181, (-178, -181))


def _phone_center(a):
    dy = 31*a.surprise - 18*a.focus + 12*math.sin(a.p*8)
    return -182-41*a.surprise, -84-104*a.start + dy


def _elbow(a):
    if a.prop == "notebook":
        return -55, -145
    if a.prop == "book":
        return -63-59*_ease(a.p, .04, .465), -120
    return -112, -16


def _phone(b, a):
    x, y = _phone_center(a)
    _sleeve(b, a, _elbow(a), (x+25, y+28), False)
    q = b.at(x, y, -12 - 14*a.start - 8*a.surprise + 3*math.sin(a.p*11))
    q.oval(a.skin, 17, 6, 47, 47)
    # The operating finger touches the near edge of the screen, hidden
    # from this angle. Draw the phone back over it, then the gripping hand.
    _front_arm(b, a)
    q.fill(INK, -43, -108, (-44, -126, -29, -126), (41, -126), (51, -126, 51, -108),
           (51, 30), (51, 46, 39, 46), (-30, 46), (-44, 46, -44, 31))
    q.fill("#5777F5", -39, -108, (-39, -120, -26, -120), (29, -120), (41, -120, 41, -108),
           (41, 30), (41, 42, 30, 42), (-27, 42), (-39, 42, -39, 30))
    q.fill("#3C52C8", -39, -4, (41, -82), (41, 27), (41, 42, 27, 42), (-39, 36))
    for i in range(2):
        q.oval(INK, -21, -103 + 21*i, 10)
        q.oval("#78CDFA", -23, -105 + 21*i, 3)
    q.oval(IVORY, -1, -103, 5)
    for i in range(4):
        y = -32+i*18
        q.line(a.rose, 18, -46, y, (-17-i*4, y-5))
        q.line(a.skin, 16, -46, y-1, (-17-i*4, y-6))
        q.oval(a.skin, -17-i*4, y-6, 8)


def _book(b, a):
    b.fill(INK, -353, 66, (-308, -43), (62, -51), (104, 67), (-117, 96))
    b.fill(VERMILION, -352, 58, (-307, -48), (62, -58), (104, 60), (-117, 89))
    b.fill("#D19A71", -340, 21, (91, 25), (91, 56), (-117, 80), (-341, 55))
    b.line(IVORY, 2, -325, 39, (-117, 69), (73, 47))
    b.fill(BUTTER, -241, 47, (-236, 96), (-221, 81), (-203, 99), (-209, 50))
    b.fill(IVORY, -341, 22, (-299, -57), (-182, -78, -112, -48), (-114, 57), (-186, 18, -341, 22))
    b.fill("#FFFBEF", -114, 57, (-112, -48), (-44, -85, 66, -59), (92, 26), (-43, 17, -114, 57))
    b.line("#BC7559", 3, -114, 57, (-112, -48))
    for i in range(3):
        b.line("#CC8460", 3, -295, -32+i*13, (-209, -44+i*13, -148, -22+i*13))
        b.line("#CE926C", 3, -75, -30+i*13, (-18, -49+i*13, 41, -36+i*13))
    # The paper bends along the gutter; the tip lags the turning edge.
    progress = _ease(a.p, .04, .465)
    ang = math.pi*progress
    tip = 187*math.cos(ang)
    high = 156*math.sin(ang)
    curve = 32*math.sin(ang*2) + 39*math.sin(ang)
    # The far hand pinches the top corner and swings with the page.
    x, y = -114+tip*.92, -57-high
    _sleeve(b, a, _elbow(a), (x+12, y-34), False)
    b.oval(a.skin, x, y-9, 35, 35)
    if 0 < progress < 1:
        q = b.at(-114, 54)
        q.fill("#E6BF8F" if progress < .45 else IVORY, 0, 0, (2, -102),
               (tip*.5+curve, -168-high, tip*.92, -111-high),
               (tip+curve, -32-high), (tip*.6, -80-high, 0, 0))
        q.line("#FFFBEF", 5, 2, -102, (tip*.5+curve, -168-high, tip*.92, -111-high),
               (tip+curve, -32-high), (tip*.6, -80-high, 0, 0))
        for j in range(3):
            v = -72 + j*13
            q.line("#C3906F", 2, 12+tip*.12, v-high*.25,
                   (tip*.45+curve*.5, v-high-36, tip*.84+curve*.57, v-high-14))
    for i in range(3):
        b.oval(a.rose, x-16+i*16, y-1, 10, 22)
        b.oval(a.skin, x-16+i*16, y-4, 9, 22)


def _notebook(b, a):
    b.fill(INK, -314, 87, (-281, -41), (5, -46), (60, 64))
    b.fill("#3048AF", -314, 78, (-281, -49), (5, -54), (60, 55))
    b.fill(IVORY, -300, 70, (-278, -49), (0, -55), (42, 47))
    for i in range(14):
        b.line(HAIR, 6, -270+19*i, -56, (-272+19*i, -41))
    for i in range(4):
        b.line("#BCB9C3", 2, -264, -10+19*i, (-1, -24+19*i))
    # Parametric ink and pencil follow the exact same moving tip.
    def tip(t):
        loop = math.sin(t*71)
        return -252 + 208*t + 4*loop, -6 - 11*t + (6 + 4*math.sin(13*t))*math.sin(t*42 + .8*loop)

    length = min(1., _ease(a.p, 0, .42) * .74 + .26*a.focus)
    samples = [tip(i/160) for i in range(int(160*length)+1)]
    b.line(HAIR, 3, *samples[0], *samples[1:], tip(length))
    x, y = tip(length)
    _sleeve(b, a, _elbow(a), (x-21, y-70), False)
    hand = b.at(x, y)
    hand.oval(a.skin, -12, -55, 36, 32)
    hand.fill(a.skin, -52, -55, (-28, -92, 12, -80), (44, -51), (54, -33, 22, -26),
              (-9, -18), (-42, -28))
    pencil = hand.at(0, 0, -24+4*math.sin(49*a.p))
    pencil.line(INK, 15, 0, -150, (0, -14))
    pencil.line(BUTTER, 10, -1, -140, (-1, -15))
    pencil.fill("#EFB581", -7, -17, (7, -17), (0, 0))
    pencil.line(INK, 4, 0, -6, (0, 0))
    for i in range(3):
        hand.line(a.rose, 17, -21+i*7, -55+i*14, (17+i*5, -70+i*15))
        hand.line(a.skin, 15, -21+i*7, -57+i*14, (17+i*5, -72+i*15))
    hand.fill(a.rose, -39, -61, (-11, -73, 2, -49, -21, -38), (-46, -41))
    hand.fill(a.skin, -44, -63, (-23, -79, -3, -58, -16, -47), (-42, -40), (-49, -46))
    hand.line(a.light, 4, -28, -62, (-17, -62, -19, -55))


def _mug(b, p, color):
    b.oval(INK, -62, -47, 41, 44)
    b.oval(color, -66, -48, 38, 41)
    b.oval(INK, -61, -48, 26, 29)
    b.fill(color, -63, -110, (63, -110), (60, -18), (59, 16, -56, 17, -59, -17))
    b.fill("#D78244", -63, -110, (-26, -100), (-24, 2), (-62, 4, -59, -33))
    b.oval(IVORY, 0, -110, 63, 16)
    b.oval(INK, 0, -108, 55, 11)
    b.line(IVORY, 6, 47, -89, (46, -47))
    for i in range(2):
        q = b.at(-8+24*i, -126-9*math.sin(8*p+i), scale=1-.31*i)
        drift = 19*math.sin(12*p+3*i)
        q.fill(IVORY, 0, 0, (-31, -31, 25+drift, -45, drift-12, -90),
               (36+drift, -50, -16, -25, 0, 0))


def _desk(b, a, theme):
    desk, light, shadow = _LIGHT[theme][-3:]
    b.fill(desk, -3200, 0, (3200, 0), (3200, 2000), (-3200, 2000))
    b.fill(light, -605, 0, (256, 0), (1497, 2000), (327, 2000))
    b.fill(desk, -411, 0, (-364, 0), (612, 2000), (503, 2000))
    b.line(shadow, 4, -3200, 173, (3200, 173))
    b.fill(shadow, -3200, 204, (3200, 204), (3200, 2000), (-3200, 2000))
    b.fill(desk, -3200, 204, (3200, 204), (3200, 220), (-3200, 220))
    b.oval(shadow, 156, 44, 281, 31)
    if a.prop != "phone":
        b.oval(shadow, -98, 66, 285, 31)
    else:
        b.oval(shadow, -116, 18, 137, 21)
    b.oval(shadow, -505, 34, 108, 19)
    _mug(b.at(-555, 31), a.p, BUTTER)
    # Resting pencil, in the near plane.
    pen = b.at(340, 122, -6)
    pen.line(shadow, 21, -8, 10, (198, 10))
    pen.line(INK, 21, 0, 0, (196, 0))
    pen.line(BUTTER, 13, 0, -3, (191, -3))
    pen.line(VERMILION, 21, 187, 0, (211, 0))
    pen.fill(IVORY, 0, -10, (0, 10), (-37, 3))
    pen.line(INK, 5, -39, 3, (-25, 2))


@lru_cache(maxsize=1)
def _print_light(size, theme):
    """Subtractive print grain and a key light. Locked across frames to avoid shimmer."""
    w, h = size
    y, x = np.ogrid[-1:1:168j, -1:1:168j]
    light = np.exp(-3*(x+.33)**2 - 4*(y+.35)**2)
    shade = .48*(x**2 + y**2) + .4*np.maximum(0, y)
    warm = (26, 18, 4) if theme == "paper" else (22, 18, 15)
    plate = np.stack([128 + key*light - shadow*shade for key, shadow in
                      zip(warm, (22, 18, 11))], axis=-1)
    light_map = Image.fromarray(plate.astype(np.uint8)).resize(size)
    rng = np.random.default_rng(41)
    noise = rng.normal(128, 8, (408, 408)).astype(np.uint8)
    grain = Image.fromarray(noise).resize((512, 512))
    field = Image.new("L", size)
    for v in range(0, h, grain.height):
        for u in range(0, w, grain.width):
            field.paste(grain, (u, v))
    return ImageChops.add(light_map, field.convert("RGB"), offset=-128)


def _draw_scene(f, p, prop, reaction, actor):
    w, h = f.img.size
    theme = f.st.theme if f.st.theme in _LIGHT else "cinema"
    a = _Act(p, prop, reaction, actor)
    room = _room((w, h), theme)
    scale = min(w/860, h/1080)
    x, y = w*.5 - 12*scale*p, _horizon(w, h)
    # In a wide frame the pencil would be very small. Begin at the paper
    # and follow the stroke out to the actor, before the main reaction.
    if prop == "notebook" and w > h and p < .45:
        amount = (1 - _ease(p, .1, .45)) * _ease(w/h, 1, 1.45)
        zoom = 3.1 ** amount
        offset = (zoom - 1) / 2.1
        u = (w-w/zoom)*.5 - 135*scale*offset
        v = (h-h/zoom)*.5 + (y-h*.5)*offset
        room = room.resize((w, h), Image.Resampling.BILINEAR, box=(u, v, u+w/zoom, v+h/zoom))
        x, y, scale = (x-u)*zoom, (y-v)*zoom, scale*zoom
    f.img.paste(room)
    b = _Brush(f.d, x, y, scale*(1 + .045*_ease(p, .03, .96)))
    _foliage(b.at(484, 66, -5, 1.15), theme, p)
    _body(b, a)
    _desk(b, a, theme)
    {"laptop": _laptop, "notebook": _notebook, "book": _book, "phone": _phone}[prop](b, a)
    if prop != "phone":
        _front_arm(b, a)
    if a.aha or a.surprise:
        q = b.at(a.x-204, a.y-96, -20)
        if a.aha:
            _spark(q, BUTTER, -27, -6, 43*_beat(p, .615, .248))
            _spark(q, IVORY, -73, -56, 25*_beat(p, .701, .207))
        else:
            for i in range(3):
                ray = q.at(17, 9, -21+i*25)
                radius = 54*_beat(p, .465+i*.022, .124)
                if radius > 1:
                    ray.fill(BUTTER, 0, 0, (-radius, -8), (-radius, 9))
    f.img.paste(ImageChops.add(f.img, _print_light((w, h), theme), offset=-128))
