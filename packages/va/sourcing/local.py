"""Explicit local takes. Only the CLI manifest may name local insert files."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from collections import Counter

from va.core.models import AssetMeta
from va.media.probe import probe
from va.sourcing import generated_picture, original_only


def load_takes(manifest: Path | None, plan: dict, sound: bool) -> tuple[dict, dict[str, AssetMeta]]:
    pictures, voice = {}, {}
    if manifest is None:
        return pictures, voice
    lines = {ln["id"]: ln for ln in plan["lines"]}
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("inserts must map line IDs to files")
    for lid, entry in data.items():
        if lid not in lines or not isinstance(entry, dict) or not (entry.get("path") or entry.get("voice")):
            raise ValueError(f"unknown or empty insert: {lid}")
        for key in ("path", "voice"):
            if not entry.get(key) or key == "voice" and (not sound or not lines[lid].get("narration")):
                continue
            path = (manifest.parent / entry[key]).resolve()
            if not path.is_file():
                raise ValueError(f"{lid}: file missing at {path}")
            meta = probe(path)
            if key == "voice":
                if not meta.has_audio or not meta.duration_ticks:
                    raise ValueError(f"{lid}: empty voice take")
                take = meta.to_asset(f"vo_{lid}")
                take.kind = "audio"
                voice[lid] = take
            else:
                if original_only(lines[lid].get("visual")) and generated_picture(entry):
                    raise ValueError(f"{lid} 需要原件，不能替换成标有生成来源的画面。")
                start = float(entry.get("in") or 0)
                if (meta.kind not in ("video", "image") or not math.isfinite(start) or start < 0
                        or (start and start >= meta.duration_ticks / 90000)):
                    raise ValueError(f"{lid}: unusable picture or start time")
                pictures[lid] = {"path": str(path), "in": start, "status": "ready", "origin": "insert",
                                 "generator": entry.get("generator", ""), "label": entry.get("label", ""),
                                 "rights": entry.get("rights") or {}}
    return pictures, voice


def picture_key(plan: dict, cards: list) -> str:
    fields = ("id", "est_sec", "shot_role", "visual", "caption", "narration")
    spec = {"lines": [{key: ln.get(key) for key in fields} for ln in plan["lines"]],
            "frame_size": plan.get("frame_size"),
            "sources": [(c.id, c.sha256) for c in cards]}
    # A graphic is already rasterized when sourced. Recreate it if the
    # crop changes. Ordinary shots use camera settings later, at assembly.
    art = {ln["id"]: ln.get("camera") for ln in plan["lines"]
           if (ln.get("visual") or {}).get("art_asset") or
           ((ln.get("visual") or {}).get("type") == "ai_image" and ln["visual"].get("headline")) or
           any(isinstance(v,dict) and v.get("art_asset") for v in (ln.get("visual") or {}).get("fallbacks") or [])}
    if art:
        spec["graphic_camera"] = art
    locked = [ln["id"] for ln in plan["lines"] if ln.get("locked_framing") is True]
    if locked:
        spec["locked_framing"] = locked
    timing = {ln["id"]: ln["animation_timing"] for ln in plan["lines"] if ln.get("animation_timing")}
    if timing:
        spec["animation_timing"] = timing
    # Older caches could contain generated fallbacks even for a board
    # that requested originals. Invalidate only boards with this restriction.
    protected = [ln["id"] for ln in plan["lines"] if original_only(ln.get("visual"))]
    if protected:
        spec["original_only"] = protected
    if plan.get("no_stock"):
        spec["no_stock"] = True
    if plan.get("local_visuals"):
        spec["local_visuals"] = True
    if plan.get("wordless_art") is True:
        spec["wordless_art"] = True
    if plan.get("excluded_generation"):
        spec["excluded_generation"] = plan["excluded_generation"]
    return hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()

def reuse_pictures(saved: Path, key: str, inserts: dict) -> dict | None:
    """Patch a previously sourced cut without re-fetching its other shots."""
    report = json.loads(saved.read_text(encoding="utf-8")) if saved.is_file() else {}
    if report.get("picture_key") != key:
        return None
    for row in report["lines"]:
        lid = row["id"]
        if lid in inserts:
            replacement = {"id": lid, "type": row["type"], **inserts[lid]}
            if original_only(row):
                replacement["original_only"] = True
            row.clear()
            row.update(replacement)
        if original_only(row) and generated_picture(row):
            return None
        if row.get("path") and not Path(row["path"]).is_file():
            return None
    report["summary"] = dict(Counter(row["status"] for row in report["lines"]))
    return report
