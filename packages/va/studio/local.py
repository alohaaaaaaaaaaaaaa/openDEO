"""Prepare a deterministic, local-only draft for `va plan RUN --offline`."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from tempfile import mkdtemp

from va.agent.finishing import frame_size, time_shots
from va.analysis.assets import AssetCard, kind_of, prepare_image, sha256
from va.core.brief import Brief, BriefField
from va.core.time import TICKS, sec_to_ticks, ticks_to_sec
from va.media.ffmpeg import ffprobe_json

FPS = 25  # output clock used by time_shots and assemble


def _order(path: Path):
    # 2.mov precedes 10.mov, even if the upload came in the opposite order.
    return [int(s) if i % 2 else s.casefold() for i, s in enumerate(re.split(r"(\d+)", str(path)))], str(path)


def _media(path: Path, kind: str) -> dict:
    data = ffprobe_json(path)
    streams = data.get("streams", [])
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not (s.get("disposition") or {}).get("attached_pic")), None)
    stream = video if kind == "video" else audio
    if not stream:
        raise ValueError("找不到画面轨。" if kind == "video" else "找不到音轨。")
    # Container duration sometimes includes audio padding after the last video frame.
    durations = [float(s["duration"]) for s in (stream, data.get("format", {}))
                 if s.get("duration") not in (None, "", "N/A")]
    if not durations or min(durations) <= 0:
        raise ValueError("无法确定素材时长。")
    ticks = sec_to_ticks(min(durations))
    meta = {"duration_s": ticks_to_sec(ticks), "has_audio": audio is not None}
    if kind == "video":
        width, height = stream["width"], stream["height"]
        rotation = next((s["rotation"] for s in stream.get("side_data_list", []) if "rotation" in s),
                        stream.get("tags", {}).get("rotate", 0))
        if round(float(rotation)) % 180 == 90:
            width, height = height, width
        meta.update(width=width, height=height)
    return meta


def _card(path: Path, kind: str, aid: str, work: Path) -> AssetCard:
    try:
        card = AssetCard(id=aid, name=path.name, kind=kind, path=str(path), sha256=sha256(path))
        if kind == "image" and path.suffix.lower() == ".gif":
            from PIL import Image

            with Image.open(path) as gif:
                if gif.is_animated:
                    card.kind = "video"
                else:
                    work.mkdir(parents=True, exist_ok=True)
                    card.source_path = str(path)
                    path = work / f"{card.sha256[:16]}.png"
                    gif.convert("RGBA").save(path)
        if card.kind == "image":
            image, card.meta = prepare_image(path, work)
            if image != path:
                card.source_path = str(path)
            card.path = card.preview = str(image)
        else:
            card.meta = _media(path, card.kind)
        card.summary = {"one_line": card.name}
        return card
    except ValueError as exc:
        raise ValueError(f"无法导入 {path.name}。{exc}") from exc
    except (KeyError, OSError, RuntimeError, subprocess.SubprocessError, OverflowError) as exc:
        raise ValueError(f"无法读取 {path.name}，请检查文件是否完整及本机 FFmpeg 是否可用。") from exc


def _write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def prepare_local(run: Path, settings: dict, *, materials: Path | None = None) -> dict:
    """Create cards and an approved local plan without inference, TTS or asset searches."""
    run = run.resolve()
    # The studio shares project inputs without requiring permission to make
    # symlinks on Windows. Standalone runs retain their own materials folder.
    source = (materials if materials is not None else run / "materials").resolve()
    if not source.is_dir():
        raise ValueError("没有找到素材目录，请先上传照片或视频。")
    if not isinstance(settings, dict):
        raise ValueError("本地快剪设置格式无效。")
    aspect = settings.get("aspect", "auto")
    music = settings.get("music", "calm")
    original = settings.get("original", True)
    title = settings.get("title") or ""
    if aspect not in ("auto", "9:16", "16:9", "1:1"):
        raise ValueError("画幅请选择自动、9:16、16:9 或 1:1。")
    if music not in ("calm", "bright", "tense", "none", "uploaded"):
        raise ValueError("请选择有效的配乐方式。")
    if not isinstance(title, str) or not isinstance(original, bool):
        raise ValueError("请填写文字片头，并确认是否保留视频原声。")
    title = title.strip()
    still = settings.get("still_seconds", 4)
    try:
        if isinstance(still, bool):
            raise ValueError
        frames = round(float(still) * FPS)
        if frames < 1:
            raise ValueError
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("照片停留时长应为正数，至少一帧。") from exc

    cards, warnings = [], []
    for path in sorted(source.rglob("*"), key=_order):
        rel = path.relative_to(source)
        if any(p.startswith((".", "~$")) for p in rel.parts) or not path.is_file():
            continue
        if not path.resolve().is_relative_to(source):
            raise ValueError(f"请直接上传素材目录外的文件 {rel}。")
        kind = kind_of(path)
        if kind == "doc":
            warnings.append(f"本地快剪不读取文档，已跳过 {rel}。需要按文稿剪辑时请选择智能模式。")
            continue
        if not kind:
            warnings.append(f"不支持此格式，已跳过 {rel}。")
            continue
        aid = f"a{len(cards) + 1}"
        card = _card(path, kind, aid, run / "work" / aid)
        if card.meta.get("note"):
            warnings.append(f"{rel}：{card.meta['note']}")
        cards.append(card)

    visuals = [c for c in cards if c.kind in ("video", "image")]
    audio = [c for c in cards if c.kind == "audio"]
    if not visuals:
        raise ValueError("本地快剪至少需要一张照片或一段视频。" + "".join(warnings))
    if aspect == "auto":
        w, h = (visuals[0].meta[k] for k in ("width", "height"))
        aspect = "1:1" if w == h else "9:16" if h > w else "16:9"
    score = {"enabled": False} if music == "none" else {"mood": music}
    if music == "uploaded":
        pick = settings.get("music_file")
        selected = next((c for c in audio if not pick or Path(c.path).relative_to(source).as_posix() == pick), None)
        if not selected:
            raise ValueError("未找到所选配乐，请上传音频或选择其他配乐方式。")
        score = {"asset": selected.id, "in": 0}
    unused = [c.name for c in audio if c.id != score.get("asset")]
    if unused:
        warnings.append("未采用的音频文件有 " + "、".join(unused) + "。")

    lines = []

    def add(visual: dict, seconds: float, name: str, live=False, motion="hold"):
        role = "title" if visual["type"] == "text_card" else "footage"
        lines.append({"id": f"l{len(lines) + 1}", "shot_role": role, "viewer_task": name,
                      "visual": visual, "est_sec": seconds, "transition": "cut",
                      "camera": {"motion": motion, "focus": [.5, .5]},
                      "sound": {"ambience": "source" if live else "none",
                                "music": "none" if music == "none" else "soft" if live else "full"},
                      "caption": "", "narration": ""})

    if title:
        units = sum(.45 if ch.isascii() else 1 for ch in title)
        add({"type": "text_card", "text": title}, max(2.4, .8 + units / 5), title)
    still_count = 0
    for card in visuals:
        visual = {"type": "user", "asset": card.id}
        if card.kind == "image":
            add(visual, frames / FPS, card.name, motion="pull" if still_count % 2 else "push")
            still_count += 1
        else:
            # Never round the source UP. Even a tiny speed adjustment in assemble
            # would prevent synchronous sound from being used by score_timeline.
            count = sec_to_ticks(card.meta["duration_s"]) * FPS // TICKS
            if count < 1:
                raise ValueError(f"{card.name} 不足一个输出帧，请换一段较长的视频。")
            visual.update({"in": 0, "out": count / FPS})
            add(visual, count / FPS, card.name, live=original and card.meta["has_audio"])

    plan = {"title": title or "本地快剪", "direction_id": "local", "lines": lines, "music": score,
            "keep_original": original,
            "intentional_silence": music == "none" and not any(row["sound"]["ambience"] == "source" for row in lines),
            "warnings": warnings, "issues": [{"code": "LOCAL_INPUT", "detail": msg} for msg in warnings]}
    time_shots(plan, {}, fps=FPS)
    plan["target_s"] = plan["total_s"]
    values = {"platform": aspect, "music": music, "voiceover": "none", "duration_s": plan["total_s"]}
    brief = Brief(fields={k: BriefField(value=v, confidence=1, source="user", locked=True) for k, v in values.items()})
    direction = {"id": "local", "name": plan["title"], "aspect_ratio": aspect,
                 "music": score, "duration_s": plan["total_s"]}
    plan["frame_size"] = list(frame_size(brief, direction))
    try:
        folder = run / "cards"
        folder.mkdir(parents=True, exist_ok=True)
        previous = [p for p in folder.glob("a*.json") if p.is_file()]
        if previous:
            backup = Path(mkdtemp(prefix="previous-", dir=folder))
            for path in previous:
                path.replace(backup / path.name)
        for card in cards:
            _write(folder / f"{card.id}.json", card.to_dict())
        _write(run / "brief.json", brief.model_dump())
        _write(run / "directions.json", {"directions": [direction], "recommended": "local"})
        _write(run / "direction.chosen.json", {"id": "local", "by": "user"})
        _write(run / "m3" / "plan.json", plan)
    except OSError as exc:
        raise ValueError("快剪草稿写入失败，请检查工程目录的权限和可用空间。") from exc
    return plan
