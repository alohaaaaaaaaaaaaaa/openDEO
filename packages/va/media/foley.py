"""Short, explicitly synthetic gestures for illustrated and generated scenes."""
from __future__ import annotations

from pathlib import Path
from zlib import crc32

import numpy as np

from va.core.models import AssetMeta
from va.media.score import RATE, TAU, _frames, _write

# One recording window per gesture, including the sound of the room dying away.
_CUES = {
    "click": ("按键", .24),
    "knock": ("轻敲", .48),
    "clink": ("器皿碰撞", 1.05),
    "brush": ("擦拭", .92),
    "paper": ("翻纸", .71),
    "steps": ("脚步", 1.47),
    "pour": ("倾倒", 2.1),
}
KINDS = tuple(_CUES)


def _texture(rng, n: int, width: int) -> np.ndarray:
    """Band-limited friction, with no DC component or ultrasonic hiss."""
    pad = 4 * width
    raw = rng.normal(size=n + 2 * pad)
    low = np.convolve(raw, np.ones(width) / width, mode="same")
    high = np.convolve(raw, np.ones(7 * width) / (7 * width), mode="same")
    return (low - high)[pad:pad+n] * np.sqrt(width)


def _contacts(kind: str, t: np.ndarray, rng) -> np.ndarray:
    # Frequencies of the resonating object, decay time, and hardness of the
    # contact. A key release sounds different from the downstroke.
    modes, decay, width = {
        "click": ((818, 1724, 4070, 6120), .016, 3),
        "knock": ((224, 478, 863, 1291), .066, 10),
        "clink": ((1225, 2368, 3625, 5721), .175, 4),
        "steps": ((107, 179, 269, 405), .062, 24),
    }[kind]
    pitch = rng.uniform(.92, 1.08)
    result = np.zeros_like(t)

    def hit(at: float, gain: float, tune: float) -> None:
        start = round(at * RATE)
        dst = result[start:start + round(6 * decay * RATE)]
        if not len(dst):
            return
        x = t[:len(dst)]
        body = _texture(rng, len(dst), width) * np.exp(-x / min(.02, decay)) * .8
        for i, hz in enumerate(modes):
            phase = TAU * hz * pitch * tune * x
            body += np.sin(phase) * np.exp(-x * (1 + i * .52) / decay) / (1 + i * .38)
        dst += body * gain * (1 - np.exp(-x * 2400))

    if kind == "steps":
        for i, at in enumerate((0., rng.uniform(.47, .56), rng.uniform(.98, 1.08))):
            # Heel, ball of the foot, then the sole moving off the floor.
            hit(at, 1 - .13 * i, 1)
            hit(at + rng.uniform(.06, .1), .58, 1.31)
            result += _texture(rng, len(t), 8) * .16 * np.exp(-((t - at - .135) / .065) ** 2)
    else:
        hit(0, 1, 1)
        if kind == "click":
            hit(rng.uniform(.07, .11), .63, 1.16)
        elif kind == "clink":
            hit(rng.uniform(.014, .032), .58, 1.033)
    return result


def _rustle(paper: bool, t: np.ndarray, rng) -> np.ndarray:
    # Pressure and speed vary through a stroke. A turning page flexes, then
    # lands with a short, lower-pitched slap.
    p = t / t[-1]
    strokes = ((.21, .13), (.55, .18)) if paper else ((.31, .17), (.72, .16))
    motion = sum(np.exp(-((p - at) / spread) ** 2) for at, spread in strokes)
    pressure = np.interp(p, np.linspace(0, 1, 39), rng.uniform(.6, 1.3, 39))
    sound = _texture(rng, len(t), 5 if paper else 12) * motion * pressure
    if paper:
        for at in rng.uniform(.07, .78, 19):
            sound += _texture(rng, len(t), 3) * np.exp(-((p - at) / .009) ** 2)
        sound += _texture(rng, len(t), 31) * 1.8 * np.exp(-((p - .79) / .037) ** 2)
    return sound


def _pour(t: np.ndarray, rng) -> np.ndarray:
    # Bubbles release short upward chirps. The cavity's resonance rises as
    # liquid displaces air, while the stream tapers to individual drops.
    p = t / t[-1]
    stream = np.minimum(1, p * 7) * np.clip((.94 - p) * 6, 0, 1)
    sound = _texture(rng, len(t), 9) * stream * .35
    for at in rng.uniform(0, .98, max(4, round(235 * t[-1]))):
        start = int(at * len(t))
        dst = sound[start:start + round(.058 * RATE)]
        x = t[:len(dst)]
        hz = rng.lognormal(np.log(505 + 710 * at), .54)
        phase = TAU * min(5300., hz) * (x + rng.uniform(1, 5) * x**2)
        dst += np.sin(phase) * np.exp(-x * 103) * (1 - np.exp(-x * 920)) * rng.uniform(.3, 1.4)
    return sound


def action_sound(kind: str, out: Path, asset_id: str, seconds: float, *, shot: str) -> AssetMeta:
    """One repeatable take per shot, shortened at the next cut if necessary."""
    if kind not in KINDS:
        raise ValueError(f"unsupported synthetic gesture {kind!r}")
    name, limit = _CUES[kind]
    n = min(_frames(seconds), _frames(limit))
    if n < 3:
        raise ValueError("too little room for a sound cue")
    rng = np.random.default_rng(crc32(f"{kind}:{shot}".encode()))
    t = np.arange(n) / RATE
    if kind in ("brush", "paper"):
        dry = _rustle(kind == "paper", t, rng)
    elif kind == "pour":
        dry = _pour(t, rng)
    else:
        dry = _contacts(kind, t, rng)

    # Keep the direct impact in the centre and diffuse the early reflections.
    stereo = np.column_stack((dry, dry))
    for ch in range(2):
        for ms in (9, 16, 27, 41, 66, 87):
            delay = round((ms + rng.uniform(-2, 2)) * RATE / 1000)
            stereo[delay:, ch] += dry[:-delay] * .19 * np.exp(-ms / 55)
    # Keep a single impact audible even without a score. Ride a smooth 10 ms
    # envelope across both channels so the attack leaves headroom for AAC.
    width = min(n, RATE // 100)
    windows = np.arange(0, n, width)
    rms = np.sqrt(np.add.reduceat(np.mean(stereo**2, axis=1), windows) / width)
    peak = max(rms.max(), 1e-8)
    stereo *= .26 / peak
    levels = np.clip((.24 / (rms * .26 / peak + .009)) ** .68, .6, 3.)
    boost = np.interp(np.arange(n), windows + width / 2, levels)
    drive = {"click": 3., "knock": 3., "steps": 2.1}.get(kind, 1.35)
    stereo = .54 * np.tanh(stereo * boost[:, None] * drive)
    meta = _write(out, asset_id, n, [stereo], .035, attack=.0006)
    meta.label = f"合成拟音 · {name}"
    meta.generator = f"foley:{kind}"
    return meta
