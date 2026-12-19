"""Keep source context and original positions within the shared script text allowance."""
from __future__ import annotations

from va.analysis.assets import AssetCard
from va.analysis.shots import sample


def budgets(cards: list[AssetCard], limit: int = 24_000) -> list[list[int]]:
    """Share between documents and transcripts, returning unused space to long sources."""
    sizes = []
    for card in cards:
        doc = sum(len(c.loc) + len(c.text) + 4 for c in card.chunks) - 1 if card.kind == "doc" else 0
        speech = sum(len(str(s.get("text", ""))) + 30 for s in card.transcript) - 30
        sizes.extend((max(0, doc), max(0, speech)))
    for left, i in enumerate(sorted(range(len(sizes)), key=sizes.__getitem__)):
        sizes[i] = min(sizes[i], limit // (len(sizes) - left))
        limit -= sizes[i]
    return [sizes[i:i + 2] for i in range(0, len(sizes), 2)]


def _select(costs, anchors, limit, gap=0):
    """Grow contiguous passages from both ends, source clues and the middle."""
    last = len(costs) - 1
    seeds = list(dict.fromkeys((0, last, *anchors, last // 2)))
    seen, keep = set(), set()
    limit -= gap  # initially the entire source is one omitted range
    for distance in range(last + 1):
        for seed in seeds:
            for i in (seed - distance, seed + distance):
                if 0 <= i <= last and i not in seen:
                    seen.add(i)
                    sides = (i > 0 and i - 1 not in keep) + (i < last and i + 1 not in keep)
                    cost = costs[i] + gap * (sides - 1)
                    if cost <= limit:
                        keep.add(i)
                        limit -= cost
        if limit <= 0 or len(seen) == len(costs):
            break
    return sorted(keep)


def doc_excerpt(card: AssetCard, limit: int) -> str:
    """Prefer whole paragraphs. Split unusually long pages at sentence boundaries."""
    gap = "〔原文有省略〕"
    pieces, anchors = [], []
    quotes = (card.summary or {}).get("quotes") or []
    wanted = {q.get("loc"): q.get("text") for q in quotes[:8] if isinstance(q, dict) and isinstance(q.get("loc"), str)}
    for chunk in card.chunks:
        text = chunk.text
        size = max(32, limit // 4 - len(chunk.loc) - 16)
        offset = 0
        while offset < len(text):
            end = min(len(text), offset + size)
            if end < len(text):
                split = max(text.rfind(ch, offset + size // 2, end) for ch in "。！？.!?\n")
                if split >= 0:
                    end = split + 1
            part = text[offset:end]
            quote = wanted.get(chunk.loc)
            if isinstance(quote, str) and quote and quote in part and len(anchors) < 8:
                anchors.append(len(pieces))
            pieces.append(f"[{chunk.loc}] {part}")
            offset = end
    keep = _select([len(p) + 1 for p in pieces], anchors, limit + 1, gap=len(gap) + 1)
    out, previous = [], -1
    for i in keep:
        if i != previous + 1:
            out.append(gap)
        out.append(pieces[i])
        previous = i
    if previous < len(pieces) - 1:
        out.append(gap)
    return "\n".join(out) if keep else ""


def speech_excerpt(card: AssetCard, limit: int) -> tuple[list[dict], bool]:
    segments = card.transcript
    costs = [len(str(s.get("text", ""))) + 30 for s in segments]
    keep = range(len(segments))
    if sum(costs) > limit + 30:
        anchors = []
        highlights = (card.summary or {}).get("highlights")
        for shot in (highlights[:6] if isinstance(highlights, list) else []):
            start = shot.get("start") if isinstance(shot, dict) else None
            if type(start) in (float, int):
                index = next((i for i, s in enumerate(segments)
                              if type(s.get("end")) in (float, int) and s["end"] > start), None)
                if index is not None:
                    anchors.append(index)
        keep = _select(costs, anchors, limit + 30)
    rows, previous = [], -1
    for i in keep:
        item = {k: segments[i][k] for k in ("start", "end", "speaker", "text") if k in segments[i]}
        if i != previous + 1:
            item["gap_before"] = True
        rows.append(item)
        previous = i
    return rows, len(rows) < len(segments)


def source_details(card: AssetCard) -> dict:
    summary, result = card.summary or {}, {}
    if card.kind == "image":
        detected = summary.get("text_in_image")
        if isinstance(detected, list):
            lines = [s[:100] for s in detected[:8] if isinstance(s, str) and s.strip()]
            if lines:
                result.update(text_in_image=lines, text_note="识别文字仅供定位，引用前核对原图。")
    if card.kind == "doc":
        if isinstance(summary.get("date"), str):
            result["date"] = summary["date"][:80]
        locations = {c.loc for c in card.chunks}
        events = summary.get("events")
        if isinstance(events, list):
            clues = [{k: e[k][:160] for k in ("date", "event", "loc") if isinstance(e.get(k), str)}
                     for e in events if isinstance(e, dict) and isinstance(e.get("loc"), str)
                     and e["loc"] in locations and isinstance(e.get("event"), str)]
            if clues:
                result.update(events=sample(clues, 6), event_note="事件为摘要线索，日期与事实需核对原文。")
    if card.sound:
        result["sound_samples"] = [{k: s[k] for k in ("start", "end", "kind", "loudness") if k in s}
                                   for s in sample(card.sound, 8)]
        result["sound_note"] = "原片秒数，抽样检测。响度不能区分配乐和环境声。"
    return result
