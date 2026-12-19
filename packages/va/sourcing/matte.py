"""Extract a sprite sheet photographed or drawn against a single key color."""
from __future__ import annotations

import numpy as np
from PIL import Image, ImageFilter


def _background(image):
    w, h = image.size
    margin = max(1, min(8, min(w, h)//100))
    borders = ((0, 0, w, margin), (0, h-margin, w, h), (0, 0, margin, h), (w-margin, 0, w, h))
    sides = [np.asarray(image.crop(box).convert("RGB"), dtype=np.int16).reshape(-1, 3)
             for box in borders]
    key = np.rint(np.median(np.concatenate(sides), axis=0)).astype(np.float32)
    # Test each side separately so a narrow side cannot be outvoted in a wide frame.
    noise = max(np.percentile(np.abs(side-key).max(axis=1), 99) for side in sides)
    if noise > 18:
        raise ValueError("素材表四边底色不一致，请留出纯色边距")
    return key, max(8, float(noise)+2)


def _remove_key(rgba, key, noise):
    delta = rgba[:, :, :3].astype(np.float32) - key
    distance = np.abs(delta).max(axis=2)
    t = np.clip((distance-noise)/32, 0, 1)
    alpha = t*t*(3-2*t)
    if distance.min() <= noise and distance.max() >= noise+32:
        # At antialiased boundaries C = key + alpha*(foreground - key).
        # Estimate the full contrast from nearby solid pixels. Limit this
        # correction to the key's immediate vicinity to preserve inner detail.
        contrast = Image.fromarray(distance.astype(np.uint8))
        low = np.asarray(contrast.filter(ImageFilter.MinFilter(5)))
        high = np.asarray(contrast.filter(ImageFilter.MaxFilter(5)))
        boundary = (low <= noise) & (high >= noise+32)
        np.minimum(alpha, distance/np.maximum(high, 1), out=alpha, where=boundary)

    # Undo the key's contribution before compositing over an unrelated backdrop.
    delta /= np.maximum(alpha, 1/255)[:, :, None]
    delta += key
    np.clip(delta, 0, 255, out=delta)
    result = np.empty_like(rgba)
    result[:, :, :3] = np.rint(delta)
    result[:, :, 3] = np.rint(rgba[:, :, 3]*alpha)
    result[result[:, :, 3] == 0, :3] = 0
    return result


def cutout(image: Image.Image) -> Image.Image:
    """Return a same-size RGBA sheet. The key must be absent from the subjects."""
    if (not isinstance(image, Image.Image) or min(image.size) < 4 or max(image.size) > 8192
            or image.width*image.height > 16_777_216):
        raise ValueError("素材表尺寸超出范围")
    w, h = image.size
    key, noise = _background(image)
    output = Image.new("RGBA", image.size)
    foreground = background = 0
    # Bound floating-point temporaries. Overlap by the radius of the edge filters.
    rows = 262144//w
    for top in range(0, h, rows):
        bottom = min(h, top+rows)
        y = max(0, top-2)
        strip = image.crop((0, y, w, min(h, bottom+2))).convert("RGBA")
        result = _remove_key(np.asarray(strip), key, noise)[top-y:bottom-y]
        foreground += np.count_nonzero(result[:, :, 3] >= 192)
        background += np.count_nonzero(result[:, :, 3] == 0)
        output.paste(Image.fromarray(result), (0, top))
    if foreground < max(4, w*h//5000):
        raise ValueError("素材表没有可分离的前景")
    if background < w*h//32:
        raise ValueError("素材表纯色背景面积不足")
    return output
