"""Bounded drawing callbacks for one frame. The caller owns sampling and downscaling."""
from __future__ import annotations

import math
import re
from typing import Callable

import numpy as np
from PIL import Image, ImageChops, ImageDraw

from va.sourcing.artwork import _curve, _rect, _ring

NAMES = frozenset("""
    bg line path bezier rect ellipse circle polygon contour
    push pop translate rotate scale opacity rgb mix linear radial sprite
""".split())

API = """画布左上角为 (0,0)，右为 +x，下为 +y，短边为 1000。按调用顺序覆盖。
颜色用 #RGB、#RGBA、#RRGGBB、#RRGGBBAA，或 rgb(r,g,b,a=1)（RGB 0–255，透明度 0–1，1 不透明）。mix(c1,c2,t) 按 0–1 插值。
linear(x1,y1,x2,y2,c1,c2)、radial(cx,cy,r,c1,c2) 返回从起点到终点、从中心到边缘的渐变，端色可透明，范围外延续端色。渐变坐标随绘制时的变换。
bg(color) 铺满画布，有固定底图时忽略。line(x1,y1,x2,y2,color,width=2)、path(points,color,width=2) 折线、bezier(x0,y0,x1,y1,x2,y2,x3,y3,color,width=2) 三次曲线。
rect(x,y,w,h,fill,stroke=None,width=2,radius=0) 左上角、宽高、填色、描边色、线宽、圆角。
ellipse(cx,cy,rx,ry,fill,stroke=None,width=2)、circle(cx,cy,r,fill,stroke=None,width=2) 用中心和半径。
polygon(points,fill,stroke=None,width=2)、contour(points,fill,stroke=None,width=2) 自动闭合。points 为 [(x,y),...]，contour 为起点后每三点一段（控制点、控制点、终点）。仅描边时 fill 传 None。
push() 保存，pop() 恢复变换和透明度，必须配对。translate(x,y)、rotate(顺时针弧度)、scale(sx,sy=None) 在当前坐标系叠加。scale 传缩放倍数，累计不超过 64 倍，不能把宽高当倍数。opacity(a) 乘以 0–1 的不透明度。
有固定底图或透明素材表时可用 sprite(x,y,w,h,sx=0,sy=0,sw=None,sh=None)，把源图内 (sx,sy,sw,sh) 矩形复制到当前坐标系 (x,y,w,h)，源宽高默认到右下边界。固定底图保留原位置。透明素材表不会自动显示，用 bg 铺底后按需裁切绘制，保留透明边缘。
坐标绝对值、尺寸最多 10000，尺寸和线宽非负。折线和多边形最多 256 点，轮廓最多 32 段，push 最深 32 层。避免大面积重复涂绘。"""


def _num(value, lo=-10000, hi=10000):
    if type(value) not in (int, float) or not lo <= value <= hi:
        raise ValueError(f"expected a number in [{lo}, {hi}]")
    return value


def _rgba(value):
    if (type(value) is not str or len(value) not in (4, 5, 7, 9)
            or not re.fullmatch(r"#[0-9a-fA-F]+", value)):
        raise ValueError("expected #RGB, #RGBA, #RRGGBB or #RRGGBBAA")
    digits = value[1:]
    if len(digits) <= 4:
        digits = "".join(c*2 for c in digits)
    return tuple(bytes.fromhex(digits if len(digits) == 8 else digits+"ff"))


def _rgb(r, g, b, a=1):
    channels = [round(_num(c, 0, 255)) for c in (r, g, b)]
    return "#" + bytes([*channels, round(255*_num(a, 0, 1))]).hex()


def _mix(c1, c2, t):
    t = _num(t, 0, 1)
    return "#" + bytes(round(a+(b-a)*t) for a, b in zip(_rgba(c1), _rgba(c2))).hex()


def _linear(x1, y1, x2, y2, c1, c2):
    coords = tuple(map(_num, (x1, y1, x2, y2)))
    if math.hypot(x2-x1, y2-y1) < .0001:
        raise ValueError("linear needs two distinct endpoints")
    _rgba(c1)
    _rgba(c2)
    return ("linear", *coords, c1, c2)


def _radial(cx, cy, r, c1, c2):
    _rgba(c1)
    _rgba(c2)
    return ("radial", _num(cx), _num(cy), _num(r, .0001), c1, c2)


def _paint(value):
    # Programs can construct tuples themselves. Revalidate gradient descriptors.
    if type(value) is tuple and value and type(value[0]) is str:
        if len(value) == 7 and value[0] == "linear":
            return _linear(*value[1:])
        if len(value) == 6 and value[0] == "radial":
            return _radial(*value[1:])
        raise ValueError("invalid gradient")
    return _rgba(value)


def _points(points, minimum, maximum=256):
    if type(points) not in (list, tuple) or not minimum <= len(points) <= maximum:
        raise ValueError(f"expected {minimum}–{maximum} coordinate pairs")
    result = []
    for pair in points:
        if type(pair) not in (list, tuple) or len(pair) != 2:
            raise ValueError("expected (x,y) pairs")
        result.append((_num(pair[0]), _num(pair[1])))
    return result


class Canvas:
    """One RGB surface with a stack of local-to-pixel affine transforms."""

    def __init__(self, size: tuple[int, int], *, plate: Image.Image | None = None):
        if (type(size) is not tuple or len(size) != 2
                or any(type(n) is not int or not 1 <= n <= 8192 for n in size)
                or math.prod(size) > 16_777_216):
            raise ValueError("invalid canvas size (max 8192 per side, 16 megapixels)")
        if plate is not None and (not isinstance(plate, Image.Image) or plate.size != size):
            raise ValueError("plate must be fitted to the canvas size")
        self._plate = plate if plate is None or plate.mode in ("RGB", "RGBA") else plate.convert("RGB")
        self._fixed = self._plate is not None and self._plate.mode == "RGB"
        self.image = self._plate.copy() if self._fixed else Image.new("RGB", size, "#10131b")
        self._k = k = min(size)/1000
        self.width, self.height = (n*1000/min(size) for n in size)
        self._matrix = (k, 0, 0, k, 0, 0)
        self._opacity = 1
        self._stack = []
        self._shapes = 0
        self._vertices = 0
        # Scale the allowance with resolution, with a floor for small previews.
        self._budget = min(240_000_000, max(2_000_000, 64*math.prod(size)))

    rgb = staticmethod(_rgb)
    mix = staticmethod(_mix)
    linear = staticmethod(_linear)
    radial = staticmethod(_radial)

    def functions(self) -> dict[str, Callable]:
        return {name: getattr(self, name) for name in NAMES}

    def finish(self) -> Image.Image:
        if self._stack:
            raise ValueError("unmatched push() at end of frame")
        return self.image

    def push(self):
        if len(self._stack) >= 32:
            raise ValueError("canvas push depth exceeds 32")
        self._stack.append((self._matrix, self._opacity))

    def pop(self):
        if not self._stack:
            raise ValueError("pop() without push()")
        self._matrix, self._opacity = self._stack.pop()

    def opacity(self, a):
        self._opacity *= _num(a, 0, 1)

    def _point(self, x, y):
        a, b, c, d, e, f = self._matrix
        u, v = a*x+c*y+e, b*x+d*y+f
        if max(abs(u), abs(v)) > 32768:
            raise ValueError("transformed point too far outside canvas")
        return u, v

    def _det(self):
        a, b, c, d, _, _ = self._matrix
        return a*d-b*c

    def _inverse(self, left, top):
        """Map a clipped tile in pixel space back into logical coordinates."""
        a, b, c, d, e, f = self._matrix
        det = self._det()
        x, y = left-e, top-f
        return d/det, -c/det, (d*x-c*y)/det, -b/det, a/det, (a*y-b*x)/det

    def translate(self, x, y):
        self._matrix = (*self._matrix[:4], *self._point(_num(x), _num(y)))

    def rotate(self, angle):
        angle = _num(angle)
        u, v = math.cos(angle), math.sin(angle)
        a, b, c, d, e, f = self._matrix
        self._matrix = (u*a+v*c, u*b+v*d, u*c-v*a, u*d-v*b, e, f)

    def scale(self, sx, sy=None):
        sx, sy = _num(sx, -64, 64), _num(sx if sy is None else sy, -64, 64)
        a, b, c, d, e, f = self._matrix
        axes = (a*sx, b*sx, c*sy, d*sy)
        if max(map(abs, axes)) > 64*self._k:
            raise ValueError("cumulative scale too large")
        self._matrix = (*axes, e, f)

    def _count(self, vertices=0):
        self._shapes += 1
        self._vertices += vertices
        if self._shapes > 4096 or self._vertices > 65536:
            raise ValueError("canvas geometry budget exceeded")

    def _spend(self, pixels):
        self._budget -= pixels
        if self._budget < 0:
            raise ValueError("canvas pixel budget exceeded，缩小渐变范围，减少覆盖大半画幅的图层及路径包围框")

    def _bounds(self, points, pad=0):
        xs, ys = zip(*points)
        left, top = max(0, math.floor(min(xs))-pad), max(0, math.floor(min(ys))-pad)
        right = min(self.image.width, math.ceil(max(xs))+pad)
        bottom = min(self.image.height, math.ceil(max(ys))+pad)
        if left < right and top < bottom:
            return left, top, right, bottom
        return None

    def _gradient(self, box, paint, mask):
        """Use at most a 256k-pixel strip of float buffers, even for full-frame skies."""
        left, top, right, bottom = box
        a, b, c, d, e, f = self._inverse(left, top)
        first, last = _rgba(paint[-2]), _rgba(paint[-1])
        palette = np.linspace(first, last, 256)
        palette[:, 3] *= self._opacity
        palette = np.rint(palette).astype(np.uint8)
        colors = palette[:, :3].tobytes()
        alpha = palette[:, 3].tolist() if min(palette[:, 3]) < 255 else None
        x = np.arange(right-left, dtype=np.float32)+.5
        c -= paint[1]
        f -= paint[2]
        if paint[0] == "linear":
            dx, dy = paint[3]-paint[1], paint[4]-paint[2]
            norm = dx*dx+dy*dy
            xpart = ((a*dx+d*dy)*x + c*dx+f*dy)/norm
            ystep = (b*dx+e*dy)/norm
        rows = max(1, 262144//len(x))
        for start in range(0, bottom-top, rows):
            end = min(start+rows, bottom-top)
            y = (np.arange(start, end, dtype=np.float32)+.5)[:, None]
            if paint[0] == "linear":
                t = xpart + ystep*y
            else:
                t = (a*x+c+b*y)**2 + (d*x+f+e*y)**2
                np.sqrt(t, out=t)
                t /= paint[3]
            np.clip(t, 0, 1, out=t)
            indices = Image.fromarray((t*255+.5).astype(np.uint8))
            coverage = mask.crop((0, start, len(x), end)) if mask is not None else None
            if alpha is not None:
                opacity = indices.point(alpha)
                coverage = opacity if coverage is None else ImageChops.multiply(coverage, opacity)
            indices.putpalette(colors)
            self.image.paste(indices.convert("RGB"), (left, top+start), coverage)

    def _composite(self, box, paint, mask=None):
        if len(paint) != 4:
            self._gradient(box, paint, mask)
            return
        alpha = round(paint[3]*self._opacity)
        if alpha < 255:
            if mask is None:
                mask = Image.new("L", (box[2]-box[0], box[3]-box[1]), alpha)
            else:
                mask = mask.point(lambda v: alpha if v else 0)
        self.image.paste(paint[:3], box, mask)

    def bg(self, color):
        paint = _paint(color)
        self._count()
        if not self._fixed and self._opacity and abs(self._det()) > 1e-10:
            self._spend(math.prod(self.image.size)*(1 if len(paint) == 4 else 4))
            self._composite((0, 0, *self.image.size), paint)

    def _draw(self, points, fill, stroke, width, *, closed=True, visible=True):
        self._count(len(points))
        width = _num(width, 0, 1000)
        fill = None if fill is None else _paint(fill)
        stroke = None if stroke is None else _paint(stroke)
        if fill is None and stroke is None:
            raise ValueError("provide a fill or stroke color")
        det = abs(self._det())
        if not visible or not self._opacity or det <= 1e-10:
            return
        pixels = [self._point(x, y) for x, y in points]
        pen = max(1, round(width*math.sqrt(det))) if stroke and width else 0
        if pen > 2048:
            raise ValueError("transformed stroke too wide")
        box = self._bounds(pixels, pen//2 + 1)
        if box is None:
            return
        left, top, right, bottom = box
        size = right-left, bottom-top
        area = math.prod(size)
        local = [(round(x-left), round(y-top)) for x, y in pixels]
        if fill:
            self._spend(area*(1 if len(fill) == 4 else 4) + len(local)*size[1])
            mask = Image.new("L", size)
            ImageDraw.Draw(mask).polygon(local, fill=255)
            self._composite(box, fill, mask)
        if pen:
            if closed:
                local.append(local[0])
            length = sum(math.dist(p, q) for p, q in zip(local, local[1:]))
            self._spend(area*(1 if len(stroke) == 4 else 4) + length*pen + len(local)*pen*pen)
            mask = Image.new("L", size)
            ImageDraw.Draw(mask).line(local, fill=255, width=pen, joint="curve")
            self._composite(box, stroke, mask)

    def line(self, x1, y1, x2, y2, color, width=2):
        self.path([(x1, y1), (x2, y2)], color, width)

    def path(self, points, color, width=2):
        self._draw(_points(points, 2), None, color, width, closed=False)

    def bezier(self, x0, y0, x1, y1, x2, y2, x3, y3, color, width=2):
        points = [(_num(x0), _num(y0))]
        _curve(points, tuple(map(_num, (x1, y1, x2, y2, x3, y3))))
        self._draw(points, None, color, width, closed=False)

    def polygon(self, points, fill, stroke=None, width=2):
        self._draw(_points(points, 3), fill, stroke, width)

    def contour(self, points, fill, stroke=None, width=2):
        nodes = _points(points, 4, 97)
        if (len(nodes)-1) % 3:
            raise ValueError("contour needs a start and groups of three points")
        curve = [nodes[0]]
        for i in range(1, len(nodes), 3):
            _curve(curve, (*nodes[i], *nodes[i+1], *nodes[i+2]))
        self._draw(curve, fill, stroke, width)

    def rect(self, x, y, w, h, fill, stroke=None, width=2, radius=0):
        corners = _rect(_num(x), _num(y), _num(w, 0), _num(h, 0), _num(radius, 0))
        self._draw(corners, fill, stroke, width, visible=w and h)

    def ellipse(self, cx, cy, rx, ry, fill, stroke=None, width=2):
        cx, cy, rx, ry = _num(cx), _num(cy), _num(rx, 0), _num(ry, 0)
        radius = max(rx, ry)*max(map(abs, self._matrix[:4]))
        n = 16 if radius <= 8 else 32 if radius <= 40 else 64 if radius <= 200 else 144
        points = [(cx+rx*u, cy+ry*v) for u, v in _ring(n)]
        self._draw(points, fill, stroke, width, visible=rx and ry)

    def circle(self, cx, cy, r, fill, stroke=None, width=2):
        self.ellipse(cx, cy, r, r, fill, stroke, width)

    def sprite(self, x, y, w, h, sx=0, sy=0, sw=None, sh=None):
        if self._plate is None:
            raise ValueError("sprite requires a plate")
        self._count()
        x, y, w, h = _num(x), _num(y), _num(w, 0), _num(h, 0)
        sx, sy = _num(sx, 0, self.width), _num(sy, 0, self.height)
        sw = self.width-sx if sw is None else _num(sw, 0, self.width)
        sh = self.height-sy if sh is None else _num(sh, 0, self.height)
        if sx+sw > self.width+1e-7 or sy+sh > self.height+1e-7:
            raise ValueError("sprite source outside plate")
        crop = tuple(round(n*self._k) for n in (sx, sy, sx+sw, sy+sh))
        source_w, source_h = crop[2]-crop[0], crop[3]-crop[1]
        if source_w <= 0 or source_h <= 0:
            raise ValueError("sprite source needs at least one pixel")
        if not self._opacity or abs(self._det()) <= 1e-10 or min(w, h) < 1e-6:
            return
        box = self._bounds([self._point(i, j) for i, j in _rect(x, y, w, h, 0)])
        if box is None:
            return
        left, top, right, bottom = box
        size = right-left, bottom-top
        cost = source_w*source_h + 3*math.prod(size)
        self._spend(cost if self._fixed else 2*cost)
        source = self._plate if crop == (0, 0, *self._plate.size) else self._plate.crop(crop)
        a, b, c, d, e, f = self._inverse(left, top)
        kx, ky = source_w/w, source_h/h
        # Snap roundoff at pixel boundaries. Identity copies preserve every channel.
        affine = tuple(round(n, 10) for n in (a*kx, b*kx, (c-x)*kx, d*ky, e*ky, (f-y)*ky))
        alpha = round(self._opacity*255)
        direct = affine == (1, 0, 0, 0, 1, 0) and size == source.size
        # Pillow resamples RGBA in premultiplied form to avoid color bleeding.
        tile = source if direct else source.transform(
            size, Image.Transform.AFFINE, affine, Image.Resampling.BILINEAR)
        if tile.mode == "RGBA":
            mask = tile.getchannel("A")
            if alpha < 255:
                mask = mask.point(lambda v: round(v*self._opacity))
        elif direct:
            mask = None if alpha == 255 else Image.new("L", size, alpha)
        else:
            # Hide the empty corners outside a transformed RGB rectangle.
            mask = Image.new("L", source.size, alpha).transform(size, Image.Transform.AFFINE, affine)
        self.image.paste(tile, box, mask)
