"""Code-drawn animations: template + params -> mp4.

The planner picks a template and fills its params; this module draws every
frame with PIL and pipes the frames to ffmpeg. Procedural artwork is
interpreted in a separate worker. Layout resolves against the canvas, reserving
the bottom quarter of the frame for captions.

  count_up     a number counting up to its value           2,400 km of coastline
  bar_compare  2-6 bars growing side by side                price of three phones
  path_trace   a curve drawn progressively (illustrative)   a ball's bounce, a migration route
  walkthrough  illustrative object manipulation         select, send, inspect, compare
  vignette     a wordless character performance         turn a page, notice something
  dialogue     conversation on a phone                  reply, then correct a message
  mechanism    a physical model of an abstract process   block, release, inspect, return
  flow         2-5 successive actions                      order -> pack -> ship
  timeline     2-6 dated events on an axis                  founded 1998 ... today
  dot_grid     N dots, K highlighted                        12 of 80 trains late
  pictogram    one illustrated object per observation        3 of 12 bottles
  image_focus  slow push-in on a picture, ring and label    reuse a photo, point at a detail
"""

from __future__ import annotations

import math
import re
import subprocess
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

from va.media.ffmpeg import which
from va.sourcing import artwork, dialogue, mechanism, pictogram, vignette, walkthrough
from va.media.text import font_path
from va.sourcing.typography import Color, Style, _display_font, _style, _surface, _wrap

STYLE = _style("cinema")
FPS = 25


# --------------------------------------------------------------------------
# easing and drawing helpers
# --------------------------------------------------------------------------

def clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def seg(p: float, a: float, b: float) -> float:
    """Progress of p through the window [a, b], 0..1."""
    return clamp((p - a) / (b - a)) if b > a else float(p >= a)


def ease(x: float) -> float:
    x = clamp(x)
    return 1 - (1 - x) ** 3


def ease_io(x: float) -> float:
    x = clamp(x)
    return x * x * (3 - 2 * x)


def mix(c: Color, bg: Color, a: float) -> Color:
    a = clamp(a)
    return tuple(int(round(bg[i] + (c[i] - bg[i]) * a)) for i in range(3))  # type: ignore[return-value]


@lru_cache(maxsize=64)
def _font(px: int, theme: str = "cinema", latin: bool = False) -> ImageFont.FreeTypeFont:
    if theme != "cinema":
        return _display_font(theme, latin, px)
    return ImageFont.truetype(font_path(), max(1, px))


class Frame:
    """The shorter side measures 1080 units, independent of aspect ratio."""

    def __init__(self, base: Image.Image, style: Style):
        self.img = base.copy()
        self.d = ImageDraw.Draw(self.img)
        self.k = min(base.size) / 1080
        self.w, self.h = base.width / self.k, base.height / self.k
        self.st = style

    def u(self, v: float) -> int:
        return int(round(v * self.k))

    def _c(self, color: Color, alpha: float) -> Color:
        return mix(color, self.st.bg_bottom, alpha)

    def width(self, s: str, size: float) -> float:
        return self.d.textlength(s, font=_font(self.u(size), self.st.theme, s.isascii())) / self.k

    def text(self, x, y, s, size, color, alpha=1.0, anchor="mm") -> None:
        if alpha > 0.01 and s:
            face = _font(self.u(size), self.st.theme, s.isascii())
            self.d.text((self.u(x), self.u(y)), s, font=face, fill=self._c(color, alpha), anchor=anchor)

    def line(self, pts, width, color, alpha=1.0) -> None:
        if alpha > 0.01 and len(pts) >= 2:
            self.d.line([(self.u(x), self.u(y)) for x, y in pts], fill=self._c(color, alpha),
                        width=max(1, self.u(width)), joint="curve")

    def dot(self, x, y, r, color, alpha=1.0) -> None:
        if alpha > 0.01 and r > 0:
            self.d.ellipse([self.u(x - r), self.u(y - r), self.u(x + r), self.u(y + r)], fill=self._c(color, alpha))

    def ring(self, x, y, r, width, color, alpha=1.0) -> None:
        if alpha > 0.01 and r > 0:
            self.d.ellipse([self.u(x - r), self.u(y - r), self.u(x + r), self.u(y + r)],
                           outline=self._c(color, alpha), width=max(1, self.u(width)))

    def box(self, x0, y0, x1, y1, radius, fill, outline=None, width=0, alpha=1.0) -> None:
        if alpha > 0.01 and x1 > x0 and y1 > y0:
            self.d.rounded_rectangle([self.u(x0), self.u(y0), self.u(x1), self.u(y1)], radius=self.u(radius),
                                     fill=self._c(fill, alpha),
                                     outline=self._c(outline, alpha) if outline else None,
                                     width=self.u(width) if outline else 0)

    def label(self, x, y, s, size, width, color, alpha=1., anchor="mm", rows=1, max_h=None):
        """Fit a variable-length label within its allotted row or column."""
        if not s or alpha <= .01:
            return
        lines, px = _fit_text(s, self.u(width), self.u(size), rows, self.u(max_h) if max_h else None, self.st.theme)
        size = px / self.k
        for i, line in enumerate(lines):
            yy = y + (i - (len(lines) - 1) / 2) * size * 1.27
            self.text(x, yy, line, size, color, alpha, anchor)

    def heading(self, p, text):
        portrait = self.h > self.w
        reveal = ease(seg(p, 0, .16))
        self.label(self.w * .5, self.h * .161 + 10 * (1 - reveal), text,
                   82 if portrait else 72, self.w * .84, self.st.ink,
                   .86 + .14 * reveal, rows=2, max_h=.128 * self.h)

    def chip(self, s: str) -> None:
        self.text(.05 * self.w, .07 * self.h, s, 28, self.st.mute, anchor="lm")


# Keep file names, identifiers and numbers together when a slightly smaller
# face would be enough. Wrapping a single very long word remains possible.
_WORD = re.compile(r"[A-Za-z0-9_]+(?:[./'-][A-Za-z0-9_]+)*(?:(?<=\d)[%％元吨秒分时天年月日克米次人倍个])?")


@lru_cache(maxsize=256)
def _fit_text(text, width, px, rows, max_h, theme="cinema"):
    # Measure actual glyph widths, not the number of characters.
    px = max(1, px)
    words = _WORD.findall(text) if rows > 1 else []
    fallback = None
    while px > 1:
        parts = _wrap(text, _font(px, theme, text.isascii()), width) if rows > 1 else [text]
        widest = max(_font(px, theme, part.isascii()).getlength(part) for part in parts)
        if len(parts) <= rows and widest <= width and (max_h is None or px * 1.27 * len(parts) <= max_h):
            if fallback and px < .64 * fallback[1]:
                return fallback
            if not words or len(parts) == 1 or _WORD.findall(" ".join(parts)) == words:
                return parts, px
            if not fallback:
                fallback = parts, px
        px = max(1, int(px * min(.94, width / max(1, widest))))
    if fallback:
        return fallback
    return _wrap(text, _font(1, theme, text.isascii()), width), 1


def _num(v) -> float:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    m = re.search(r"-?\d+(?:\.\d+)?", str(v or "").replace(",", "").replace("，", ""))
    if not m:
        raise ValueError(f"not a number: {v!r}")
    return float(m.group(0))


def _s(v, limit: int | None = 40) -> str:
    return " ".join(str(v if v is not None else "").split())[:limit]


# --------------------------------------------------------------------------
# templates: prepare(params) validates and fills defaults; draw(frame, p, params)
# --------------------------------------------------------------------------

def _prep_count(a: dict) -> dict:
    value = _num(a.get("value"))
    start = _num(a["start"]) if a.get("start") not in (None, "") else 0.0
    dec = str(a.get("decimals", ""))
    decimals = int(dec) if dec.isdigit() else len(f"{value:.3f}".rstrip("0").partition(".")[2])
    return {"value": value, "start": start, "decimals": min(decimals, 3), "unit": _s(a.get("unit"), 12),
            "label": _s(a.get("label")), "kicker": _s(a.get("kicker"), 24)}


def _draw_count(f: Frame, p: float, a: dict) -> None:
    st, w, h = f.st, f.w, f.h
    progress = ease_io(seg(p, 0, .43))
    value = a["value"] if progress == 1 else a["start"] + (a["value"] - a["start"]) * progress

    # Numeric annotations may state the final result. Don't pair them with a partial count.
    def caption_alpha(text):
        return ease(seg(p, .43, .55)) if re.search(r"\d", text) else .8 + .2 * ease(seg(p, 0, .17))

    f.label(w / 2, h * .262, a["kicker"], 48, .82 * w, st.mute, caption_alpha(a["kicker"]))
    fmt = f",.{a['decimals']}f"
    digits = max(f.width(format(v, fmt), 226) for v in (a["start"], a["value"]))
    suffix = f.width(a["unit"], 64)
    gap = 28 if suffix else 0
    scale = min(1., .78 * w / (digits + gap + suffix))
    x = (w + (digits - gap - suffix) * scale) / 2
    baseline = .46 * h + 70 * scale
    f.text(x, baseline, format(value, fmt), 226 * scale, st.ink, .75 + .25 * progress, anchor="rs")
    f.text(x + gap * scale, baseline, a["unit"], 64 * scale, st.accent, anchor="ls")
    f.label(w / 2, .636 * h, a["label"], 62, .82 * w, st.mute,
            caption_alpha(a["label"]), rows=2, max_h=.15 * h)


def _prep_bars(a: dict) -> dict:
    items = []
    for it in (a.get("items") or [])[:6]:
        if isinstance(it, dict):
            items.append({"label": _s(it.get("label"), 16), "value": _num(it.get("value")),
                          "highlight": bool(it.get("highlight"))})
    if len(items) < 2:
        raise ValueError("bar_compare needs 2-6 items")
    if any(i["value"] < 0 for i in items) or max(i["value"] for i in items) <= 0:
        raise ValueError("bar_compare values must be positive")
    return {"items": items, "unit": _s(a.get("unit"), 10), "title": _s(a.get("title"))}


def _draw_bars(f: Frame, p: float, a: dict) -> None:
    st, w, h, items = f.st, f.w, f.h, a["items"]
    f.heading(p, a["title"])
    n = len(items)
    top = max(i["value"] for i in items)
    row = min(.187 * h, .486 * h / n)
    width = min(.81 * w, 1430)
    x = (w - width) / 2
    any_hl = any(i["highlight"] for i in items)
    # A common scale at every instant keeps equal values equal even during the reveal.
    growth = .18 + .82 * ease_io(seg(p, 0, .45))
    size = min(75 if h > w else 67, .43 * row)
    # Avoid displaying binary arithmetic tails such as 0.30000000000000004.
    digits = [format(it["value"], ",.15g") for it in items]
    unit = a["unit"]
    # Keep the numerical column aligned and its hierarchy consistent across rows.
    gap = size * .16 if unit else 0
    unit_width = f.width(unit, size * .63)
    group = max(f.width(v, size * 1.23) for v in digits) + gap + unit_width
    scale = min(1., width * .46 / group)
    label_width = width * .94 - group * scale
    weight = min(32, row * .112)
    for i, it in enumerate(items):
        y = .476 * h + (i - (n - 1) / 2) * row
        color = st.accent if it["highlight"] or (not any_hl and it["value"] == top) else st.accent2
        show = .74 + .26 * ease(seg(p, i * .15 / n, .16 + i * .15 / n))
        baseline = y + .095 * size
        f.label(x, baseline, it["label"], size, label_width, st.ink, show, anchor="ls")
        f.text(x + width - (unit_width + gap) * scale, baseline, digits[i], size * 1.23 * scale,
               color, show, anchor="rs")
        f.text(x + width, baseline, unit, size * .63 * scale, color, show, anchor="rs")
        y += row * .206
        f.box(x, y, x + width, y + weight, weight * .16, mix(st.line, st.bg_top, .52))
        if it["value"]:
            length = width * it["value"] / top * growth
            f.box(x, y, x + length, y + weight, min(length, weight) * .16, color)


SHAPES: dict[str, tuple[Callable[[float], tuple[float, float]], tuple[float, float]]] = {
    # name: (t in 0..1 -> (x, y) roughly in -1..1, (x scale, y scale) in units)
    "figure8": (lambda t: (math.sin(2 * math.pi * t), 0.5 * math.sin(4 * math.pi * t)), (480, 480)),
    "loop": (lambda t: (math.cos(2 * math.pi * t), math.sin(2 * math.pi * t)), (300, 300)),
    "arc": (lambda t: (-math.cos(math.pi * t), 0.4 - 0.8 * math.sin(math.pi * t)), (520, 400)),
    "wave": (lambda t: (2 * t - 1, 0.35 * math.sin(4 * math.pi * t)), (640, 400)),
    "spiral": (lambda t: ((0.15 + 0.85 * t) * math.cos(6 * math.pi * t), (0.15 + 0.85 * t) * math.sin(6 * math.pi * t)),
               (340, 340)),
}


def _prep_path(a: dict) -> dict:
    shape = _s(a.get("shape") or "loop").lower()
    if shape not in SHAPES:
        raise ValueError(f"path_trace shape must be one of {sorted(SHAPES)}")
    return {"shape": shape, "label": _s(a.get("label")), "title": _s(a.get("title"))}


def _draw_path(f: Frame, p: float, a: dict) -> None:
    st, w, h = f.st, f.w, f.h
    f.heading(p, a["title"])
    fn, (sx, sy) = SHAPES[a["shape"]]
    scale = min(.37 * w / sx, (.20 if a["label"] else .235) * h / sy)
    cy = (.435 if a["label"] else .47) * h
    n = 260
    pts = [(w / 2 + sx * x * scale, cy + sy * y * scale) for x, y in (fn(i / n) for i in range(n + 1))]
    f.line(pts, 2, st.line, .7)
    q = ease_io(seg(p, .045, .89))
    hx, hy = fn(q)
    tip = (w / 2 + sx * hx * scale, cy + sy * hy * scale)
    f.line([*pts[:int(q * n) + 1], tip], 5, st.accent2)
    for r, al in ((29, .14), (18, .32), (10, 1.)):
        f.dot(*tip, r, st.accent, al)
    f.label(w / 2, .693 * h, a["label"], 42, .78 * w, st.mute, ease(seg(p, .32, .5)))


def _prep_flow(a: dict) -> dict:
    # Cutting off a step can drop a condition, a unit or part of a name.
    # Decide line breaks only after the font and canvas size are known.
    raw = a.get("steps")
    if not isinstance(raw, (list, tuple)):
        raise ValueError("flow needs a list of steps")
    steps = [step for x in raw if (step := _s(x, None))]
    if not 2 <= len(steps) <= 5:
        raise ValueError("flow needs 2-5 steps")
    title = _s(a.get("title"), None)
    if any(len(s) > 256 for s in [title, *steps]):
        raise ValueError("flow needs concise labels, not paragraphs")
    return {"steps": steps, "title": title}


def _sequence_heading(f: Frame, p: float, title: str) -> None:
    st, w, h = f.st, f.w, f.h
    headline, _, context = (s.strip() for s in title.partition("｜"))
    if headline and context and f.width(headline, 39) < .84 * w and f.width(context, 32) < .84 * w:
        # A qualifier (such as an illustrative-data disclosure) is a subtitle.
        # Let it take a separate line instead of dangling a divider at the edge.
        reveal = ease(seg(p, 0, .16))
        y = .16 * h + 10 * (1 - reveal)
        f.label(.5 * w, y - .024 * h, headline, 80, .84 * w, st.ink,
                .86 + .14 * reveal, max_h=.08 * h)
        f.label(.5 * w, y + .031 * h, context, 47, .84 * w, st.mute,
                .86 + .14 * reveal, max_h=.05 * h)
    else:
        f.heading(p, title)


def _draw_sequence(f: Frame, p: float, title: str, events: list[dict]) -> None:
    """A guided reading axis, reflowed top-to-bottom for narrow frames."""
    st, w, h = f.st, f.w, f.h
    _sequence_heading(f, p, title)
    n = len(events)
    dated = any(e["when"] for e in events)
    # Even on wide frames, use rows if a compact column would require
    # more than two lines of readable type.
    column_width = .87 * min(.82 * w / n, .32 * w)
    narrow = w < 1.36 * h
    vertical = narrow or (dated and n > 4) or any(
        f.width(e["what"], 48) > 2 * column_width for e in events)
    portrait = h > w
    if vertical:
        indent = 50 if portrait else 43
        date_size = 48 if portrait else 43
        date_width = min(.28 * w - indent, max(f.width(e["when"], date_size) for e in events))
        left = .081 * w if narrow else .18 * w
        x = left + date_width + indent if dated else .14 * w
        step = min(.507 * h / n, .196 * h)
        points = [(x, .47 * h + (i - (n - 1) / 2) * step) for i in range(n)]
    else:
        step = min(.82 * w / n, .32 * w)
        points = [(.5 * w + (i - (n - 1) / 2) * step, (.427 if dated else .39) * h) for i in range(n)]
    f.line(points, 3, st.line)
    # Two beats need less time to read than six. Keep the last one in view
    # long enough to read, even when playback cuts straight into the next shot.
    cursor = seg(p, 0, .245 + .057 * n) * (n - 1)
    radius = 15 if portrait else 11
    for i, ((x, y), event) in enumerate(zip(points, events)):
        reveal = 1. if i == 0 else ease(seg(cursor - i, -.37, 0))
        color = st.accent if i == n - 1 else st.accent2
        if i + 1 < n:
            nx, ny = points[i + 1]
            t = ease_io(cursor - i)
            f.line([(x, y), (x + t * (nx - x), y + t * (ny - y))], 5, st.accent2)
        f.dot(x, y, radius * (.64 + .36 * reveal), mix(color, st.line, reveal))
        pulse = max(0., 1 - abs(cursor - i) * 2.7) * (1 - ease(seg(p, .56, .68)))
        if pulse:
            f.ring(x, y, radius * (2.9 - pulse), 2.5, color, pulse)
        alpha = .51 + .49 * reveal
        ink = st.accent if i == n - 1 else st.ink
        if vertical:
            f.label(x - indent, y, event["when"], date_size, date_width,
                    color, alpha, anchor="rm", rows=2, max_h=step * .8)
            f.label(x + indent + 15 * (1 - reveal), y, event["what"],
                    (71 if n <= 3 else 61) if portrait else 58, .91 * w - x - indent, ink,
                    alpha, anchor="lm", rows=2, max_h=step * .83)
        else:
            f.label(x, y - 80, event["when"], 54, .9 * step, color, alpha)
            f.label(x, y + 119 + 12 * (1-reveal), event["what"], 61,
                    column_width, ink, alpha, rows=3, max_h=206)


def _draw_flow(f: Frame, p: float, a: dict) -> None:
    steps = a["steps"]
    # Give a recurring label/value structure its own aligned columns.
    # Keep ordinary phrases and timestamps untouched.
    parts = [re.fullmatch(r"([^：:]{1,10})(?:：|: )\s*(.+)", s) for s in steps]
    if all(parts):
        events = [{"when": m[1].strip(), "what": m[2]} for m in parts]
    else:
        events = [{"when": "", "what": s} for s in steps]
    _draw_sequence(f, p, a["title"], events)


def _prep_timeline(a: dict) -> dict:
    # Dropping the final event changes the meaning of the entire shot.
    raw = a.get("events")
    if not isinstance(raw, (list, tuple)) or not 2 <= len(raw) <= 6:
        raise ValueError("timeline needs 2-6 events")
    title = _s(a.get("title"), None)
    events = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("timeline events need a date or description")
        if any(isinstance(item.get(key), (bool, list, dict)) for key in ("when", "what")):
            raise ValueError("timeline labels must be text or numbers")
        event = {key: _s(item.get(key), None) for key in ("when", "what")}
        if not any(event.values()):
            raise ValueError("timeline events need a date or description")
        if max(map(len, (title, *event.values()))) > 128:
            raise ValueError("timeline needs concise labels")
        events.append(event)
    return {"events": events, "title": title}


def _timeline_copy(f, x, y, text, size, width, height, color, *, anchor="mm", alpha=1.):
    # A full-width divider marks two phrases. Set it as a line break when
    # stacking the phrases, keeping the divider off both ragged edges.
    parts = [part.strip() for part in text.split("｜")]
    if len(parts) == 2 and all(parts) and (anchor == "mm" or f.width(text, size) > width):
        size = min(size, height / 2.6)
        for i, part in enumerate(parts):
            f.label(x, y + (i - .5) * height * .49, part, size, width, color, alpha,
                    anchor=anchor, max_h=height * .47)
    else:
        f.label(x, y, text, size, width, color, alpha, anchor=anchor,
                rows=1 if len(parts) > 1 else 2, max_h=height)


def _clock_hands(when, time):
    """Settle at the printed time for a clock reading, if one is given."""
    stamp = re.fullmatch(r"([01]?\d|2[0-3])[:：]([0-5]\d)", when)
    end = int(stamp[1]) * 60 + int(stamp[2]) if stamp else 10 * 60 + 9
    minutes = end - (1-time) * 54
    return [(minutes * math.tau / period - math.pi/2, length) for period, length in ((720, .44), (60, .63))]


def _turn_sheet(f, x, y, width, height, last, time, flip):
    """A page turns on two rings. The last date stays visible for the hold."""
    ink, paper, band, shade, type_ink = {
        "studio": ((22, 18, 64), (255, 250, 225), (255, 187, 45), (235, 172, 55), (22, 18, 64)),
        "paper": ((34, 24, 51), (255, 254, 250), (212, 56, 33), (244, 153, 91), (255, 250, 231)),
        "cinema": ((12, 28, 41), (251, 241, 212), (119, 222, 201), (251, 138, 98), (12, 28, 41)),
    }[f.st.theme]
    left, top = x - width / 2, y - height / 2
    right, bottom = left + width, top + height
    r = height * .055
    edge = max(4., height * .012)
    f.box(left + .8*r, top + r, right + .8*r, bottom + 1.1*r, r, ink)
    for shift, color in ((.66*r, shade), (0, paper)):
        f.box(left + shift, top + shift, right + shift, bottom + shift, r, color, outline=ink, width=edge)
    when, what = last["when"], last["what"]
    if not what:
        when, what = "", when
    split = top + height * (.35 if when else .146)
    f.box(left, top, right, split, r, band, outline=ink, width=edge)
    f.box(left + edge, split - 2*r, right - edge, split - edge, 0, band)
    if flip > 0:
        f.label(x, top + height * .20, when, min(85, .188 * height), .88 * width,
                type_ink, max_h=.234 * height)
        _timeline_copy(f, x, (split + bottom) / 2, what, min(114, height * .212),
                       .87 * width, height * .51, ink)
    if flip < 1:
        # The unnumbered face is a motion cue. Lift the cover to reveal
        # the event from bottom to top, with a curled edge at the fold.
        depth = math.cos(math.pi * .5 * flip)
        end = top + height * depth
        fold = .088 * height * math.sin(math.pi * flip)
        if end > top + 2*edge:
            f.box(left, top, right, end, r*depth, paper, outline=ink, width=edge)
            if fold > 2*edge:
                f.box(left, end - fold, right, end, .29*fold, shade, outline=ink, width=edge)
            cy = top + height * .53 * depth
            radius = .337 * height * depth
            if radius > edge:
                f.dot(x + r*.32, cy + r*.32, radius, ink)
                f.dot(x, cy, radius, band)
                f.ring(x, cy, radius, edge, ink)
                f.dot(x, cy, .82*radius, paper)
                f.ring(x, cy, .82*radius, edge*.66, ink)
                for i in range(12):
                    a = i * math.pi / 6
                    f.dot(x + .69*radius*math.cos(a), cy + .69*radius*math.sin(a),
                          radius * (.045 if i % 3 == 0 else .025), ink)
                for angle, length in _clock_hands(last["when"], time):
                    f.line([(x, cy), (x + radius*length*math.cos(angle), cy + radius*length*math.sin(angle))],
                           radius*.091, ink)
                f.dot(x, cy, radius*.092, ink)
    for at in (left + width * .15, right - width * .15):
        f.dot(at, top + r, .66*r, ink)
        f.box(at - .37*r, top - 1.15*r, at + .37*r, top + r, .34*r, paper, outline=ink, width=edge*.72)


def _draw_timeline(f: Frame, p: float, a: dict) -> None:
    st, w, h = f.st, f.w, f.h
    title, events = a["title"], a["events"]
    note = re.fullmatch(r"(?:(?:虚构|教学|界面|模拟|数据|情景|场景)*(?:演示|示例|示意|例子)[·｜ ]*)+", title)
    n = len(events) - 1
    wide = w > h * 1.28 or (n >= 3 and w > h * .78)
    start = .213 if title and not note else .17 if title else .126
    if wide:
        width, height = .405*w, min(.438*h, .359*w)
        cx, cy = .707*w, .441*h
        x, right, end = .089*w, .451*w, .71
    else:
        height = min(.307*h, .59*w) * (1 - max(0, n-2) * .097)
        width = min(.78*w, height * 2.36)
        cx, cy = .5*w, .698*h - height*.5
        x, right, end = cx - width / 2 + 8, .916*w, .657 - height/h
    if title:
        if note:
            f.label(x, .129*h, title, 39, right-x, st.mute, anchor="lm", max_h=.055*h)
        else:
            _timeline_copy(f, x, .154*h, title, 72, right-x,
                           .095*h, st.ink, anchor="lm")
    pitch = min((end-start)*h/n, .146*h)
    origin = (start+end)*.5*h - (n-1)*pitch*.5
    indent = min(.04*w, 46)
    size = min(.55*pitch, 64 if wide else 69)
    date = min(size*.89, 55)
    col = min((right-x)*.37, max(f.width(e["when"], date) for e in events[:-1]))
    finish = .282 + n * .041
    cursor = seg(p, 0, finish) * n
    radius = min(pitch*.131, 16)
    for i, event in enumerate(events[:-1]):
        reveal = 1 if not i else ease(seg(cursor - i, -.53, .08))
        y = origin + i*pitch
        if i:
            f.line([(x, y-pitch + radius), (x, y)], 5, st.line)
            f.line([(x, y-pitch + radius), (x, y-pitch + radius + (pitch - radius)*ease_io(cursor-i+1))],
                   5, st.accent2)
        f.dot(x, y, radius, mix(st.accent2, st.line, reveal))
        f.dot(x, y, radius * .52, st.bg_bottom)
        alpha = .32 + .68*reveal
        f.label(x + indent, y, event["when"], date, col, st.accent2, alpha,
                anchor="lm", rows=2, max_h=.794*pitch)
        tx = x + indent + (col + indent if col else 0)
        _timeline_copy(f, tx, y, event["what"], size, right-tx, .845*pitch,
                       st.ink, anchor="lm", alpha=alpha)
    flip = ease_io(seg(p, finish, finish + .206))
    _turn_sheet(f, cx, cy, width, height, events[-1], cursor/n, flip)


def _prep_grid(a: dict) -> dict:
    def count(field: str) -> int:
        # Counts can arrive as JSON numbers or plain numeric strings. Do not
        # take the first number from a range, fraction or percentage.
        value = a.get(field)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        if isinstance(value, float) and value.is_integer():
            return int(value)
        if isinstance(value, str) and re.fullmatch(r"[+-]?\d+(?:\.0+)?", value.strip()):
            return int(value.strip().partition(".")[0])
        raise ValueError(f"dot_grid {field} must be an integer count")

    total, highlight = count("total"), count("highlight")
    if not 1 <= total <= 600:
        raise ValueError("dot_grid total must be 1-600")
    if not 0 <= highlight <= total:
        raise ValueError("dot_grid highlight must be between 0 and total")
    return {"total": total, "highlight": highlight, "label": _s(a.get("label")), "title": _s(a.get("title"))}


def _share_text(hi: int, n: int) -> str:
    """Use the exact ratio and avoid binary rounding at decimal half-points."""
    hundredths, remainder = divmod(hi * 10_000, n)
    if not remainder:
        return f"{hundredths / 100:.2f}".rstrip("0").rstrip(".") + "%"
    tenths = (hi * 2_000 + n) // (2 * n)
    return "约 " + f"{tenths / 10:.1f}".removesuffix(".0") + "%"


@lru_cache(maxsize=64)
def _grid_columns(n: int, width: float, height: float) -> int:
    """Prefer complete, countable rows over a sparse last row."""
    def score(cols):
        rows = math.ceil(n / cols)
        cell = min(width / cols, height / rows)
        blanks = (rows * cols - n) / cols
        return cell * (1 - .25 * blanks)
    return max(range(1, n + 1), key=score)


def _draw_grid(f: Frame, p: float, a: dict) -> None:
    st, w, h = f.st, f.w, f.h
    n, hi = a["total"], a["highlight"]
    f.heading(p, a["title"])
    wide = w > 1.36 * h
    width, height = (.445 * w, .451 * h) if wide else (.78 * w, .306 * h)
    cx, cy = (.30 * w, .475 * h) if wide else (.5 * w, .381 * h)
    cols = _grid_columns(n, width, height)
    rows = math.ceil(n / cols)
    cell = min(width / cols, height / rows, 210)
    gx, gy = cx - (cols - 1) * cell / 2, cy - (rows - 1) * cell / 2
    # Never animate the observation itself. All highlighted items are visible
    # from frame 1, and an accent wave guides the eye across that fixed set.
    wave = seg(p, 0, .47)
    neutral = mix(st.mute, st.line, .32)
    for i in range(n):
        row, col = divmod(i, cols)
        phase = .68 * row / rows + .32 * col / cols
        sweep = ease_io(seg(wave, phase * .72, phase * .72 + .28))
        pulse = 4 * sweep * (1 - sweep)
        x, y = gx + col * cell, gy + row * cell
        f.dot(x, y, cell * (.335 + .055 * pulse), st.accent if i < hi else neutral)
    share = _share_text(hi, n)
    fraction = f"{hi} / {n}"
    if wide:
        f.label(.74 * w, .391 * h, share, 168, .35 * w, st.accent, max_h=h * .195)
        f.label(.74 * w, .525 * h, fraction, 68, .33 * w, st.ink)
        f.label(.74 * w, .635 * h, a["label"], 49, .34 * w, st.mute, rows=2, max_h=.133 * h)
    else:
        y = .608 * h
        f.label(.306 * w, y, share, 122, .42 * w, st.accent, max_h=.119 * h)
        f.line([(.56*w, y - .026*h), (.56*w, y + .026*h)], 2.5, st.line)
        f.label(.734 * w, y, fraction, 72, .30 * w, st.ink)
        f.label(.50 * w, .693 * h, a["label"], 51, .81 * w, st.mute, rows=2, max_h=.084 * h)


def _prep_focus(a: dict) -> dict:
    path = Path(str(a.get("image") or ""))
    if not path.is_file():
        raise ValueError(f"image_focus needs an existing image file, got {str(path)!r}")
    focus = a.get("focus")
    fx, fy = (float(focus[0]), float(focus[1])) if isinstance(focus, (list, tuple)) and len(focus) >= 2 else (0.5, 0.5)
    return {"image": str(path), "focus": (clamp(fx), clamp(fy)), "label": _s(a.get("label")),
            "ring": bool(a.get("ring", True))}


@lru_cache(maxsize=2)
def _photo(path: str, mtime_ns: int) -> Image.Image:
    """Decode once, without enlarging an entire panorama to the output height."""
    with Image.open(path) as im:
        return ImageOps.exif_transpose(im).convert("RGB")


def _draw_focus(f: Frame, p: float, a: dict) -> None:
    st = f.st
    cw, ch = f.img.size
    src = _photo(a["image"], Path(a["image"]).stat().st_mtime_ns)
    sw, sh = src.size
    z = 1.0 + 0.22 * ease_io(p)
    scale = min(sw / cw, sh / ch) / z
    w, h = min(sw, cw * scale), min(sh, ch * scale)
    fx, fy = a["focus"]
    t = ease_io(p)
    cx, cy = (0.5 + (fx - 0.5) * t) * sw, (0.5 + (fy - 0.5) * t) * sh
    x0, y0 = clamp(cx - w / 2, 0, sw - w), clamp(cy - h / 2, 0, sh - h)
    f.img.paste(src.resize((cw, ch), Image.Resampling.BICUBIC, box=(x0, y0, x0 + w, y0 + h)))
    ox, oy = (fx * sw - x0) / w * f.w, (fy * sh - y0) / h * f.h
    if not (0 <= ox <= f.w and 0 <= oy <= f.h):
        return
    if a["ring"]:
        if st.theme != "cinema":
            f.ring(ox, oy, 112, 10, st.box, ease(seg(p, 0.35, 0.5)))
        f.ring(ox, oy, 110, 6, st.accent, ease(seg(p, 0.35, 0.5)))
    if a["label"]:
        al = ease(seg(p, 0.45, 0.6))
        ly = clamp(oy + 170 if oy < .47 * f.h else oy - 170, .14 * f.h, .684 * f.h)
        tw = min(.8 * f.w, f.width(a["label"], 40) + 40)
        ox = clamp(ox, .065 * f.w + tw / 2, .935 * f.w - tw / 2)
        f.box(ox - tw / 2, ly - 34, ox + tw / 2, ly + 34, 10, st.box, alpha=al)
        f.label(ox, ly, a["label"], 40, tw - 40, st.ink, al)


@dataclass(frozen=True)
class Template:
    prepare: Callable[[dict], dict]
    draw: Callable[[Frame, float, dict], None]
    illustrative: bool  # mechanism diagrams get a "示意" chip
    drift: bool         # global slow camera drift (image_focus moves on its own)
    doc: str            # one line for the planner prompt


def _prepare_illustration(params: dict) -> dict:
    if "program" in params:
        from va.sourcing.paint_process import prepare
        return prepare(params)
    return artwork.prepare(params)


def _draw_illustration(frame: Frame, t: float, params: dict) -> None:
    if "program" in params:
        from va.sourcing.paint_process import still
        frame.img.paste(still(params, frame.img.size, t))
    else:
        artwork.draw(frame, t, params)


TEMPLATES: dict[str, Template] = {
    "count_up": Template(_prep_count, _draw_count, False, True,
                         "{value, start?, unit?, label?, kicker?}：一个数字增长到目标值（距离、重量、价格、人数）"),
    "bar_compare": Template(_prep_bars, _draw_bars, False, True,
                            "{items:[{label, value, highlight?}], unit?, title?}：2-6 项数值对比（价格、速度、销量）"),
    "path_trace": Template(_prep_path, _draw_path, True, True,
                           "{shape: figure8|loop|arc|wave|spiral, label?, title?}：只用于观众需要看懂的物体运动轨迹，说明对象和轨迹含义。不能用曲线代替实景或气氛空镜"),
    "illustration": Template(_prepare_illustration, _draw_illustration, True, False, "原创分层插画"),
    "vignette": Template(vignette.prepare, vignette.draw, True, False, vignette.DOC),
    "dialogue": Template(dialogue.prepare, dialogue.draw, True, False, dialogue.DOC),
    "mechanism": Template(mechanism.prepare, mechanism.draw, True, False, mechanism.DOC),
    "walkthrough": Template(walkthrough.prepare, walkthrough.draw, True, False, walkthrough.DOC),
    "pictogram": Template(pictogram.prepare, pictogram.draw, False, True, pictogram.DOC),
    "flow": Template(_prep_flow, _draw_flow, False, True,
                     "{steps:[...], title?}：仅用于需要比较的 2-5 个步骤或因果关系，不能替代情境、自然空镜或无关过渡"),
    "timeline": Template(_prep_timeline, _draw_timeline, False, True,
                         "{events:[{when, what}], title?}：2-6 个时间点（公司历史、事件经过）"),
    "dot_grid": Template(_prep_grid, _draw_grid, False, True,
                         "{total, highlight, label?, title?}：占比（80 趟列车里 12 趟晚点）"),
    "image_focus": Template(_prep_focus, _draw_focus, False, False,
                            "{asset, focus?:[x,y], label?}：在一张用户图片上缓慢推近并圈出重点（focus 是 0-1 的位置）"),
}


# Do not seed stories with the canned subjects, settings or props from the
# renderer catalog. Those belong to the shot director after the story exists.
STORY_CAPABILITIES = (
    "按观众要看清的细节选择来源。连续表演、真实质感和复杂动作需要合适的视频。"
    "内置动画能做简单操作示意、数值对照和无字插画。需要时可逐帧计算轮廓、位置、形变、光影与投影，"
    "无法精确排字或表演复杂动作。示意不能冒充实录。不要把现成模板当剧情。"
)


def catalog(*, planning: bool = False) -> str:
    from va.agent.illustration import DOC

    entries = [f"       {name} {t.doc}" for name, t in TEMPLATES.items() if name != "illustration"]
    if planning:
        entries.insert(0, f"       illustration {DOC}")
    return "\n".join(entries)


def model_params(spec: dict) -> dict:
    """Decode unambiguous model values before applying the strict template contract."""
    raw = spec.get("params")
    params = dict(raw) if isinstance(raw, dict) else {}
    if spec.get("template") == "walkthrough":
        # Some tool providers serialize even a zero index as a JSON string.
        # Keep names, fractions and out-of-range selections subject to validation.
        focus = params.get("focus")
        if isinstance(focus, str) and re.fullmatch(r"[0-9]", focus.strip()):
            params["focus"] = int(focus)
    return params


def check(spec: dict, image_assets: set[str] | None = None) -> str:
    """Validate a plan's animation spec without rendering. Returns the template name.

    image_focus names a user asset id at plan time; the file is resolved later."""
    template = _s(spec.get("template"))
    if template not in TEMPLATES:
        raise ValueError(f"unknown animation template {template!r}")
    params = spec.get("params") if isinstance(spec.get("params"), dict) else {}
    if template == "image_focus":
        if image_assets is not None and str(params.get("asset")) not in image_assets:
            raise ValueError(f"image_focus asset {params.get('asset')!r} is not a user image")
    else:
        TEMPLATES[template].prepare(dict(params))
    return template


def normalize(spec: dict) -> tuple[str, dict]:
    template = check(spec)
    raw = spec.get("params") if isinstance(spec.get("params"), dict) else {}
    params = TEMPLATES[template].prepare(dict(raw))
    params["illustrative"] = bool(spec.get("illustrative", raw.get("illustrative", TEMPLATES[template].illustrative)))
    if template in ("walkthrough", "mechanism", "vignette", "dialogue", "illustration"):
        params["illustrative"] = True
    # Only the production brief can declare an original text-free work.
    # A model-supplied illustrative=False cannot disable disclosure.
    if template == "illustration" and spec.get("_wordless_art") is True:
        params["illustrative"] = False
    return template, params


# --------------------------------------------------------------------------
# rendering
# --------------------------------------------------------------------------

@lru_cache(maxsize=4)
def _background(w: int, h: int, style: Style) -> Image.Image:
    if style.theme != "cinema":
        return _surface((w, h), style)
    y, x = np.ogrid[-1:1:160j, -1:1:160j]
    light = np.exp(-1.7 * (x + .18) ** 2 - 1.9 * (y + .24) ** 2)
    grad = Image.fromarray((light * 255).astype("uint8")).resize((w, h))
    return Image.composite(Image.new("RGB", (w, h), style.bg_top), Image.new("RGB", (w, h), style.bg_bottom), grad)


def frame_count(seconds: float, fps: int = FPS) -> int:
    return max(2, round(seconds * fps))


def _program_clip(params, out, seconds, size, fps, supersample, style, plate):
    from va.sourcing.cards import chip_image
    from va.sourcing.paint_process import frames

    w, h = size
    count = frame_count(seconds, fps)
    if count > 3000:
        raise ValueError("单个程序镜头超过 3000 帧，请分镜。")
    if plate is not None and plate.size != size:
        raise ValueError("底图与输出画幅不一致。")
    chip = chip_image("AI 生成", size) if plate is not None else None
    sampling = min(supersample, 2) if w*h <= 2_250_000 else 1
    raster = w*sampling, h*sampling
    times = [i/(count-1) for i in range(count)]
    out.parent.mkdir(parents=True, exist_ok=True)
    # A late failed invariant cannot publish a truncated take or destroy a prior render.
    with tempfile.TemporaryDirectory(dir=out.parent) as folder, tempfile.TemporaryFile() as log:
        temp = Path(folder) / "take.mp4"
        with frames(params, raster, times, plate=plate) as stream, subprocess.Popen(
                [which("ffmpeg"), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                 "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-c:v", "libx264", "-preset",
                 "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(temp)],
                stdin=subprocess.PIPE, stderr=log) as encoder:
            for image, _ in stream:
                if raster != size:
                    image = image.resize(size, Image.Resampling.LANCZOS)
                if chip is not None:
                    image.paste(chip, (0, 0), chip)
                elif params["illustrative"]:
                    frame = Frame(image, style)
                    frame.chip("示意")
                    image = frame.img
                encoder.stdin.write(image.tobytes())
        if encoder.returncode:
            log.seek(0)
            raise RuntimeError(f"animation encode failed: {log.read().decode('utf-8', 'ignore')[-300:]}")
        temp.replace(out)
    return out


def render(spec: dict, out: Path, seconds: float, size: tuple[int, int] = (1920, 1080), fps: int = FPS,
           supersample: int = 2, style: Style = STYLE, *, generated_plate: Image.Image | None = None) -> Path:
    template, params = normalize(spec)
    if style is STYLE:
        style = _style(spec.get("theme"))
    if template == "illustration" and "program" in params:
        try:
            return _program_clip(params, out, seconds, size, fps, supersample, style, generated_plate)
        except ValueError as exc:
            if supersample <= 1 or size[0]*size[1] > 2_250_000 or "canvas pixel budget exceeded" not in str(exc):
                raise
            # Large gradient fills can hit the absolute work cap at 4x area.
            # Keep the same output resolution, frame times and checks.
            return _program_clip(params, out, seconds, size, fps, 1, style, generated_plate)
    tpl = TEMPLATES[template]
    w, h = size
    cw, ch = w * supersample, h * supersample
    if generated_plate is not None:
        from va.sourcing.cards import chip_image

        if (template != "illustration" or generated_plate.size != size or "camera_end" in params
                or params.get("camera", [500, 500, 1]) != [500, 500, 1]):
            raise ValueError("生成底图只支持同画幅固定机位的插画前景")
        base = generated_plate.resize((cw, ch))
        chip = chip_image("AI 生成", size)
    else:
        base = _background(cw, ch, style)
    n = frame_count(seconds, fps)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile() as log:
        proc = subprocess.Popen(
            [which("ffmpeg"), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}",
             "-r", str(fps), "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
             "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)],
            stdin=subprocess.PIPE, stderr=log)
        try:
            for i in range(n):
                p = i / (n - 1)
                if template in {"count_up", "bar_compare", "dot_grid", "pictogram", "timeline"}:
                    # On a long narration hold the finished result instead of
                    # spending most of the shot drawing it.
                    p = min(1., max(p, i / (fps * 3.2)))
                if template == "flow":
                    # The reading axis reaches its last stop at this phase.
                    # Spread the steps over the take, with a short final hold.
                    end = .245 + .057 * len(params["steps"])
                    hold = min(.36, 1.1 / max(seconds, .01))
                    p = end * seg(p, 0, 1 - hold) + (1 - end) * seg(p, 1 - hold, 1)
                if template == "timeline" and spec.get("answer_first"):
                    p = min(1., max(p, i / (fps * 1.2)))
                if template == "pictogram" and "reveal_at" in params:
                    # Keep the conventional reading hold for hand-set cues.
                    # Never pull a recorded answer forward through a pause.
                    length = (n - 1) / fps
                    at = (min(spec["voice_reveal_s"], length) if "voice_reveal_s" in spec
                          else min(params["reveal_at"], length * .72))
                    params["_reveal_progress"] = seg(i / fps, at, min(length, at + min(.4, length * .22)))
                frame = Frame(base, style)
                if generated_plate is not None:
                    artwork.draw(frame, p, params, foreground=True)
                    composite = frame.img.resize(size, Image.Resampling.BILINEAR)
                    composite.paste(chip, (0, 0), chip)
                    proc.stdin.write(composite.tobytes())
                    continue
                tpl.draw(frame, p, params)
                if params.get("illustrative") and template != "mechanism":
                    frame.chip(walkthrough.disclosure(params) if template == "walkthrough" else "示意")
                # Keep a slow continuous approach on long charts. Separate this
                # camera clock from the early data reveal and the reading hold.
                if tpl.drift and seconds > 3.2:
                    t = i / (n - 1)
                    z = 1.0 + min(.042, seconds * .006) * (.72 * t + .28 * ease_io(t))
                else:
                    z = 1.0 + 0.018 * ease_io(seg(p, 0, .72)) if tpl.drift else 1.0
                bw, bh = cw / z, ch / z
                box = ((cw - bw) / 2, (ch - bh) / 2, (cw + bw) / 2, (ch + bh) / 2)
                proc.stdin.write(frame.img.resize((w, h), Image.BILINEAR, box=box).tobytes())
        finally:
            proc.stdin.close()
            code = proc.wait()
        if code != 0:
            log.seek(0)
            raise RuntimeError(f"animation encode failed: {log.read().decode('utf-8', 'ignore')[-300:]}")
    return out
