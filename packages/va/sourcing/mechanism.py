"""A miniature working model for decisions, transfers and feedback.

One payload moves through a shared physical space. The director selects a
causal action and optional short labels, never drawing code or file paths.
"""

from __future__ import annotations

import math
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from va.sourcing.typography import _display_font

DOC = (
    "{object:letter|plane|parcel|coin|signal, action:stop|release|scan|divert|return|relay, subject?, result?, steps?}"
    "：立体机械示意。镜头跟着信封、纸飞机、包裹、硬币或信号球，分别可演出闸前刹停、开闸通过、"
    "扫描检查、岔路分流、折返回去、依次经过多个发光模块。仅 relay 必填 steps（2–5个短词）；"
    "subject 和 result 是动作前后的短标签，每项至多14字，可省。自带示意标注。只讲传递或判断，不能代替实拍或真实界面。"
)
OBJECTS = ("letter", "plane", "parcel", "coin", "signal")
# Synchronise short foley to the action, independent of shot length.
CONTACT = {"stop": 0.53, "release": 0.38, "scan": 0.5, "divert": 0.48, "return": 0.47, "relay": 0.16}


def prepare(raw: dict) -> dict:
    obj, action = raw.get("object"), raw.get("action")
    if obj not in OBJECTS or not isinstance(action, str) or action not in CONTACT:
        raise ValueError("mechanism needs an object and a supported action")

    def label(value):
        if not isinstance(value, str) or len(value.strip()) > 14:
            raise ValueError("mechanism labels must be strings of at most 14 characters")
        return " ".join(value.split())

    steps = raw.get("steps", [])
    if (
        not isinstance(steps, list)
        or (action == "relay" and not 2 <= len(steps) <= 5)
        or (action != "relay" and steps)
    ):
        raise ValueError("only relay takes steps and it needs 2–5")
    steps = [label(s) for s in steps]
    if not all(steps):
        raise ValueError("relay needs non-empty steps")
    return dict(
        object=obj,
        action=action,
        steps=steps,
        subject=label(raw.get("subject", "")),
        result=label(raw.get("result", "")),
    )


def draw(f, p, a):
    _Model(f, p, a).paint()


def _t(p, start, end):
    return min(1.0, max(0.0, (p - start) / (end - start)))


def _smooth(p, start=0.0, end=1.0):
    q = _t(p, start, end)
    return q * q * (3 - 2 * q)


def _mix(a, b, w):
    return tuple(round(x * (1 - w) + y * w) for x, y in zip(a, b))


# Frosted enamel, warm uncoated paper, and a dark stage. All geometry uses
# the same world units. The camera turns around the action, not the labels.
_PALETTE = {
    # light, shadow, conveyor, edge, ink, payload, live
    "studio": (
        (251, 253, 255),
        (157, 188, 231),
        (221, 234, 249),
        (97, 126, 179),
        (19, 37, 82),
        (38, 91, 242),
        (15, 195, 164),
    ),
    "paper": (
        (255, 249, 225),
        (231, 194, 140),
        (253, 240, 204),
        (171, 119, 75),
        (61, 42, 50),
        (23, 122, 116),
        (255, 152, 32),
    ),
    "cinema": (
        (52, 76, 101),
        (8, 14, 29),
        (66, 86, 113),
        (28, 40, 63),
        (248, 240, 220),
        (247, 163, 43),
        (106, 248, 209),
    ),
}
_WHITE, _RED, _DARK = (255, 254, 245), (241, 67, 56), (14, 27, 55)


@lru_cache(maxsize=3)
def _table(width, height, theme):
    light, shadow = _PALETTE[theme][:2]
    y, x = np.ogrid[:1:480j, :1:480j]
    fall = np.exp(-2.4 * (x - 0.32) ** 2 - 3.8 * (y - 0.34) ** 2)
    # Diffuse light coming through a high window.
    for pos in (0.76, 1.04):
        fall *= 1 - 0.12 * np.exp(-(((x + 0.64 * y - pos) / 0.064) ** 2))
    mask = Image.fromarray((fall * 255).astype("uint8")).resize((width, height))
    return Image.composite(Image.new("RGB", mask.size, light), Image.new("RGB", mask.size, shadow), mask)


def _bend(x, action, lane=1):
    if action == "divert":
        return lane * 190 * _smooth(x, -220, 380)
    return 0.0


def _route(action, p, count):
    """Return payload position, yaw and the location of the camera's focus."""
    q = _smooth(p)
    if action == "stop":
        impact = CONTACT[action]
        # Brake at the stop line, then settle back a few millimetres.
        x = -680 + 531 * (1 - (1 - _t(p, 0, impact)) ** 1.35)
        t = max(0.0, p - impact)
        x -= 26 * (1 - math.cos(36 * t) * math.exp(-12 * t))
    elif action == "release":
        x = -245 + 80 * _smooth(p, 0, 0.25) + 780 * _smooth(p, 0.38, 1.0)
    elif action == "return":
        t = _smooth(p, 0.25, 0.7) * math.pi
        x = 230 * math.sin(t) - 465 * (1 - _smooth(p, -0.09, 0.31) + _smooth(p, 0.65, 1.12))
        return x, -230 * math.cos(t), t
    elif action == "relay":
        x = (p - 0.5) * 490 * (count - 1) / 0.68
    elif action == "scan":
        x = 600 * (0.56 * q + 0.44 * p - 0.5)
    else:
        x = 1080 * (0.72 * q + 0.28 * p - 0.5)
    return x, _bend(x, action), math.atan2(_bend(x + 1, action) - _bend(x - 1, action), 2.0)


@lru_cache(maxsize=12)
def _ball(color):
    y, x = np.ogrid[-1:1:512j, -1:1:512j]
    r2 = x * x + y * y
    z = np.sqrt(np.maximum(0.0, 1 - r2))
    light = np.clip(0.5 + 0.42 * z - 0.26 * x - 0.54 * y, 0.18, 1.2)
    gloss = 0.78 * np.exp(-((x + 0.33) ** 2 / 0.06 + (y + 0.55) ** 2 / 0.023)) + 0.55 * (1 - z) ** 3
    rgb = np.clip(light[:, :, None] * color + gloss[:, :, None] * 240, 0, 255).astype("uint8")
    return Image.fromarray(np.dstack((rgb, (r2 <= 1) * np.uint8(255))))


class _Model:
    def __init__(self, frame, p, data):
        self.f, self.p, self.a = frame, p, data
        self.action = a = data["action"]
        self.obj = data["object"]
        self.w, self.h = frame.img.size
        self.d = frame.d
        self.light, self.shade, self.deck, self.edge, self.ink, self.blue, self.live = _PALETTE[
            frame.st.theme
        ]
        self.x, self.y, self.yaw = _route(a, p, len(data["steps"]))
        # Switch from a low tracking shot to a high view when seeing both
        # paths is essential. The focus follows the load through each cut.
        angle = {
            "release": 0.69 - 0.44 * p,
            "scan": 0.58 - 0.32 * p,
            "stop": 0.28 + 0.53 * _smooth(p),
            "divert": 0.32 - 0.57 * p,
            "relay": 0.35 + 0.15 * math.sin(math.pi * p),
            "return": 0.33 - 0.63 * p,
        }[a]
        altitude = {"scan": 0.87, "return": 1.21, "divert": 1.06, "relay": 0.55}.get(a, 0.57)
        altitude += 0.10 * math.sin(math.pi * p)
        self.angle = angle
        self.ca, self.sa = math.cos(angle), math.sin(angle)
        self.cv, self.sv = math.cos(altitude), math.sin(altitude)
        self.tx = self.x
        self.ty = self.y
        zoom = {"scan": 1.12, "divert": 0.80, "return": 0.76, "relay": 0.95}.get(a, 1.0)
        if a in ("stop", "release"):
            self.tx += (114 if a == "stop" else 60) * (1 - _smooth(self.x, 0, 420))
        elif a == "return":
            self.tx *= 0.65
            self.ty *= 0.45
        elif a == "divert":
            self.ty *= 0.70
        self.scale = min(self.w / 728, self.h / 1100) * zoom * (1 + 0.12 * _smooth(p))
        self.cy = self.h * (0.49 if self.h > 1.25 * self.w else 0.535)
        self.bg = _table(self.w, self.h, frame.st.theme)

    def at(self, x, y, z=0):
        x, y = x - self.tx, y - self.ty
        u, depth = self.ca * x + self.sa * y, -self.sa * x + self.ca * y
        persp = self.scale * 2700 / max(900, 2700 - depth * self.cv - z * self.sv)
        return (round(0.5 * self.w + u * persp), round(self.cy + (depth * self.sv - z * self.cv) * persp))

    def poly(self, pts, color, rim=None, width=1.6):
        path = [self.at(*v) for v in pts]
        self.d.polygon(path, fill=color)
        if rim:
            self.d.line(path + [path[0]], fill=rim, width=max(1, round(width * self.scale)), joint="curve")

    def line(self, pts, color, width):
        self.d.line(
            [self.at(*v) for v in pts], fill=color, width=max(1, round(width * self.scale)), joint="curve"
        )

    def shadow(self, pts, softness, strength):
        # Draw blurred penumbrae at 1/6 resolution, then upsample just the
        # occupied region. Foreground parts occlude this plane afterwards.
        mask = Image.new("L", (self.w // 6 + 1, self.h // 6 + 1))
        ImageDraw.Draw(mask).polygon(
            [(u // 6, v // 6) for u, v in (self.at(*pt) for pt in pts)], fill=strength
        )
        mask = mask.filter(ImageFilter.GaussianBlur(max(0.4, softness * self.scale / 6)))
        if box := mask.getbbox():
            l, t, r, b = (v * 6 for v in box)
            self.f.img.paste(_DARK, (l, t, r, b), mask.crop(box).resize((r - l, b - t)))

    def block(self, x, y, z, dx, dy, dz, color):
        a, b, c, d = x - dx / 2, x + dx / 2, y - dy / 2, y + dy / 2
        top = [(a, c, z + dz), (b, c, z + dz), (b, d, z + dz), (a, d, z + dz)]
        bottom = [(i, j, z) for i, j, _ in top]
        for i, factor in ((2, 0.29), (3 if self.sa >= 0 else 1, 0.13)):
            j = (i + 1) % 4
            self.poly([top[i], top[j], bottom[j], bottom[i]], _mix(color, _DARK, factor))
        self.poly(top, color, _mix(color, _WHITE, 0.38), 1.6)

    def band(self, route, width, z, color, offset=0):
        sides = [
            [(x - math.sin(t) * side, y + math.cos(t) * side, z) for x, y, t in route]
            for side in (offset - width / 2, offset + width / 2)
        ]
        self.poly(sides[0] + sides[1][::-1], color)

    def road(self):
        a = self.action
        if a == "return":
            paths = [
                [(-1700, -230, 0)]
                + [(230 * math.sin(t), -230 * math.cos(t), t) for t in (math.pi * i / 48 for i in range(49))]
                + [(-1700, 230, math.pi)]
            ]
        elif a == "divert":
            paths = [
                [
                    (x, _bend(x, a, lane), math.atan2(_bend(x + 1, a, lane) - _bend(x - 1, a, lane), 2.0))
                    for x in [-1900, *range(-220, 401, 15), 1900]
                ]
                for lane in (-1, 1)
            ]
        else:
            paths = [[(-2400, 0, 0), (2400, 0, 0)]]
        for path in paths:
            shadow = [
                (x + 38 - math.sin(t) * s, y + 48 + math.cos(t) * s, -44)
                for s, order in ((-150, path), (150, path[::-1]))
                for x, y, t in order
            ]
            self.shadow(shadow, 35, 95)
        for z, width, c in [
            (-48, 331, self.edge),
            (-30, 332, _mix(self.edge, self.deck, 0.4)),
            (-9, 332, self.edge),
            (0, 332, self.light),
            (1, 302, self.edge),
            (2, 292, self.deck),
        ]:
            for path in paths:
                self.band(path, width, z, c)
        for k, path in enumerate(paths):
            if a != "divert" or k:
                self.band(path, 7, 3, _mix(self.edge, self.blue, 0.46))
            for side in (-1, 1):
                visible = path
                if a == "divert" and side == (1 if k == 0 else -1):
                    visible = [pt for pt in path if pt[0] >= 275]
                self.band(visible, 5, 4, _mix(self.deck, self.edge, 0.48), 135 * side)
        # A calibrated bevel makes the motion legible even as the camera
        # tracks with the object. Keep the inactive lane unlit.
        for x in range(-1800, 1801, 45):
            if abs(x - self.tx) > 1220 or a == "return" and x >= 0 or a == "divert" and -250 < x < 430:
                continue
            for y in [-230, 230] if a == "return" else [-190, 190] if a == "divert" and x > 0 else [0]:
                for side in (-1, 1):
                    self.line(
                        [(x, y + 113 * side, 4), (x, y + (94 if x % 180 == 0 else 105) * side, 4)],
                        _mix(self.deck, self.edge, 0.75),
                        3,
                    )
        if a in ("return", "divert"):
            for x, y, sgn in (
                [(54, 216, -1), (-280, 230, -1)] if a == "return" else [(396, 190, 1), (500, 190, 1)]
            ):
                self.line([(x - sgn * 35, y - 38, 5), (x, y, 5), (x - sgn * 35, y + 38, 5)], self.blue, 14)

    def gate(self):
        opening = _smooth(self.p, 0.21, CONTACT["release"]) if self.action == "release" else 0.0
        light = self.live if opening > 0.84 else _RED
        for side in (-1, 1):
            y = side * 186
            self.shadow([(-26, y - 48, 4), (45, y - 48, 4), (89, y + 83, 4), (-8, y + 85, 4)], 14, 120)
            self.block(0, y, 0, 84, 84, 253, self.edge)
            self.block(0, y, 253, 84, 84, 12, self.deck)
            self.block(0, y, 265, 59, 56, 9, light)
            self.block(0, y, 274, 46, 46, 4, _mix(light, _WHITE, 0.53))
        # The shutter retracts below the surface before the payload moves.
        z = 218 * (1 - opening)
        if z > 3:
            self.block(0, 0, 4, 29, 290, z, _RED)
            self.line([(-16, -144, z - 2), (-16, 144, z - 2)], (255, 149, 90), 6)
            for i in range(-113, 120, 46):
                self.line([(-16, i, z * 0.08), (-16, i + 12, z * 0.14)], (255, 178, 98), 10)
            if z > 84:
                self.line([(-16, -64, z * 0.57), (-16, 64, z * 0.57)], _WHITE, 24)
        else:
            self.block(0, 0, 4, 34, 287, 3, self.live)

    def station(self, x, front):
        scan = self.action == "scan"
        active = self.x >= x if not scan else abs(self.x - x) < 130
        k = _smooth(self.x - x, -95, 0)
        color = self.live if active else self.edge
        if not front:
            self.band([(x - 72, 0, 0), (x + 72, 0, 0)], 269, 5, _mix(self.deck, color, 0.46))
            for s in (-1, 1):
                self.line([(x + 70 * s, -135, 6), (x + 70 * s, 135, 6)], color, 6)
        if abs(x - self.tx) > 1600:
            return
        y = 178 if front else -178
        top = 256 if scan else 108 + 34 * k
        self.block(x, y, 0, 116, 58, 31, self.edge)
        self.block(x, y, 31, 90, 52, top - 31, self.light)
        self.block(x, y, top - 17, 93, 53, 16, color)
        self.block(x, y, top, 86, 50, 8, self.deck)
        self.block(x, y, top + 8, 48, 24, 6, color)
        if front and scan:
            self.block(x, 0, top + 14, 75, 405, 29, self.edge)
            self.block(x, 0, top + 43, 78, 411, 7, self.light)
            self.line([(x - 39, -182, top + 24), (x - 39, 182, top + 24)], color, 8)
            if active:
                mask = Image.new("L", self.f.img.size)
                ImageDraw.Draw(mask).polygon(
                    [self.at(x, y, z) for y, z in [(-141, 5), (141, 5), (141, top), (-141, top)]], fill=70
                )
                self.f.img.paste(self.live, (0, 0, self.w, self.h), mask)
                self.line([(x, -141, top), (x, 141, top)], _WHITE, 7)
                self.line([(x, -141, 7), (x, 141, 7)], self.live, 8)

    def load(self):
        x, y, t = self.x, self.y, self.yaw
        co, si = math.cos(t), math.sin(t)
        blue = self.blue

        def pt(u, v, z):
            return x + co * u - si * v, y + si * u + co * v, z

        def poly(pts, color, rim=None):
            self.poly([pt(*v) for v in pts], color, rim)

        def line(pts, color, width):
            self.line([pt(*v) for v in pts], color, width)

        def disc(cx, cy, z, r, color):
            poly(
                [
                    (cx + r * math.cos(j * math.pi / 32), cy + r * math.sin(j * math.pi / 32), z)
                    for j in range(64)
                ],
                color,
            )

        if self.obj == "signal":
            self.shadow(
                [(x + 24 + 115 * math.cos(i * 0.1), y + 33 + 94 * math.sin(i * 0.1), 6) for i in range(63)],
                19,
                158,
            )
            cx, cy = self.at(x, y, 111)
            r = round(105 * self.scale)
            ball = _ball(blue).resize((2 * r, 2 * r), Image.BILINEAR)
            self.f.img.paste(ball, (cx - r, cy - r), ball)
            return
        outline = [(-107, -90), (105, -90), (105, 90), (-107, 90)]
        if self.obj == "plane":
            outline = [(-133, -115), (125, 0), (-133, 115), (-95, 0)]
        elif self.obj == "coin":
            outline = [(102 * math.cos(i * 0.1), 102 * math.sin(i * 0.1)) for i in range(63)]
        airborne = self.obj in ("letter", "plane")
        height = 62 + 14 * math.sin(math.tau * self.p) if airborne else 10
        self.shadow([pt(u + 19, v + 29, 6) for u, v in outline], 22 if airborne else 11, 156)
        if self.obj == "plane":
            tip = (125, 0, height + 24)
            bent = 21 * math.sin(self.p * math.pi * 3)
            for side in (-1, 1):
                wing = (-133, 115 * side, height + 33 + side * bent)
                joint = (-74, 17 * side, height + 15)
                poly(
                    [tip, wing, joint], blue if side > 0 else _mix(blue, _WHITE, 0.3), _mix(blue, _WHITE, 0.5)
                )
                poly([tip, joint, (-100, 0, height - 37)], _mix(blue, _DARK, 0.35))
                line(
                    [
                        (-107, side * 88, height + 31 + side * bent * 0.82),
                        (-71, side * 75, height + 30 + side * bent * 0.7),
                    ],
                    _WHITE,
                    5,
                )
        elif self.obj == "letter":
            # Tilt the envelope towards the viewer. The lip and folded
            # triangles cast separate edges as the camera swings around it.
            angle = 0.43 + 0.10 * math.sin(self.p * math.pi * 2)

            def sheet(u, v, d=0):
                return (u, v * math.cos(angle), height - v * math.sin(angle) + d)

            corners = [sheet(i, j) for i, j in [(-124, -88), (124, -88), (124, 88), (-124, 88)]]
            a, b, c, d = corners
            poly([(u, v, z - 7) for u, v, z in corners], _mix(blue, _DARK, 0.44))
            poly(corners, blue)
            poly([a, sheet(0, 15), d], _mix(blue, _DARK, 0.20))
            poly([b, sheet(0, 15), c], _mix(blue, _DARK, 0.13))
            poly([d, sheet(0, -4), c], _mix(blue, _WHITE, 0.14))
            poly([a, sheet(0, 40), b], _mix(blue, _DARK, 0.46))
            poly([a, sheet(0, 29), b], _mix(blue, _WHITE, 0.3), _mix(blue, _WHITE, 0.62))
            disc(0, 7, height + 6, 16, (255, 195, 60))
        elif self.obj == "coin":
            gold = (247, 174, 43)
            for i in range(8):
                disc(0, 0, 10 + i * 4, 105, _mix((166, 75, 12), gold, i / 8))
            disc(0, 0, 42, 104, (255, 225, 125))
            disc(0, 0, 43, 92, (205, 114, 24))
            disc(0, 0, 44, 84, gold)
            poly(
                [
                    (
                        (52 if j % 2 == 0 else 24) * math.sin(j * math.pi / 5),
                        -(52 if j % 2 == 0 else 24) * math.cos(j * math.pi / 5),
                        46,
                    )
                    for j in range(10)
                ],
                _WHITE,
            )
        else:
            tan = (222, 154, 80)
            top = [(u, v, 167) for u, v in outline]
            faces = []
            for i, (u, v) in enumerate(outline):
                j = (i + 1) % 4
                a, b = outline[j]
                if (u + a) * math.sin(t - self.angle) + (v + b) * math.cos(t - self.angle) > 0:
                    faces.append((u, v, a, b, i, j))
            for u, v, a, b, i, j in faces:
                poly([(u, v, 9), (a, b, 9), top[j], top[i]], _mix(tan, _DARK, 0.19 if i % 2 else 0.05))
                if i % 2:
                    poly([(u, -19, 166), (u, 19, 166), (u, 19, 96), (u, -19, 96)], _mix(blue, _DARK, 0.15))
                else:
                    poly([(i0, v, z) for i0, z in [(-84, 63), (-20, 63), (-20, 108), (-84, 108)]], _WHITE)
                    for i0 in range(-76, -26, 7):
                        line([(i0, v, 74), (i0, v, 97)], _DARK, 2 + i0 % 4)
            poly(top, (252, 201, 137), _mix(tan, _WHITE, 0.44))
            line([(-107, 0, 168), (105, 0, 168)], blue, 30)
            line([(-107, 0, 169), (105, 0, 169)], _mix(blue, _WHITE, 0.32), 3)

    def caption(self):
        from va.sourcing.motion import _fit_text

        p, data = self.p, self.a
        scale = min(self.w, self.h) / 1080
        self.d.text(
            (0.055 * self.w, 0.07 * self.h),
            "示意",
            fill=self.ink,
            anchor="lm",
            font=_display_font("studio", False, round(30 * scale)),
        )
        label, phase = data["subject"], 0.0
        if data["steps"] and p >= 0.13:
            index = min(len(data["steps"]) - 1, int((p - 0.13) / 0.68 * (len(data["steps"]) - 1)))
            label = data["steps"][index]
            phase = 0.13 + index * 0.68 / (len(data["steps"]) - 1)
        reveal = 0.88 if data["steps"] else max(0.55, CONTACT[self.action] + 0.065)
        if p >= reveal and data["result"]:
            label, phase = data["result"], reveal
        if not label:
            return
        # One caption at a time. Keep the lower quarter for the speech track.
        lines, size = _fit_text(label, round(0.8 * self.w), round(64 * scale), 1, None, "studio")
        yy = (0.132 if self.h > 1.25 * self.w else 0.108) * self.h + 12 * scale * (
            1 - _smooth(p, phase, phase + 0.07)
        )
        font = _display_font("studio", label.isascii(), size)
        cx = 0.5 * self.w
        self.d.text((cx, yy), lines[0], font=font, fill=self.ink, anchor="mm")

    def paint(self):
        self.f.img.paste(self.bg)
        self.road()
        stations = []
        if self.action == "relay":
            n = len(self.a["steps"])
            stations = [(j - (n - 1) * 0.5) * 490 for j in range(n)]
        if self.action == "scan":
            stations = [0.0]
        for x in stations:
            self.station(x, False)
        barrier = self.action in ("release", "stop")
        if barrier and self.x < 0:
            self.gate()
        self.load()
        if barrier and self.x >= 0:
            self.gate()
        for x in stations:
            self.station(x, True)
        # Fade the far edge of the stage under the disclosure and label.
        mask = _haze(self.w, self.h)
        self.f.img.paste(self.bg.crop((0, 0, self.w, mask.height)), (0, 0), mask)
        self.caption()


@lru_cache(maxsize=4)
def _haze(w, h):
    gradient = np.linspace(0.0, 1.0, 128)
    ramp = np.clip((1 - gradient) * 2, 0, 1)
    return Image.fromarray((ramp[:, None] * 255).astype("uint8")).resize((w, max(1, round(h * 0.32))))
