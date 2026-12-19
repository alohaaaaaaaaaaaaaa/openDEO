"""Bake bounded, world-space alignment instructions into ordinary artwork poses."""
from __future__ import annotations

import math
from functools import lru_cache

import numpy as np

from va.sourcing import artwork

_FIELDS = {"layers", "anchor", "target", "to", "axis", "start", "end", "approach", "release", "offset"}


def _pair(value, lo, hi):
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError("alignment needs a coordinate pair")
    return tuple(artwork._num(x, lo, hi) for x in value)


def _anchor(layer, uv):
    """Use the same flattened contours and pivot as the renderer, before camera motion.

    A rotated box around a curved shape can considerably overestimate its
    size. Transform the vertices first. Strokes have flat ends and round joins.
    """
    points = []
    for raw in layer["shapes"]:
        shape = artwork._bake(*raw)
        if not shape.width:
            for contour in shape.contours:
                points.extend(contour)
            continue
        radius = shape.width / 2
        for contour in shape.contours:
            for (x, y), (u, v) in zip(contour, contour[1:]):
                length = math.hypot(u-x, v-y)
                if length:
                    dx, dy = (y-v)*radius/length, (u-x)*radius/length
                    points.extend(((x-dx, y-dy), (x+dx, y+dy), (u-dx, v-dy), (u+dx, v+dy)))
            for x, y in contour[1:-1]:
                points.extend((x+radius*u, y+radius*v) for u, v in artwork._ring(32))
    if not points:
        raise ValueError("cannot align an empty contour")
    xs, ys = np.asarray(points, dtype=float).T

    @lru_cache(maxsize=256)
    def at(t):
        # A hidden pose must still follow its parent. A collapsed axis has
        # the limit of its transformed contour at the pivot.
        pose = list(artwork._pose(layer["keys"], t))
        pose[-1] = 1
        pose[3] = max(pose[3], 1e-15)
        pose[-2] = max(pose[-2], 1e-15)
        visible = {**layer, "keys": [[0, *pose]]}
        _, _, (a, b, c, d, x, y), _ = artwork._placement(visible, 0, (0, 0), 1)
        px, py = xs*a + ys*c, xs*b + ys*d
        return (x + float(px.min()*(1-uv[0]) + px.max()*uv[0]),
                y + float(py.min()*(1-uv[1]) + py.max()*uv[1]))

    return at


def _depend(graph, children, parent):
    """Remember the transitive dependencies of every moved layer."""
    deps = graph[parent] | {parent}
    if deps.intersection(children):
        raise ValueError("cyclic layer alignment")
    for name, parents in graph.items():
        if name in children or parents.intersection(children):
            parents.update(deps)


def _apply(layers, item, graph):
    if not isinstance(item, dict) or item.keys() - _FIELDS:
        raise ValueError("invalid alignment fields")
    names = item.get("layers")
    if (not isinstance(names, list) or not 1 <= len(names) <= len(layers)
            or any(not isinstance(n, str) or n not in layers for n in names) or len(set(names)) != len(names)):
        raise ValueError("alignment needs distinct existing layers")
    axis = item.get("axis", "xy")
    if axis not in ("xy", "x", "y"):
        raise ValueError("alignment axis must be xy, x or y")
    start = artwork._num(item.get("start", 0), 0, 1)
    end = artwork._num(item.get("end", 1), start, 1)
    approach = artwork._num(item.get("approach", 0), 0, start)
    release = artwork._num(item.get("release", 1), end, 1)
    offset = _pair(item.get("offset", [0, 0]), -2200, 2200)
    source = _anchor(layers[names[0]], _pair(item.get("anchor"), 0, 1))
    target = item.get("target")
    times = {approach, start, end, release}
    if isinstance(target, str):
        if target not in layers:
            raise ValueError("unknown alignment target")
        _depend(graph, names, target)
        dest = _anchor(layers[target], _pair(item.get("to"), 0, 1))
        times.update(k[0] for k in layers[target]["keys"] if start < k[0] < end)
    else:
        if "to" in item:
            raise ValueError("a fixed alignment point takes no target anchor")
        xy = _pair(target, -1600, 2600)

        def dest(t):
            return xy

    if len(names) > 1:
        _depend(graph, names[1:], names[0])

    @lru_cache(maxsize=512)
    def correction(t):
        # Ease the offset at the contact boundary so the original trajectory
        # still plays in the approach and release intervals.
        if t < start:
            weight = (t-approach)/(start-approach) if t > approach else 0
            t = start
        elif t > end:
            weight = (release-t)/(release-end) if t < release else 0
            t = end
        else:
            weight = 1
        weight = weight*weight*(3-2*weight)
        a, b = source(t), dest(t)
        return tuple((b[i]+offset[i]-a[i])*weight if k in axis else 0 for i, k in enumerate("xy"))

    # A zero-duration ramp inside a take is an explicit step, not a request
    # to interpolate the offset from the previous authored key.
    if approach == start > 0:
        times.add(math.nextafter(start, 0))
    if release == end < 1:
        times.add(math.nextafter(end, 1))
    tracks = {name: layers[name]["keys"] for name in names}
    for track in tracks.values():
        times.update(k[0] for k in track if approach < k[0] < release)
    if any(len(times | {k[0] for k in track}) > 24 for track in tracks.values()):
        raise ValueError("alignment exceeds the 24-pose budget")

    def bake(track):
        def pose(t):
            x, y, *rest = artwork._pose(track, t)
            dx, dy = correction(t)
            return [t, x+dx, y+dy, *rest]

        # Never delete authored poses, including those outside the contact.
        result = {k[0]: k for k in track}
        result.update((t, pose(t)) for t in times)
        return [result[t] for t in sorted(result)]

    # The contact point can sweep through a full revolution and return to
    # its starting height at the midpoint. Probe quarter points as well.
    angular = [layers[names[0]]["keys"]]
    if isinstance(target, str):
        angular.append(layers[target]["keys"])

    # Rotating contours, changing scale and Hermite easing can move the
    # extremum between existing keys. Refine the worst interval first.
    while True:
        baked = {name: bake(track) for name, track in tracks.items()}
        if max(map(len, baked.values())) >= 24:
            break
        worst = 1.0
        split = None
        ordered = sorted(times)
        for left, right in zip(ordered, ordered[1:]):
            if right-left < 1e-6:
                continue
            turning = any(abs(artwork._pose(k, right)[2]-artwork._pose(k, left)[2]) > 30 for k in angular)
            for f in ((.25, .5, .75) if turning else (.5,)):
                t = left+f*(right-left)
                delta = correction(t)
                for name, track in tracks.items():
                    old, new = artwork._pose(track, t), artwork._pose(baked[name], t)
                    error = max(abs(new[i]-old[i]-delta[i]) for i in (0, 1))
                    if error > worst:
                        split, worst = t, error
        if split is None:
            break
        times.add(split)
    for name, track in baked.items():
        layers[name]["keys"] = artwork._keys(track)


def align(params: dict, bindings: list) -> dict:
    """Apply bindings in order to a new, validated take. No runtime constraints remain.

    Each binding aligns one layer's relative bounds anchor with an absolute
    point or a named layer's relative anchor. Additional layers in the same
    list receive exactly the same translation at each sampled pose.
    """
    if not isinstance(bindings, list) or len(bindings) > 24:
        raise ValueError("expected at most 24 layer bindings")
    result = artwork.prepare(params)
    layers = {layer["id"]: layer for layer in result["layers"]}
    graph = {name: set() for name in layers}
    for item in bindings:
        try:
            _apply(layers, item, graph)
        except ArithmeticError as exc:
            raise ValueError("unstable pose interval in alignment") from exc
    return artwork.prepare(result)
