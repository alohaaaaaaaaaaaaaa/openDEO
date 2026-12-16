"""Original, repeatable instrumental cues and explicitly synthetic nature foley.

All events run on the same 48 kHz sample clock. Each generator keeps a bounded
overlap buffer, so a long edit doesn't require the entire soundtrack in RAM.
"""
from __future__ import annotations

import hashlib
import math
import wave
from bisect import bisect_left, bisect_right
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

import numpy as np

from va.core.models import AssetMeta
from va.media.probe import probe

RATE = 48_000
TAU = math.tau

ARRANGEMENT_DOC = """使用程序配乐时，在 music.arrangement 为这部片写一段原创音乐。
bpm 填 52–156 的每分钟拍数。instruments 是乐器名数组，按场景选少量乐器，首个旋律乐器主奏。
可用 piano 毛毡钢琴、marimba 马林巴、guitar 尼龙吉他、strings 弦乐、synth 合成器、bass 贝斯、brushes 鼓刷组。
motif 用 3–16 个整数写原创短句，每格半拍，1–7 为音阶级数，8–14 为高八度，0 休止。按动作设计重音和停顿，给人声留出空间。
cues 是关键时刻数组。每项 at_s 填从片头起的秒数，action 选 accent 强调落点、vary 从转折处变奏、rest 留白。
rest 可填 duration_s（0.15–4 秒，默认 0.55）。只标影响叙事的时刻。按本片重新作曲，勿引用已有曲调。"""

_INSTRUMENTS = ("piano", "marimba", "guitar", "strings", "synth", "bass", "brushes")


def _number(x: object, low: float, high: float) -> bool:
    return type(x) in (int, float) and low <= x <= high


def normalize_arrangement(value: object) -> dict | None:
    """Accept only bounded musical data. Keep usable fields of a partial score."""
    if not isinstance(value, dict):
        return None
    clean = {}
    bpm = value.get("bpm")
    if _number(bpm, 52, 156):
        clean["bpm"] = round(bpm)
    names = value.get("instruments")
    if isinstance(names, list):
        band = list(dict.fromkeys(n for n in names[:24] if isinstance(n, str) and n in _INSTRUMENTS))
        if band:
            clean["instruments"] = band
    motif = value.get("motif")
    if (isinstance(motif, list) and 3 <= len(motif) <= 16
            and all(type(n) is int and 0 <= n <= 14 for n in motif) and any(motif)):
        clean["motif"] = motif.copy()
    cues = value.get("cues")
    if isinstance(cues, list):
        marks = {}
        for cue in cues[:64]:
            if not isinstance(cue, dict):
                continue
            at, action = cue.get("at_s"), cue.get("action")
            if not _number(at, 0, 86400) or action not in ("accent", "vary", "rest"):
                continue
            mark = {"at_s": at, "action": action}
            if action == "rest":
                duration = cue.get("duration_s")
                mark["duration_s"] = duration if _number(duration, .15, 4) else .55
            marks[at, action] = mark
        if marks:
            clean["cues"] = [marks[k] for k in sorted(marks)]
    return clean or None


def _mood_key(mood: str | None) -> str:
    text = (mood or "").lower()
    if any(k in text for k in ("紧张", "悬疑", "冷", "暗调", "追踪", "tense", "dark", "mystery")):
        return "tense"
    if any(k in text for k in ("明亮", "轻快", "轻盈", "灵动", "活力", "欢快", "bright", "upbeat")):
        return "bright"
    return "calm"


def _frames(seconds: float) -> int:
    if not math.isfinite(seconds) or round(seconds * RATE) < 1:
        raise ValueError("duration must be positive and finite")
    return round(seconds * RATE)


def _write(out: Path, asset_id: str, length: int, blocks: Iterable[np.ndarray], release: float,
           *, attack: float = .035) -> AssetMeta:
    out.parent.mkdir(parents=True, exist_ok=True)
    pos = 0
    with wave.open(str(out), "wb") as f:
        f.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
        for samples in blocks:
            index = np.arange(len(samples)) + pos
            edge = np.minimum(index / (RATE * attack), (length - 1 - index) / min(length / 3, RATE * release))
            fade = np.sin(np.clip(edge, 0, 1) * (math.pi / 2)) ** 2
            pcm = np.tanh(samples) * (29_000 * fade[:, None])
            f.writeframesraw(np.rint(pcm).astype("<i2").tobytes())
            pos += len(samples)
        if pos != length:
            raise ValueError(f"expected {length} samples, generated {pos}")
    return probe(out).to_asset(asset_id)


# Voicings are ordered by function: bass, inner pair, two upper colours.
# A contrasting middle phrase returns to the opening harmony at the cadence.
_VOICINGS = {
    "calm": (
        (38, 54, 57, 64, 69), (45, 52, 59, 62, 66), (47, 54, 57, 62, 69), (43, 50, 59, 62, 66),
        (40, 55, 59, 66, 69), (42, 52, 57, 62, 69), (43, 54, 59, 62, 71), (45, 52, 59, 62, 69),
    ),
    "bright": (
        (41, 53, 57, 64, 72), (48, 55, 60, 64, 69), (38, 53, 57, 65, 72), (43, 55, 59, 64, 69),
        (45, 52, 60, 67, 72), (40, 55, 59, 62, 67), (41, 53, 57, 64, 69), (43, 53, 60, 62, 69),
    ),
    "tense": (
        (40, 52, 59, 62, 67), (40, 55, 60, 64, 71), (36, 52, 59, 64, 67), (35, 54, 57, 64, 66),
        (33, 52, 59, 60, 67), (36, 55, 59, 62, 67), (38, 54, 57, 64, 66), (35, 54, 57, 62, 64),
    ),
}


def _bar_edges(length: int, key: str, beats: list[float] | None) -> list[int]:
    # A nearby visual cut can move a musical accent slightly. Unrelated edits
    # don't force the tempo to lurch, and an uncluttered tail lets the cue end.
    bpm = {"calm": 67, "bright": 96, "tense": 82}[key]
    bars = max(1, round(length * bpm / (240 * RATE)))
    marks = sorted({round(s * RATE) for s in (beats or []) if isinstance(s, (float, int))
                    and math.isfinite(s) and 0 < s < length / RATE})
    edges = [0]
    for i in range(1, bars):
        pos = round(i * length / bars)
        idx = bisect_left(marks, pos)
        near = min(marks[max(0, idx - 1):idx + 1], key=lambda m: abs(m - pos), default=pos)
        edges.append(near if abs(near - pos) <= 0.075 * length / bars else pos)
    edges.append(length)
    return edges


@lru_cache(maxsize=64)
def _key(note: int, muted: bool) -> np.ndarray:
    """Felt strike or damped pluck, with a detuned second string and short hammer noise."""
    rng = np.random.default_rng(note)
    t = np.arange(round(RATE * (1.4 if muted else 4.5))) / RATE
    hz = 440 * 2 ** ((note - 69) / 12)
    decay = (0.23 if muted else 1.18) * (220 / hz) ** 0.26
    wavelet = np.zeros_like(t)
    for n, amp in enumerate((1, 0.55, 0.22, 0.095, 0.067, 0.035, 0.016), 1):
        phase = TAU * hz * n * math.sqrt(1 + 0.00010 * n * n) * t
        phi = rng.uniform(0, TAU)
        tone = np.sin(phase + phi) + 0.51 * np.sin(phase * 1.0016 + phi)
        wavelet += amp * tone * np.exp(-t * n ** 0.73 / decay)
    # A filtered key action makes the onset tactile without a hard click.
    noise = np.convolve(rng.normal(size=len(t)), np.ones(14) / 14, mode="same")
    wavelet += noise * np.exp(-t * 47) * 0.23
    wavelet *= (1 - np.exp(-t * (430 if muted else 125))) * np.minimum(1, (t[-1] - t) / 0.25)
    return wavelet.astype(np.float32)


def _bow(note: int, duration: float, drift: float) -> np.ndarray:
    """Two gently diverging parts with independent vibrato and soft releases."""
    t = np.arange(round((duration + 0.85) * RATE)) / RATE
    phase = TAU * 440 * 2 ** ((note - 69) / 12) * t
    p = phase + 0.12 * np.sin(t * 28 + drift)
    q = phase * 0.997 + 0.16 * np.sin(t * 31)
    env = np.minimum(t / 1.2, 1) * np.clip((t[-1] - t) / 1.15, 0, 1)
    return (np.sin(p) + 0.7 * np.sin(q) + 0.32 * np.sin(2 * q) + 0.16 * np.sin(3 * p)) * env


def _room() -> np.ndarray:
    """Diffuse stereo reflections with a short pre-delay and damped high end."""
    rng = np.random.default_rng(241)
    t = np.arange(round(RATE * 1.55)) / RATE
    ir = np.zeros((len(t), 2))
    for ch in range(2):
        noise = np.convolve(rng.normal(size=len(t)), np.ones(11) / 11, mode="same")
        ir[:, ch] = noise * np.exp(-4.1 * t) * np.clip((t - 0.022) * 22, 0, 1) * 0.0046
    return ir


def _reflect(dry: np.ndarray, room: np.ndarray, tail: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Feed each dry sample to the stereo room once, carrying reflections across cuts."""
    size = len(dry)
    fft_size = 1 << (size + len(room) - 2).bit_length()
    wet = np.fft.irfft(np.fft.rfft(dry, fft_size)[:, None] * np.fft.rfft(room, fft_size, axis=0),
                       fft_size, axis=0)[:size + len(room) - 1]
    wet[:len(tail)] += tail
    return wet[:size], wet[size:].copy()


def _music(length: int, key: str, beats: list[float] | None) -> Iterable[np.ndarray]:
    rng = np.random.default_rng(17)
    edges = _bar_edges(length, key, beats)
    voicings = _VOICINGS[key]
    room = _room()
    tail = np.zeros((0, 2))
    room_tail = np.zeros((0, 2))
    for i, (start, end) in enumerate(zip(edges, edges[1:])):
        size = end - start
        last = end == length
        chord = voicings[0 if last else i % len(voicings)]
        bar = np.zeros((size + 5 * RATE, 2))
        bar[:len(tail)] = tail

        def place(x: np.ndarray, beat: float, gain: float, pan: float) -> None:
            offset = max(0, round(size * beat / 4 + rng.normal(0, 0.012) * RATE))
            dst = bar[offset:offset + len(x)]
            dst[:, 0] += x[:len(dst)] * gain * math.sqrt(1 - pan)
            dst[:, 1] += x[:len(dst)] * gain * math.sqrt(1 + pan)

        # Sustained inner voices have their own crescendos. Leave breathing
        # room every fourth bar instead of sustaining every chord forever.
        if i % 4 != 3 or last:
            for j, pan in ((1, -0.48), (2, 0.45)):
                place(_bow(chord[j], size / RATE, rng.uniform(0, TAU)), 0, 0.046, pan)
        place(_key(chord[0], False), 0, 0.089, -0.12)
        place(_key(chord[2], False), 0.08, 0.052, 0.14)
        if last:
            melody = [(0.20, 3), (0.50, 4)]
        elif i % 8 == 7:
            melody = [(0.2, 4), (0.91, 3)]
        elif i % 4 == 3:
            melody = [(0.38, 3)]
        elif i % 8 == 4:
            melody = [(0.7, 2), (1.25, 3), (2.1, 4)]
        elif i % 8 == 5:
            melody = [(0.35, 4), (2, 3)]
        elif i % 2:
            melody = [(0.55, 4), (1.55, 3), (2.55, 2)]
        else:
            melody = [(0.15, 3), (1.05, 4), (2.5, 3 if rng.random() < 0.5 else 2)]
        for j, (beat, degree) in enumerate(melody):
            place(_key(chord[degree], False), beat, (0.082 - j * 0.011) * rng.uniform(0.9, 1.1), 0.28)
        if not last and i % 4 != 3 and (key != "calm" or i % 4 == 2):
            for j, beat in enumerate((0.5, 1.5, 2.5, 3.5) if key == "bright" else (1.5, 3.25)):
                place(_key(chord[1 + j % 2], True), beat, 0.052, -0.36)

        wet, room_tail = _reflect(bar[:size].mean(axis=1), room, room_tail)
        tail = bar[size:].copy()
        yield bar[:size] + wet


@lru_cache(maxsize=96)
def _voice(instrument: str, note: int) -> np.ndarray:
    """Unit takes with physical attacks, decays and register-dependent colour."""
    if instrument == "piano":
        return _key(note, False) * .084
    rng = np.random.default_rng(note)
    hz = 440 * 2 ** ((note - 69) / 12)
    duration = {"strings": 4.5, "brushes": .34, "marimba": 1.55}.get(instrument, 2.4)
    t = np.arange(round(RATE * duration)) / RATE
    phase = TAU * hz * t
    attack = .002
    if instrument == "marimba":
        # The tuned bar's high bending modes decay before the resonator.
        y = sum(level * np.sin(phase * ratio) * np.exp(-t * (hz / 350)**.4 / decay)
                for ratio, level, decay in ((1, .20, .36), (3.98, .055, .077), (9.92, .021, .027)))
        y += .018 * rng.normal(size=len(t)) * np.exp(-190 * t)
    elif instrument in ("guitar", "bass"):
        bass = instrument == "bass"
        pick = rng.uniform(.15, .24)
        phase += .29 * (1 - np.exp(-40 * t))
        y = np.zeros_like(t)
        for i in range(1, 13):
            # Pick position creates notches. Upper overtones damp first.
            weight = np.sin(pick * math.pi * i) / i**1.26
            overtone = np.sin(phase * i * math.sqrt(1 + .000065 * i*i))
            y += weight * overtone * np.exp(-t * (1 + .13 * (i - 1)**1.2) / (.62 if bass else .42))
        y *= .29 if bass else .24
    elif instrument == "strings":
        attack = .16
        p = phase + .17 * np.sin(28 * t + rng.uniform(0, TAU))
        q = phase * 1.002 + .14 * np.sin(31 * t)
        y = (.068 * np.sin(p) + .044 * np.sin(q) + .017 * np.sin(2*q) + .009 * np.sin(3*p))
        y *= .87 + .13 * np.sin(t * 3.2)
    elif instrument == "synth":
        attack = .012
        y = .157 * np.sin(phase + .84 * np.sin(phase * 2.002) * np.exp(-7*t)) * np.exp(-1.96*t)
    else:
        # Two gestures in the brush kit, a low head strike and a wire sweep.
        noise = rng.normal(size=len(t))
        if note:
            y = .046 * np.diff(noise, prepend=0) * np.exp(-29*t)
            y += .069 * np.sin(TAU * 208 * t) * np.exp(-39*t)
        else:
            y = .17 * np.sin(TAU * (63*t + 1.9 * (1 - np.exp(-41*t)))) * np.exp(-12*t)
    y *= np.minimum(1, t / attack) * np.minimum(1, (t[-1] - t) / .07)
    return y.astype(np.float32)


def _directed(length: int, key: str, beats: list[float] | None, score: dict) -> Iterable[np.ndarray]:
    """Compose in 4/4, preserving the director's absolute picture cues."""
    bpm, band, tonic = {
        "calm": (68, ["piano", "strings"], 62),
        "bright": (104, ["guitar", "bass", "brushes"], 65),
        "tense": (86, ["synth", "strings", "bass"], 57),
    }[key]
    band = score.get("instruments", band)
    melodic = [n for n in band if n not in ("bass", "brushes")]
    lead = melodic[0] if melodic else ("bass" if "bass" in band else None)
    if lead == "bass":
        tonic -= 24
    scale = (0, 2, 3, 5, 7, 8, 10) if key == "tense" else (0, 2, 4, 5, 7, 9, 11)
    marks = sorted({round(s * RATE) for s in (beats or []) if _number(s, 0, length / RATE)})
    bar_samples = 240 * RATE / score.get("bpm", bpm)
    # Local cue edits must not reroll the rest of the performance.
    identity = (key, band, bar_samples, length, marks, score.get("motif"))
    rng = np.random.default_rng(int.from_bytes(hashlib.blake2s(repr(identity).encode(), digest_size=8).digest()))
    motif = score.get("motif") or [1, *rng.choice([0, 2, 3, 5, 6], 6).tolist(), 0]
    phrase = motif + [0] * (-len(motif) % 8)
    cues = [(round(c["at_s"] * RATE), c) for c in score.get("cues", []) if c["at_s"] < length/RATE]
    rests = [(p, p + round(c["duration_s"] * RATE)) for p, c in cues if c["action"] == "rest"]
    variations = [p for p, c in cues if c["action"] == "vary"]
    room = _room()
    tail = room_tail = np.zeros((0, 2))
    last_hit = -RATE
    start = 0
    for i in range(math.ceil(length / bar_samples)):
        target = round((i + 1) * bar_samples)
        idx = bisect_left(marks, target)
        near = min(marks[max(0, idx-1):idx+1], key=lambda p: abs(p-target), default=target)
        boundary = near if abs(near-target) < .095 * RATE else target
        end = length if target >= length else min(length, boundary)
        if start >= end:
            break
        size = end - start
        pulse = (boundary - start) / 8
        bar = np.zeros((size + 5*RATE, 2))
        bar[:len(tail)] = tail
        last = end == length
        # Harmonic rhythm follows the phrase length. Return home for the cadence.
        phrase_no = (8 * i) // len(phrase)
        root = 0 if last else (0, -2, -4, -3)[phrase_no % 4]
        # Resolve a reprise on the beat. Keep the first statement intact.
        cadence = round(size / pulse) - 2 if last and phrase_no and size >= 2*pulse else 8

        def pitch(degree: int) -> int:
            octave, index = divmod(degree + root, 7)
            return tonic + 12 * octave + scale[index]

        def play(name: str, note: int, pos: int, span: float, level: float, pan: float) -> None:
            if pos >= size or any(a <= start + pos < b for a, b in rests):
                return
            take = _voice(name, note)[:max(1, round(span * pulse))]
            release = min(len(take) // 2, round(RATE * (.32 if name == "strings" else .06)))
            sound = take * level
            if release:
                sound[-release:] *= np.linspace(1, 0, release)
            part = bar[pos:pos + len(sound)]
            part[:, 0] += sound * math.sqrt(1 - pan)
            part[:, 1] += sound * math.sqrt(1 + pan)

        for step in range(min(8, cadence + 1)):
            # A slight lilt and independent dynamics avoid a metronomic loop.
            offset = (.075 if key == "bright" else .022) * (step % 2)
            pos = max(0, round((step + offset)*pulse + (rng.normal(0, .007)*RATE if step else 0)))
            strength = rng.uniform(.86, 1.03) * (1 if step % 2 == 0 else .8)
            turn = bisect_right(variations, start + pos)
            n = phrase[(i*8 + step) % len(phrase)]
            if lead and (n or step == cadence):
                # Keep the rhythm recognizable when the answer changes direction.
                d = n - 1 if not turn else ((n - 1 + turn * 2) % 7)
                if phrase_no % 4 == 3:
                    d = 4 - d
                play(lead, pitch(0 if step == cadence else d), pos,
                     3.2 if lead == "strings" else 1.9, strength, .16)
            if "bass" in band and lead != "bass" and step in (0, 4, 7):
                play("bass", pitch(0 if step != 4 else 4) - 24, pos, 3.5 if step == 0 else 1.8,
                     strength * (.45 if step == 7 else .86), -.045)
            if "brushes" in band and (lead or n):
                drum = int(step % 4 != 0) if lead else int((n + turn) % 2)
                play("brushes", drum, pos, 1, strength * (.32 if step % 2 else .84) * (1 if lead else 2),
                     .35 if step % 2 else -.10)
        support = melodic[1:]
        if len(melodic) == 1 and "bass" not in band:
            play(lead, pitch(0) - 12, 0, 6.8, .66, -.29)
        answer = (phrase_no + bisect_right(variations, start)) % 2
        for j, name in enumerate(support):
            pan = -.43 if j % 2 == 0 else .47
            level = .72 / math.sqrt(len(support))
            if name == "strings":
                for d in ((-3, -5) if not answer else (-5, 0)):
                    play(name, pitch(d), 0, 9.4, level, pan)
            elif name == "guitar":
                for k in ((0, 3, 6) if not answer else (0, 2, 5)):
                    if k <= cadence:
                        strings = (0, -3, -5) if k % 2 else (-5, -3, 0)
                        for voice, d in enumerate(strings):
                            play(name, pitch(d), round(k*pulse + .009*voice*RATE), 1.6, level * .68, pan)
            else:
                for k, d in zip((1, 4, 5), ((-5, -3, 0) if not answer else (0, -3, -5))):
                    if k <= cadence:
                        play(name, pitch(d), round(k*pulse), 2.4, level, pan)

        for at, cue in cues:
            if start <= at < end and cue["action"] != "rest" and at - last_hit >= .075*RATE:
                last_hit = at
                pos = at - start
                if lead:
                    d = 7 if cue["action"] == "accent" else 2
                    play(lead, pitch(d), pos, 3.5, 1.26, .08)
                if "bass" in band and lead != "bass":
                    play("bass", pitch(0) - 24, pos, 2.5, 1., 0)
                if "brushes" in band:
                    play("brushes", 0, pos, 1, 1.12, 0)

        wet, room_tail = _reflect(bar[:size].mean(axis=1), room, room_tail)
        tail = bar[size:].copy()
        block = bar[:size] + wet
        # Clear the *whole* mix, including ringing strings and their room tails.
        for a, b in rests:
            if start < b + .08*RATE and end > a - .05*RATE:
                t = np.arange(start, end)
                level = np.clip(np.maximum((a-t)/(.05*RATE), (t-b)/(.08*RATE)), 0, 1)
                block *= (.5 - .5*np.cos(math.pi * level))[:, None]
        yield block
        start = end


def score_bed(seconds: float, out: Path, mood: str | None = None, *, beats: list[float] | None = None,
              arrangement: dict | None = None) -> AssetMeta:
    """Compose to picture. Beats are cue points in absolute seconds."""
    length = _frames(seconds)
    score = normalize_arrangement(arrangement)
    if score:
        return _write(out, "music_score", length, _directed(length, _mood_key(mood), beats, score), .67)
    return _write(out, "music_score", length, _music(length, _mood_key(mood), beats), 1.2)


def _nature(length: int, water: bool) -> Iterable[np.ndarray]:
    rng = np.random.default_rng(907 if water else 313)
    hop = RATE // 2
    freq = np.fft.rfftfreq(hop * 2, 1 / RATE)
    window = np.sin(np.arange(2 * hop) * (math.pi / (2 * hop)))
    tail = np.zeros((hop, 2))
    t = np.arange(round(RATE * 0.075)) / RATE
    gust = 1.0
    for start in range(-hop, length, hop):
        # Crossfade independent pressure fields at constant power. A moving
        # spectral knee gives gusts a broad rise and fall instead of a loop.
        gust = 0.77 * gust + 0.23 * rng.uniform(0.18, 1.7)
        low, high = (140, 890) if water else (65, 225)
        mask = np.minimum(1.0, (freq / low) ** 2) / (1 + (freq / (gust * high)) ** 2)
        mask += (0.13 if water else 0.036) * np.exp(-0.5 * ((freq - 3100 * gust) / 1650) ** 2)
        spectrum = rng.normal(size=(len(freq), 3)) + 1j * rng.normal(size=(len(freq), 3))
        field = np.fft.irfft(spectrum * mask[:, None], axis=0)
        stereo = field[:, :2] + field[:, 2:3]
        stereo *= (0.064 * gust) / max(1e-9, np.std(stereo))
        if water:
            # Numerous small, differently sized cavities release short
            # rising resonances. Vary density and pan as the surface changes.
            for _ in range(rng.poisson(162 * gust)):
                hz = np.exp(rng.uniform(math.log(310), math.log(2850)))
                phase = TAU * hz * (t + rng.uniform(1.2, 4.0) * t**2)
                shell = np.sin(phase) * np.exp(-t * rng.uniform(80, 165)) * (1 - np.exp(-t * 750))
                pan = rng.uniform(-0.7, 0.7)
                idx = rng.integers(0, len(stereo) - len(t))
                stereo[idx:idx + len(t)] += shell[:, None] * rng.uniform(0.018, 0.13) * np.array([1 + pan, 1 - pan])
            stereo *= 0.63
        stereo *= window[:, None]
        if start >= 0:
            yield (stereo[:hop] + tail)[:length - start]
        tail = stereo[hop:]


def nature_ambience(seconds: float, out: Path, kind: str) -> AssetMeta:
    """Synthetic foley for illustrative use. These are never field recordings."""
    if kind not in ("water", "wind"):
        raise ValueError(f"unsupported synthetic ambience {kind!r}")
    length = _frames(seconds)
    return _write(out, f"synth_{kind}", length, _nature(length, kind == "water"), 0.7)
