"""Line narration plus local instrumental music and illustrative foley."""

from __future__ import annotations

import hashlib
import os
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from va.core.models import AssetMeta
from va.media.probe import probe
from va.media.score import _mood_key, nature_ambience, score_bed

__all__ = ["ambient_bed", "narrate", "nature_ambience", "score_bed"]

# Voice IDs from MiniMax get_voice, grouped by genre.
VOICE_BY_GENRE = {
    "investigative": "male-qn-jingying",
    "explainer": "male-qn-jingying",
    "story": "female-chengshu",
    "vlog": "female-tianmei",
    "commercial": "female-shaonv",
    "opinion": "male-qn-qingse",
}


def narrate(plan: dict, out_dir: Path, minimax, genre_key: str = "explainer") -> dict[str, AssetMeta]:
    voice_id = os.environ.get("VA_VOICE_ID", "").strip() or VOICE_BY_GENRE.get(genre_key, "male-qn-jingying")
    out_dir.mkdir(parents=True, exist_ok=True)
    todo = [(ln["id"], (ln.get("narration") or "").strip()) for ln in plan.get("lines") or []]
    todo = [(lid, text) for lid, text in todo if text]

    def one(item: tuple[str, str]) -> tuple[str, AssetMeta | None]:
        lid, text = item
        key = hashlib.sha1(f"{voice_id}|{text}".encode()).hexdigest()[:12]
        path = out_dir / f"{lid}_{key}.mp3"
        if minimax is None:
            if not path.is_file():
                return lid, None
            take = probe(path)
            return lid, take.to_asset(f"vo_{lid}") if take.has_audio and take.duration_ticks else None
        for attempt in range(5):
            if path.exists():
                break
            try:
                minimax.tts(text, path, voice_id=voice_id)
            except Exception as exc:  # noqa: BLE001 - retried, then the line keeps captions only
                errors[lid] = f"{type(exc).__name__}: {exc}"[:200]
                # "rate limit exceeded(RPM)" clears within a minute; other errors retry sooner
                time.sleep((10, 20, 30, 40, 0)[attempt] if "rate limit" in str(exc) else 2 * (attempt + 1))
        if not path.exists():
            return lid, None
        errors.pop(lid, None)
        return lid, probe(path).to_asset(f"vo_{lid}")

    errors: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=2) as pool:  # MiniMax TTS has a per-minute request limit
        voiced = {lid: meta for lid, meta in pool.map(one, todo) if meta is not None}
    for take in voiced.values():
        take.generator = "tts"
    if errors:
        (out_dir / "tts_errors.json").write_text(json.dumps(errors, ensure_ascii=False, indent=2), encoding="utf-8")
    return voiced


def ambient_bed(seconds: float, out: Path, mood: str | None = None) -> AssetMeta:
    """Compatibility entry point for projects using the original bed API."""
    return score_bed(seconds, out, mood)
