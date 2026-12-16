"""Caption phrasing and timing on the timeline's 90 kHz clock."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import numpy as np

from va.core.models import AssetMeta, CaptionCue, CaptionStyle
from va.core.time import TICKS
from va.media.ffmpeg import which

PRODUCTION_NOTE = re.compile(
    r"(?<![期等有])待(?:标注?|补(?:充|图|画面)?|核(?:实)?|替换|确认出处)|素材占位|此处(?:补|插入|换|加字幕)|"
    r"^(?:画面待定|资料空镜|资料画面|制作备注|字幕占位|示意图|AI\s*生成|(?:todo|tbd)\b)$|"
    r"^[（(【\[]?(?:制作备注|镜头备注|剪辑备注|字幕占位|画面待补|todo|tbd)(?:[：:）)】\]]|$)", re.I)

_STOP = "。！？!?…；;"
_PAUSE = "，、：,:"
_CLOSE = _STOP + _PAUSE + ".）)》」』”’%％‰℃℉】]｜|"
_OPEN = "（(《「『“‘【["
# Colons in times/scores and separators inside quantities are part of the
# word. Otherwise the pause bonus below actively favours cutting a number.
_WORD = re.compile(
    r"(?:[+−-](?=\d))?[a-zA-Z\d]+"
    r"(?:[.'’/-][a-zA-Z\d]+|(?<=\d)[:：]\d+|(?<=\d)[,，]\d{3}(?!\d))*"
    r"(?:(?<=\d)(?:[%％‰℃℉]|°[CF]?))?"
)


def caption_rows(text: str, limit: int) -> list[str]:
    """Choose breaks jointly. Retain the original characters, including spaces.

    A punctuation or word boundary beats a marginally better length balance.
    Penalized boundaries remain possible when a word exceeds the row width.
    """
    if limit < 1:
        raise ValueError("max_chars_per_line must be positive")
    n = len(text)
    if n <= limit:
        return [text] if text else []
    inside_word = {i for match in _WORD.finditer(text) for i in range(match.start() + 1, match.end())}
    cost = [float("inf")] * n + [0.0]
    at = [0] * n
    for start in range(n - 1, -1, -1):
        for end in range(start + 1, min(n, start + limit) + 1):
            row = text[start:end].strip()
            if not row:
                continue
            penalty = 1.0 + 1.8 * (1 - len(row) / limit) ** 2
            if len(row) <= 2 and limit >= 6:
                penalty += 2.0
            if end < n:
                if end in inside_word:
                    penalty += 40
                elif row[-1] in _OPEN or text[end] in _CLOSE:
                    penalty += 10
                elif row[-1] in _STOP + ".":
                    penalty -= 1.55
                elif row[-1] in _PAUSE:
                    penalty -= 1.15
                elif text[end - 1].isspace():
                    penalty -= .35
                elif text[end].isspace():
                    penalty += .75
            if penalty + cost[end] < cost[start]:
                cost[start], at[start] = penalty + cost[end], end
    rows = []
    i = 0
    while i < n:
        j = at[i] or min(i + limit, n)
        rows.append(text[i:j])
        i = j
    return rows


def _weight(text: str) -> float:
    """Relative reading load for mixed Latin text, punctuation and CJK."""
    return max(1., sum(.29 if c.isspace() else .46 if c in _CLOSE else .56 if c.isascii() else 1.
                       for c in text))


def hold_for_reading(cues: list[CaptionCue], earliest: int, latest: int) -> None:
    """Use spare time inside an existing shot, keeping speech cuts where possible.

    A caption can contain names, figures or qualifications not spoken aloud.
    Keep its full text and cue IDs. Try seven weighted characters per second,
    with at least a short glance for an isolated word.
    """
    if not cues:
        return
    if not 0 <= earliest <= cues[0].start < cues[-1].end <= latest:
        raise ValueError("caption window must include the original cues")
    spans = [round(max(.85, _weight(c.text) / 7) * TICKS) for c in cues]
    if all(c.end - c.start >= span for c, span in zip(cues, spans)):
        return
    start = cues[0].start
    if sum(spans) > latest - start:
        # Prioritize enough time for the Chinese text before sharing the
        # remainder among punctuation, Latin words and numbers. Only move the
        # first cue into the lead-in if the shot would otherwise be too short.
        floor = [max(TICKS // 2, len(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff]", c.text)) * TICKS // 9)
                 for c in cues]
        start = max(earliest, min(start, latest - sum(floor)))
        available = latest - start
        if sum(floor) > available:
            # An impossibly dense script still gets the whole window. Never
            # discard words, lengthen the film or borrow from the next cue.
            spans, floor = floor, [1] * len(cues)
        spare = available - sum(floor)
        demand = sum(spans) - sum(floor)
        if demand:
            spans = [base + (want - base) * spare // demand for want, base in zip(spans, floor)]

    reserve = sum(spans)
    for cue, span in zip(cues, spans):
        reserve -= span
        cue.start = start
        cue.end = min(latest - reserve, max(cue.end, start + span))
        start = cue.end


def compact_clause(text: str, limit: int) -> bool:
    """A mix of Chinese and narrower Latin glyphs may fit one reading beat."""
    return (len(text) > limit and not text.isascii() and re.search(r"[a-zA-Z0-9]", text) is not None
            and _weight(text) <= limit)


def _pauses(voice: AssetMeta, duration: int, source_in: int = 0) -> list[int]:
    """Find centres of genuine low-energy runs. No word alignment is assumed."""
    if not Path(voice.path).is_file():
        return []
    try:
        audio = subprocess.run(
            [which("ffmpeg"), "-v", "error", "-ss", f"{source_in / TICKS:.6f}",
             "-i", voice.path, "-t", f"{duration / TICKS:.6f}",
             "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
            capture_output=True, check=True, timeout=30).stdout
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return []
    samples = np.frombuffer(audio, dtype="<i2").astype(np.float32)
    if len(samples) < 800:
        return []
    frames = samples[:len(samples) // 80 * 80].reshape(-1, 80)
    power = (frames * frames).mean(axis=1)
    threshold = np.percentile(power, 90) * .025
    quiet = power < threshold
    jumps = np.diff(quiet.astype(np.int8))
    starts, ends = np.flatnonzero(jumps == 1), np.flatnonzero(jumps == -1)
    # Ignore leading/trailing silence. A click or single low frame isn't a pause.
    if quiet[0]:
        ends = ends[1:]
    return [round((a + b + 2) * TICKS / 200) for a, b in zip(starts, ends) if b - a >= 6]


def cues_for_line(lid: str, text: str, start: int, end: int, style: CaptionStyle,
                  voice: AssetMeta | None = None, *, source_in: int = 0) -> list[CaptionCue]:
    """Keep the supplied span. Prefer one line and combine short flashes into two."""
    text = re.sub(r"\s+", " ", text).strip()
    if not text or PRODUCTION_NOTE.search(text):
        return []
    if start < 0 or end <= start or style.max_lines < 1:
        raise ValueError("invalid caption span or line count")
    rows = caption_rows(text, style.max_chars_per_line)
    total = sum(_weight(row) for row in rows)
    duration = end - start
    groups: list[str] = []
    i = 0
    while i < len(rows):
        phrase = rows[i]
        i += 1
        for _ in range(style.max_lines - 1):
            if i == len(rows):
                break
            shorter = min(_weight(phrase), _weight(rows[i]))
            # Keep a short mixed-script clause together. A time or a name
            # can push it over the character limit while still fitting in
            # one line of type. Don't flash the leading fragment on its own.
            joined = phrase + rows[i]
            compact = (phrase.rstrip()[-1:] not in _STOP + "，、,."
                       and compact_clause(joined, style.max_chars_per_line)
                       and _weight(joined) * duration / total <= 6 * TICKS)
            if not compact and shorter * duration / total >= .85 * TICKS:
                break
            phrase = joined
            i += 1
        groups.append(phrase)
    if duration < len(groups):
        raise ValueError("caption span is too short for its text")
    weights = [_weight(s) for s in groups]
    total = sum(weights)
    boundaries = [round(duration * part / total) for part in np.cumsum(weights)[:-1]]
    pauses = _pauses(voice, duration, source_in) if boundaries and voice else []
    cuts = [start]
    for i, boundary in enumerate(boundaries):
        # Only move a cut when there is a real pause nearby. Don't let an
        # earlier adjustment squeeze out the following word or phrase.
        window = min(.45 * TICKS, .28 * duration * min(weights[i:i + 2]) / total)
        nearest = min(pauses, key=lambda p: abs(p - boundary), default=boundary)
        if abs(nearest - boundary) <= window:
            boundary = nearest
        cuts.append(min(end - (len(groups) - i - 1), max(cuts[-1] + 1, start + boundary)))
    cuts.append(end)
    return [CaptionCue(id=f"cue_{lid}" + (f"_{i + 1}" if i else ""), text=phrase,
                       start=cuts[i], end=cuts[i + 1]) for i, phrase in enumerate(groups)]
