"""Render a closed, data-only vocabulary of animated vector illustrations.

Geometry lives on a 1000-unit square. Model input never selects files, fonts,
commands or Python callables. All intermediate surfaces are frame bounded.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from PIL import Image, ImageChops, ImageDraw

_COLOR = re.compile(r"#[a-fA-F0-9]{6}")
_TOKEN = re.compile(r"[MLQCZ]|[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_ARITY = {"M": 2, "L": 2, "Q": 4, "C": 6}
_IDENTITY = [0, 0, 0, 0, 1, 1]
_LIMITS = ((0, 1), (-2200, 2200), (-2200, 2200), (-1080, 1080), (0, 5), (0, 1))
_AXIS_LIMITS = (*_LIMITS[:5], (0, 5), _LIMITS[-1])


def _num(n, lo=-1600, hi=2600):
    # The range comparison also rejects infinity and NaN without coercing
    # arbitrary-size JSON integers to floating point.
    if type(n) not in (int, float) or not lo <= n <= hi:
        raise ValueError(f"expected a number in [{lo}, {hi}]")
    return n


def _color(s):
    if not isinstance(s, str) or not _COLOR.fullmatch(s):
        raise ValueError("expected a six-digit #RRGGBB color")
    return s


def _tokens(d):
    if not isinstance(d, str) or not 1 <= len(d) <= 2048:
        raise ValueError("path needs 1–2048 characters")
    tokens, last = [], 0
    for m in _TOKEN.finditer(d):
        sep, token = d[last:m.start()], m[0]
        command = token in "MLQCZ"
        follows_number = bool(tokens) and isinstance(tokens[-1], float)
        if sep.strip() and not (sep.strip() == "," and follows_number and not command):
            raise ValueError("invalid path character or separator")
        if not sep and follows_number and not command and token[0] not in "+-":
            raise ValueError("missing path separator")
        tokens.append(token if command else _num(float(token)))
        last = m.end()
    if d[last:].strip() or not tokens or tokens[0] != "M":
        raise ValueError("path must start with absolute M and use only M L Q C Z")
    return tokens


def _curve(points, coords):
    """Flatten after parsing. Small accents cost less than sweeping curves."""
    x, y = points[-1]
    u, v = coords[-2:]
    if len(coords) == 4:
        a, b = coords[:2]
        c, d = (2*a+u)/3, (2*b+v)/3
        a, b = (x+2*a)/3, (y+2*b)/3
    else:
        a, b, c, d = coords[:4]
    length = math.hypot(a-x, b-y) + math.hypot(c-a, d-b) + math.hypot(u-c, v-d)
    n = max(5, min(48, math.ceil(math.sqrt(length))))
    for i in range(1, n+1):
        t, s = i/n, 1-i/n
        points.append((s*s*s*x + 3*s*t*(s*a+t*c) + t*t*t*u,
                       s*s*s*y + 3*s*t*(s*b+t*d) + t*t*t*v))


def _path(d):
    tokens = _tokens(d)
    contours, points = [], []
    command = None
    i = segments = 0
    while i < len(tokens):
        if isinstance(tokens[i], str):
            command = tokens[i]
            i += 1
        if command is None or (not points and command != "M"):
            raise ValueError("start each path contour with M")
        if command == "Z":
            contours.append(tuple(points))
            command, points = None, []
            continue
        count = _ARITY[command]
        values = tokens[i:i+count]
        if len(values) != count or any(isinstance(x, str) for x in values):
            raise ValueError(f"expected {count} coordinates after {command}")
        i += count
        if command == "M":
            if points:
                contours.append(tuple(points))
            points = [tuple(values)]
            command = "L"
            continue
        segments += 1
        if segments > 96:
            raise ValueError("path exceeds 96 segments")
        if command == "L":
            points.append(tuple(values))
        else:
            _curve(points, values)
    if points:
        contours.append(tuple(points))
    if not contours or any(len(c) < 3 for c in contours):
        raise ValueError("path contours must enclose a shape")
    return tuple(contours)


@lru_cache(maxsize=16)
def _ring(n):
    return tuple((math.cos(i*math.tau/n), math.sin(i*math.tau/n)) for i in range(n))


def _rect(x, y, w, h, r):
    r = min(r, w/2, h/2)
    if r == 0:
        return ((x, y), (x+w, y), (x+w, y+h), (x, y+h))
    centers = ((x+w-r, y+h-r), (x+r, y+h-r), (x+r, y+r), (x+w-r, y+r))
    circle = _ring(48)
    return tuple((cx+r*circle[j % 48][0], cy+r*circle[j % 48][1])
                 for i, (cx, cy) in enumerate(centers) for j in range(i*12, i*12+13))


@dataclass(frozen=True)
class _Shape:
    contours: tuple
    fill: str
    width: float
    bounds: tuple
    points: int


@lru_cache(maxsize=512, typed=True)
def _bake(kind, *args):
    width = 0
    if kind in ("rect", "oval") and len(args) == (6 if kind == "rect" else 5):
        x, y = _num(args[0]), _num(args[1])
        w, h = _num(args[2], 0, 3200), _num(args[3], 0, 3200)
        if not w or not h:
            raise ValueError("rect and oval dimensions must be positive")
        color = _color(args[-1])
        if kind == "rect":
            contours = (_rect(x, y, w, h, _num(args[4], 0, 3200)),)
        else:
            n = 32 if max(w, h) <= 40 else 64 if max(w, h) <= 200 else 112
            contours = (tuple((x+w*u, y+h*v) for u, v in _ring(n)),)
    elif kind in ("poly", "line") and args:
        color = _color(args[0])
        if kind == "line" and (len(args) < 2 or not (width := _num(args[1], 0, 200))):
            raise ValueError("line width must be positive")
        values = args[2:] if width else args[1:]
        if not (4 if width else 6) <= len(values) <= 192 or len(values) % 2:
            raise ValueError("line needs 2–96 and poly 3–96 coordinate pairs")
        contours = (tuple((_num(x), _num(y)) for x, y in zip(values[::2], values[1::2])),)
    elif kind == "path" and len(args) == 2:
        color = _color(args[0])
        contours = _path(args[1])
    else:
        raise ValueError("expected rect, oval, poly, line or path with the declared arguments")
    xs, ys = zip(*(p for contour in contours for p in contour))
    r = width/2
    return _Shape(contours, color, width,
                  (min(xs)-r, min(ys)-r, max(xs)+r, max(ys)+r), len(xs))


def _keys(raw):
    if not isinstance(raw, list) or len(raw) > 24:
        raise ValueError("keys must be an array with at most 24 poses")
    poses = []
    for k in raw:
        if not isinstance(k, list) or not 1 <= len(k) <= 7:
            raise ValueError("expected [t,dx?,dy?,angle?,scale?,opacity?] or [t,dx,dy,angle,sx,sy,opacity]")
        # Only the full seven-field form names a second scale. In particular,
        # six fields must still validate the last value as opacity.
        limits = _AXIS_LIMITS if len(k) == 7 else _LIMITS
        values = [_num(v, *bounds) for v, bounds in zip(k, limits)]
        if poses and values[0] <= poses[-1][0]:
            raise ValueError("key times must increase strictly")
        poses.append(values + _IDENTITY[len(k):])
    # Keep legacy tracks byte-compatible. Promote short poses only on a track
    # with a stretch pose, so Hermite tangents all refer to the same channels.
    if any(len(k) == 7 for k in poses):
        for k in poses:
            if len(k) == 6:
                k.insert(5, k[4])
    return poses or [_IDENTITY.copy()]


def prepare(raw: dict) -> dict:
    """Validate into independent JSON values, suitable for caching or revalidation."""
    if not isinstance(raw, dict) or raw.keys() - {"bg", "layers", "camera", "camera_end", "illustrative"}:
        raise ValueError("unexpected artwork fields")
    bg, layers = _color(raw.get("bg")), raw.get("layers")
    if not isinstance(layers, list) or not 1 <= len(layers) <= 32:
        raise ValueError("artwork needs 1–32 layers")
    result = {"bg": bg, "layers": []}
    for key in ("camera", "camera_end"):
        if key not in raw:
            continue
        camera = raw[key]
        if not isinstance(camera, list) or len(camera) != 3:
            raise ValueError(f"{key} needs [cx, cy, zoom]")
        result[key] = [_num(camera[0], 0, 1000), _num(camera[1], 0, 1000), _num(camera[2], 1, 3)]
    if "illustrative" in raw:
        if not isinstance(raw["illustrative"], bool):
            raise ValueError("illustrative must be boolean")
        result["illustrative"] = raw["illustrative"]
    ids = set()
    total = points = stroke_cost = 0
    zoom = max(result.get(key, (500, 500, 1))[2] for key in ("camera", "camera_end"))
    for i, layer in enumerate(layers):
        if not isinstance(layer, dict) or layer.keys() - {"id", "shapes", "pivot", "keys"}:
            raise ValueError(f"invalid layer {i}")
        name, shapes = layer.get("id"), layer.get("shapes")
        if not isinstance(name, str) or not 1 <= len(name) <= 64 or not name.strip() or name.strip() in ids:
            raise ValueError("layer ids must be unique and 1–64 characters")
        ids.add(name.strip())
        if not isinstance(shapes, list) or not 1 <= len(shapes) <= 128:
            raise ValueError(f"layer {name} needs 1–128 shapes")
        total += len(shapes)
        if total > 480:
            raise ValueError("artwork exceeds 480 shapes")
        item = {"id": name.strip(), "shapes": [], "keys": _keys(layer.get("keys", []))}
        max_scale = max(max(k[4:-1]) for k in item["keys"])
        if "pivot" in layer:
            pivot = layer["pivot"]
            if not isinstance(pivot, list) or len(pivot) != 2:
                raise ValueError("pivot needs two coordinates")
            item["pivot"] = [_num(x) for x in pivot]
        for j, shape in enumerate(shapes):
            if not isinstance(shape, list) or not 1 <= len(shape) <= 195:
                raise ValueError(f"invalid shape {j} in layer {name}")
            try:
                geometry = _bake(*shape)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"layer {name}, shape {j}: {exc}") from exc
            points += geometry.points
            if points > 49152:
                raise ValueError("artwork exceeds the flattened geometry budget")
            # A thick line expands each segment into a separate filled
            # polygon. Bound work even for repeated back-and-forth strokes.
            if geometry.width:
                stroke_cost += (geometry.points-1)*max(8, geometry.width*max_scale*zoom)
                if stroke_cost > 65536:
                    raise ValueError("artwork exceeds the stroke budget")
            item["shapes"].append(shape.copy())
        result["layers"].append(item)
    return result


def _pose(keys, p):
    """Monotone Hermite easing. A moving joint glides through intermediate
    poses, slowing at changes of direction and at the two ends of a take."""
    if p <= keys[0][0]:
        return keys[0][1:]
    if p >= keys[-1][0]:
        return keys[-1][1:]
    i = next(j for j in range(1, len(keys)) if keys[j][0] >= p)
    a, b = keys[i-1], keys[i]
    dt = b[0]-a[0]
    t = (p-a[0])/dt

    def slope(j, k):
        if j == 0 or j == len(keys)-1:
            return 0.
        left, m, right = keys[j-1:j+2]
        x, y = m[k]-left[k], right[k]-m[k]
        if x*y <= 0:
            return 0.
        span = right[0]-left[0]
        weight = x*((right[0]-m[0])/span) + y*((m[0]-left[0])/span)
        return (2*x*y/weight)*(dt/span)

    result = []
    for k in range(1, len(a)):
        x, y = a[k], b[k]
        val = x + (y-x)*t*t*(3-2*t) + t*(1-t)*((1-t)*slope(i-1, k) - t*slope(i, k))
        result.append(max(min(x, y), min(max(x, y), val)))
    return result


def _stretch_line(d, contour, pts, shape, matrix):
    """Transform the outline, including round joins, in the same axes as the fill."""
    a, b, c, e = matrix
    radius = shape.width/2
    for (x, y), (u, v), (x0, y0), (x1, y1) in zip(contour, contour[1:], pts, pts[1:]):
        length = math.hypot(u-x, v-y)
        if not length:
            continue
        nx, ny = (y-v)/length*radius, (u-x)/length*radius
        dx, dy = a*nx+c*ny, b*nx+e*ny
        d.polygon([(x0+dx, y0+dy), (x1+dx, y1+dy),
                   (x1-dx, y1-dy), (x0-dx, y0-dy)], fill=shape.fill)
    for x, y in pts[1:-1]:
        d.polygon([(x+radius*(a*u+c*v), y+radius*(b*u+e*v)) for u, v in _ring(32)],
                  fill=shape.fill)


def _placement(layer, p, origin, k):
    pose = _pose(layer["keys"], p)
    dx, dy, degrees, sx = pose[:4]
    sy, opacity = pose[-2:]
    if opacity <= 0 or sx <= 0 or sy <= 0:
        return
    shapes = [_bake(*s) for s in layer["shapes"]]
    left = min(s.bounds[0] for s in shapes)
    top = min(s.bounds[1] for s in shapes)
    right = max(s.bounds[2] for s in shapes)
    bottom = max(s.bounds[3] for s in shapes)
    px, py = layer.get("pivot", ((left+right)*.5, (top+bottom)*.5))
    # Scale and rotate in local coordinates, then translate in world space.
    cosine, sine = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    a, b = sx*k*cosine, sx*k*sine
    c, e = -sy*k*sine, sy*k*cosine
    ox = origin[0]+(px+dx)*k-px*a-py*c
    oy = origin[1]+(py+dy)*k-px*b-py*e
    corners = ((left, top), (left, bottom), (right, top), (right, bottom))
    xs, ys = zip(*((x*a+y*c+ox, x*b+y*e+oy) for x, y in corners))
    return (min(xs), min(ys), max(xs), max(ys)), shapes, (a, b, c, e, ox, oy), (sx, sy, opacity)


def layer_bounds(layer, p):
    """Approximate world bounds before clipping and occlusion, using the render transform."""
    placement = _placement(layer, p, (0, 0), 1)
    return tuple(round(v) for v in placement[0]) if placement else None


def _paint_layer(image, layer, p, origin, k):
    placement = _placement(layer, p, origin, k)
    if placement is None:
        return
    (left, top, right, bottom), shapes, (a, b, c, e, ox, oy), (sx, sy, opacity) = placement
    x0, y0 = max(0, math.floor(left)-2), max(0, math.floor(top)-2)
    x1, y1 = min(image.width, math.ceil(right)+2), min(image.height, math.ceil(bottom)+2)
    if x1 <= x0 or y1 <= y0:
        return
    # Isolate the group for opacity, so overlapping parts don't accumulate
    # multiple coats of translucent paint. Never allocate past the viewport.
    tile = image
    if opacity < 1:
        tile = image.crop((x0, y0, x1, y1))
        ox, oy = ox-x0, oy-y0
    d = ImageDraw.Draw(tile)
    for shape in shapes:
        for contour in shape.contours:
            pts = [(ox+x*a+y*c, oy+x*b+y*e) for x, y in contour]
            if shape.width and sx != sy:
                _stretch_line(d, contour, pts, shape, (a, b, c, e))
            elif shape.width:
                width = max(1, round(shape.width*k*sx))
                d.line(pts, fill=shape.fill, width=width, joint="curve")
            else:
                d.polygon(pts, fill=shape.fill)
    if opacity < 1:
        image.paste(tile, (x0, y0), Image.new("L", tile.size, round(255*opacity)))


@lru_cache(maxsize=1)
def _grain(size, theme):
    """A stationary monochrome print plate, shared by successive frames."""
    rng = np.random.default_rng(79)
    amplitude = 4.5 if theme == "paper" else 2.6
    noise = rng.normal(128, amplitude, (384, 384))
    tile = Image.fromarray(np.rint(noise).astype(np.uint8))
    plate = Image.new("L", size)
    for y in range(0, size[1], tile.height):
        for x in range(0, size[0], tile.width):
            plate.paste(tile, (x, y))
    return plate.convert("RGB")


def projection(size, a, p):
    """Use exactly the same camera for composition, proofs and final pixels."""
    width, height = size
    view = a.get("camera", (500, 500, 1))
    if "camera_end" in a:
        t = min(1., max(0., p))
        t = t*t*(3-2*t)
        view = [u+(v-u)*t for u, v in zip(view, a["camera_end"])]
    cx, cy, zoom = view
    k = min(width, height*.8)*zoom/1000
    origin = (width*.5-cx*k, height*.4-cy*k)
    return origin, k


def viewport(size, a, p):
    """World-space left, top, right, safe bottom, full bottom."""
    w, h = size
    (x, y), k = projection(size, a, p)
    return tuple(round(v/k) for v in (-x, -y, w-x, .8*h-y, h-y))


def draw(f, p, a, *, foreground=False):
    """Draw over a trusted fixed plate only when supplied by the caller."""
    origin, k = projection(f.img.size, a, p)
    if not foreground:
        f.img.paste(a["bg"], (0, 0, *f.img.size))
    for layer in a["layers"]:
        _paint_layer(f.img, layer, p, origin, k)
    if not foreground:
        f.img.paste(ImageChops.add(f.img, _grain(f.img.size, f.st.theme), offset=-128))


def preview(spec: dict, size=(960, 540), p=.5, *, plate=None):
    """Small antialiased inspection frame. The caller adds any disclosure."""
    from va.sourcing.motion import STYLE, Frame

    if not isinstance(size, (list, tuple)) or len(size) != 2:
        raise ValueError("preview needs width and height")
    w, h = size
    if any(type(n) is not int or not 1 <= n <= 4096 for n in size) or w*h > 8388608:
        raise ValueError("preview dimensions exceed the supported canvas")
    p = _num(p, 0, 1)
    checked = prepare(spec)
    ss = 2 if w*h <= 2097152 else 1
    canvas = (w*ss, h*ss)
    base = plate.resize(canvas) if plate is not None else Image.new("RGB", canvas)
    frame = Frame(base, STYLE)
    draw(frame, p, checked, foreground=plate is not None)
    return frame.img.resize(size, Image.Resampling.LANCZOS) if ss > 1 else frame.img
