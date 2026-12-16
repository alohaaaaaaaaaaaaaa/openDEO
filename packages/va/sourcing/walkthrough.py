"""Illustrate an operation with moving objects. Labels are data, never executable code."""
from __future__ import annotations

import math
import re

from PIL import Image, ImageDraw

from va.sourcing.typography import _display_font

SCENES = ("request", "route", "filter", "inspect", "compare", "resolve")
DOC = ("{scene:request|route|filter|inspect|compare|resolve, subject, action, result?, detail?, "
       "items?:[短标签], focus?:从0起的索引}：带“示意”标注的操作动画。依次可选发送、往返传递、"
       "筛选、局部检查、两种情况对照或揭示结果。subject 为对象，action 为动作，result 为有依据的结果或预期，"
       "detail 交代限定，左上角已标示意，不重复添加。filter 需给候选和要强调的 focus，compare 需两个对照项，其他场景按需提供；"
       "最多5项，每项宜12字以内。均为直接上屏的文案，禁止写如何排版、变色、镜头运动。"
       "request 无 items 时只演示按下发送键，要在原选项上点击须带完整 items 与 focus。"
       "filter 的 result 与选中项相同时，筛选后只留下这一项。inspect 点开某项时会展开 result，"
       "给出真实可读的内容，不要只写‘详情’。"
       "route 只表示一次往返，resolve 打开信封展示单项结果。不可代替实拍、真实运行或产品截图。")


def prepare(raw: dict) -> dict:
    scene = raw.get("scene")
    if scene not in SCENES:
        raise ValueError("walkthrough needs a supported scene")

    def label(value):
        if not isinstance(value, str) or len(value) > 64:
            raise ValueError("walkthrough labels must be short strings")
        return " ".join(value.split())

    data = {k: label(raw[k]) if raw.get(k) is not None else "" for k in ("subject", "action", "result", "detail")}
    if not data["subject"] or not data["action"]:
        raise ValueError("walkthrough needs a subject and an action")
    items = raw.get("items") if raw.get("items") is not None else []
    if not isinstance(items, list) or len(items) > 5:
        raise ValueError("walkthrough needs at most five labels")
    items = [label(x) for x in items]
    if any(not value for value in items):
        raise ValueError("walkthrough item labels cannot be empty")
    focus = raw.get("focus")
    if focus is not None and (type(focus) is not int or not 0 <= focus < len(items)):
        raise ValueError("walkthrough focus must point to an existing item")
    if scene == "filter" and (len(items) < 2 or focus is None):
        raise ValueError("filter needs at least two items and an explicit focus")
    if scene == "request" and len(items) > 1 and focus is None:
        raise ValueError("request with choices needs an explicit focus")
    if scene == "request" and len(items) == 1:
        focus = 0
    if scene == "resolve" and len(items) > 1:
        raise ValueError("resolve reveals a single item")
    if scene == "compare" and len(items) != 2:
        raise ValueError("compare needs two items")
    return dict(data, scene=scene, items=items, focus=focus)


def disclosure(data: dict) -> str:
    """Keep a stand-alone qualifier in the attribution corner, always including 示意."""
    detail = data["detail"]
    if len(detail) <= 18 and re.fullmatch(r"(?:(?:仅作|虚构|教学|界面|模拟|数据|情景|场景)*(?:演示|示例|示意|例子)[·｜ ]*)+", detail):
        return detail if "示意" in detail else detail + " · 示意"
    return "示意"


def draw(f, p, a):
    _Stage(f, p, a).paint()


def _travel(t, start, end):
    q = min(1., max(0., (t - start) / (end - start)))
    return q * q * (3 - 2 * q)


# The illustrations are assembled on a common artboard. The selected object,
# contact point and its resulting state share coordinates, including in 9:16.
class _Stage:
    def __init__(self, f, p, data):
        self.f, self.p, self.a = f, p, data
        self.cx, self.cy = f.w / 2, f.h * .423
        self.wide = f.w > f.h * 1.25
        self.ink, self.sheet, self.hot, self.cool, self.shadow = {
            "studio": ("#151341", "#fff9e6", "#ffb842", "#85f4da", "#10236f"),
            "paper": ("#211637", "#fffdf5", "#ff724b", "#97dec9", "#b4a28b"),
            "cinema": ("#131e2a", "#f7efd8", "#ff8666", "#78e4ce", "#020812"),
        }[f.st.theme]
        self.width = 930
        self.scale = min(f.w / 1090, .00065 * f.h)
        self.art_scale = min(.001 * f.w, .001 * f.h) if self.wide else self.scale
        if self.wide:
            self.scale = min(.00042*f.w, .00092*f.h)
            self.art_scale = min(self.art_scale, .00050 * f.w)
            self.width = 866
        self.labels = data["items"]
        self.selected = data["focus"]
        self.expand = bool(data["scene"] == "inspect" and self.labels and self.selected is not None
                           and data["result"] and re.search("点开|打开|展开|点进|查看详情", data["action"]))
        self.d = f.d

    def coord(self, x, y):
        return self.f.u(self.cx + x * self.scale), self.f.u(self.cy + y * self.scale)

    def px(self, n):
        return max(1, self.f.u(n * self.scale))

    def box(self, x, y, w, h, radius, color, stroke=None, width=4):
        self.d.rounded_rectangle([self.coord(x - w/2, y - h/2), self.coord(x + w/2, y + h/2)],
                                 self.px(radius), fill=color, outline=stroke, width=self.px(width))

    def dot(self, x, y, radius, fill, stroke=None, width=3):
        self.d.ellipse([self.coord(x-radius, y-radius), self.coord(x+radius, y+radius)],
                       fill=fill, outline=stroke, width=self.px(width))

    def line(self, points, color, width):
        self.d.line([self.coord(x, y) for x, y in points], fill=color, width=self.px(width), joint="curve")

    def shape(self, points, color, stroke=None):
        self.d.polygon([self.coord(x, y) for x, y in points], fill=color)
        if stroke:
            self.line(points + [points[0]], stroke, 5)

    def text(self, x, y, s, size, width, color, rows=1, height=104):
        if not s:
            return
        from va.sourcing.motion import _fit_text
        # Labels use a sans face on every stock. The print palette and
        # background, rather than a different typeface, signal the theme.
        lines, px = _fit_text(s, self.px(width), self.px(size), rows, self.px(height), "studio")
        for i, part in enumerate(lines):
            xx, yy = self.coord(x,y)
            self.d.text((xx, round(yy+(i-(len(lines)-1)/2)*px*1.27)), part,
                        font=_display_font("studio", part.isascii(), px), anchor="mm", fill=color)

    def pointer(self, x, y, p):
        if p <= 0:
            return
        contact = math.sin(math.pi * p)
        scale = 1.1 - .25 * contact
        if .2 < p < .75:
            self.dot(x, y, 18+84*(p-.2), None, self.hot, 7)
        self.shape([(x+dx*scale, y+dy*scale) for dx, dy in
                    [(0, 0), (97, 45), (57, 56), (42, 99)]], self.sheet, self.ink)

    def file(self, x, y, width, height, fill):
        # Folded paper with a turned corner and offset ink shadow.
        a, b = width/2, height/2
        r = min(65, width*.24)
        outline = [(-a, -b), (a-r, -b), (a, r-b), (a, b), (-a, b)]
        self.shape([(x+dx+12, y+dy+13) for dx, dy in outline], self.ink)
        self.shape([(x+dx, y+dy) for dx, dy in outline], fill, self.ink)
        self.shape([(x+a-r, y-b), (x+a-r, y+r-b), (x+a, y+r-b)], self.hot, self.ink)

    def paint(self):
        f, a, p = self.f, self.a, self.p
        # Keep the disclosure and the result stationary long enough to read.
        # Motion is tied to the actual shot duration, independent of chart holds.
        if self.wide:
            self.cx = .265 * f.w
            self.cy = .432 * f.h
        tall = f.h > f.w * 1.65
        title_y, action_y, result_y, note_y = (-201, -50, 123, 256) if self.wide else (-409, -267, 357, 462)
        if tall:
            title_y, action_y, result_y, note_y = -491, -339, 415, 532
        self.text(0, title_y, a["subject"], 106, self.width, f.st.ink, 2, 146)
        self.text(0, action_y, a["action"], 55, self.width, f.st.mute, 2, 86)
        reveal = _travel(p, .54 if a["scene"] != "route" else .70, .84)
        if reveal and not self.expand and not (self.selected is not None and a["result"] == self.labels[self.selected]):
            self.text(0, result_y+14*(1-reveal), a["result"], 65, self.width, f.st.accent, 2, 110)
        if disclosure(a) == "示意" and a["detail"] != "示意":
            self.text(0, note_y, a["detail"], 34, self.width, f.st.mute, 2, 65)
        if self.wide:
            self.cx = .721 * f.w
            self.cy = .41 * f.h
        self.scale = self.art_scale * (.954 + .046 * _travel(p, 0, 1)) * (1.09 if tall else 1.)
        getattr(self, "_" + a["scene"])()

    def _filter(self):
        n, p, focus = len(self.labels), self.p, self.selected
        spacing = min(153, 455 / n)
        click = _travel(p, .35, .56)
        lift = _travel(p, .49, .75)
        isolate = self.a["scene"] == "filter" and self.a["result"] == self.labels[focus]
        drop = _travel(p, .55, .75) if isolate else 0.
        settle = _travel(p, .68, .89) if isolate else 0.
        for i, label in enumerate(self.labels):
            active = i == focus
            if not active and drop == 1:
                continue
            enter = _travel(p, 0, .13+.048*i)
            y = (i-(n-1)/2)*spacing + 40
            x = -50*(1-enter) + (28 if active else -28)*lift
            width = 750 + (44 if active else -54)*lift
            h = spacing * .87
            if active:
                x *= 1-settle
                y = y*(1-settle) + settle * 19
                h += settle * (217-h)
            else:
                x += (-1 if i < focus and not self.wide else 1)*drop*1250
            self.box(x+9, y+10, width, h, 21, self.shadow)
            self.box(x, y, width, h, 21, self.hot if active and click > .5 else self.sheet, self.ink, 5)
            self.dot(x-302, y, 21, self.sheet, self.ink, 5)
            if active and click:
                self.dot(x-302, y, 12*click, self.ink)
            self.text(x+25, y, label, 45+24*settle, width-194, self.ink, 2, h-15)
        move = _travel(p, .04, .44)
        end = _travel(p, .57, .89)
        # Move out to the margin after contact so the pointer never settles over another choice.
        if not self.wide or settle < .15:
            self.pointer(-370+68*move-122*end-185*settle, 172+((focus-(n-1)/2)*spacing-132)*move+22*end,
                         _travel(p, 0, .91))

    def _request(self):
        p = self.p
        if self.labels:
            self._filter()
            return
        click = _travel(p, .23, .46)
        response = _travel(p, .48, .72)
        y = 55 + 17*math.sin(click*math.pi)
        # A mechanical key bottoms out, releases, then spreads a response pulse.
        self.dot(0, y, 185 + 49*response, None, self.cool, 4)
        self.dot(0, y+17, 163, self.ink)
        self.dot(0, y, 163, self.cool if click > .5 else self.hot, self.ink, 7)
        self.dot(0, y, 138, None, self.ink, 3)
        for i in range(16):
            t = i*math.pi/8
            r = 199 + 30*response
            self.line([(k*math.cos(t), y+k*math.sin(t)) for k in [r, r+7+11*response]], self.f.st.ink, 5)
        self.line([(-68, y), (60, y)], self.ink, 18)
        self.line([(5, y-60), (66, y), (5, y+60)], self.ink, 18)
        slide = _travel(p, .01, .31) - .84*_travel(p, .46, .86)
        self.pointer(262-200*slide, 187-139*slide, _travel(p, .01, .71))

    def _route(self):
        p = self.p
        reach = 396 if self.wide else 320
        for sign in (-1, 1):
            x = sign*reach
            self.file(x, 34, 212, 245, self.sheet if sign < 0 else self.cool)
            self.line([(x-60, -12), (x+23, -12)], self.ink, 9)
            for j in (23, 57, 91):
                self.line([(x-60, j), (x+60, j)], self.ink, 6)
        turn = _travel(p, 0, .50) + _travel(p, .46, .96)
        for i in range(1, 50):
            a = math.pi*i/25
            if abs(math.sin(a)) > .77:
                self.dot(-reach*math.cos(a), 38-184*math.sin(a), 4, self.f.st.mute)
        angle = math.pi*turn
        x, y = -reach*math.cos(angle), 38-184*math.sin(angle)
        self.box(x+7, y+7, 106, 73, 9, self.ink)
        self.box(x, y, 106, 73, 9, self.hot if turn <= 1 else self.cool, self.ink)
        self.line([(x-49,y-31), (x,y+7), (x+49,y-31)], self.ink, 5)
        if self.labels:
            self.text(0, 37, self.labels[min(len(self.labels)-1, int(turn/2*len(self.labels)))],
                      43, 2*reach-278, self.f.st.ink, 2, 114)

    def _inspect(self):
        p = self.p
        self.file(0, 37, 680, 447, self.sheet)
        items = self.labels
        n = len(items) or 5
        focus = self.selected if self.selected is not None else n//2
        step = min(87, 347/n)
        pos = _travel(p, .03, .43 if self.expand else .58)
        open_page = _travel(p, .46, .73) if self.expand else 0.
        for i in range(n):
            y = (i-(n-1)/2)*step + 39
            if i == focus and pos:
                self.box(-11, y, 556*pos, step*.92, 9, self.cool)
            if items:
                self.text(-21, y, items[i], 42, 508, self.ink, 2, step*.86)
            else:
                self.box(-77, y, 364 if i % 2 else 411, 15, 6, self.ink)
        x = -294 + 552*pos
        y = -89*(1-pos) + (39+(focus-(n-1)/2)*step)*pos
        if self.expand:
            # Make the selected row unfold into the detail it refers to.
            # The page keeps its original name and position during the lift.
            self.pointer(344-190*pos+480*open_page, y+2, _travel(p, .02, .64))
            if open_page:
                h = step+(418-step)*open_page
                cy = y+(41-y)*open_page
                self.box(0, cy+9, 675, h, 18, self.ink)
                self.box(-7, cy, 675, h, 18, self.cool, self.ink, 6)
                self.text(-7, cy-.275*h*open_page, items[focus], 44, 568, self.ink, 2, min(86, h*.79))
                if open_page > .66:
                    self.line([(-274, cy-.09*h), (260, cy-.09*h)], self.ink, 4)
                    self.text(-7, cy+.182*h, self.a["result"], 72, 578, self.ink, 2, h*.42)
            return
        # The lens magnifies the drawn page as it travels. Park it in
        # the margin after the scan so a long label is still legible.
        cx, cy = self.coord(x, y)
        radius = self.px(79)
        source = self.px(49)
        size = 2 * radius
        glass = self.f.img.crop((cx-source, cy-source, cx+source, cy+source))
        mask = Image.new("L", (size, size))
        ImageDraw.Draw(mask).ellipse((0, 0, size-1, size-1), fill=255)
        self.f.img.paste(glass.resize(mask.size, Image.Resampling.BICUBIC), (cx-radius, cy-radius), mask)
        self.line([(x+51, y+51), (x+115, y+115)], self.ink, 33)
        self.line([(x+65, y+65), (x+104, y+104)], self.hot, 16)
        self.dot(x, y, 82, None, self.ink, 16)
        self.dot(x, y, 78, None, self.hot, 7)

    def _compare(self):
        for i, label in enumerate(self.labels):
            enter = _travel(self.p, .01+.19*i, .31+.21*i)
            x = (-1 if i==0 else 1)*(223 + (1-enter)*38)
            y = 26 + (1-enter)*92
            self.file(x, y, 388, 408, self.sheet if i == 0 else self.cool)
            self.dot(x-115, y-121, 42, self.ink)
            self.text(x-115, y-121, "AB"[i], 49, 73, self.sheet)
            self.text(x, y+26, label, 48, 332, self.ink, 4, 178)
            if i == self.selected:
                self.box(x, y+162, 215*_travel(self.p, .43, .63)+1, 14, 6, self.hot)

    def _resolve(self):
        t = _travel(self.p, .08, .68)
        self.box(0, 98, 670, 289, 20, self.ink)
        self.shape([(-330,-36), (0, -30-185*t), (330,-36)], self.hot, self.ink)
        self.file(0, 98-176*t, 518, 252, self.sheet)
        if self.labels:
            i = self.selected if self.selected is not None else 0
            self.text(0, 72-176*t, self.labels[i], 55, 445, self.ink, 2, 122)
        else:
            for i in range(3):
                self.box(0, 15-176*t+39*i, 319 if i else 210, 15, 5, self.ink)
        self.shape([(-335, -34), (0, 90), (335,-34), (335,238),(-335,238)], self.cool, self.ink)
        self.dot(0, 105, 48, self.hot, self.ink, 5)
        self.dot(0, 105, 18, self.ink)
