"""Offline G4 export from the adopted timeline, with an atomic directory commit."""
from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import tempfile
from fractions import Fraction
from pathlib import Path
from urllib.parse import urlsplit

from va.agent.finishing import credit_lines
from va.core.models import AssetMeta, Timeline
from va.core.validate import validate_sync
from va.core.time import TICKS, ticks_to_frames, ticks_to_ms
from va.media.ffmpeg import run as run_command, which
from va.media.render import Renderer, RenderPlan
from va.qc.runner import QcIssue, QcReport, run_qc


class DeliveryError(RuntimeError):
    """The input cannot be exported or the destination cannot be committed."""


def _read(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def _write(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _time(ms: int) -> str:
    seconds, ms = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02},{ms:03}"


def _srt(tl: Timeline) -> str:
    if not tl.captions.enabled:
        return ""
    blocks = []
    for cue in sorted(tl.captions.cues, key=lambda c: c.start):
        # Keep the full cue, including edited line breaks. Blank rows would
        # terminate the SRT block prematurely in most players.
        text = "\n".join(line for line in cue.text.splitlines() if line.strip())
        if not text:
            continue
        if cue.start < 0 or cue.end <= cue.start:
            raise DeliveryError("字幕时间范围无效，请检查时间线。")
        start = ticks_to_ms(cue.start)
        end = max(start + 1, ticks_to_ms(cue.end))
        blocks.append(f"{len(blocks)+1}\n{_time(start)} --> {_time(end)}\n{text}\n\n")
    return "".join(blocks)


def _review(m3: Path, tl: Timeline) -> list[str]:
    reasons = []
    plan = _read(m3 / "plan.json", {})
    questions = _read(m3 / "review_questions.json", [])
    gaps = _read(m3 / "visual_gaps.json", [])
    cursor = 0
    shots = sorted((c for _, c in tl.video_clips()), key=lambda c: c.tl_start)
    for shot in shots:
        if shot.tl_start > cursor + 1:
            gaps = True
        cursor = max(cursor, shot.tl_start + shot.tl_dur)
    if gaps or cursor + 1 < tl.duration_ticks:
        reasons.append("visual_gaps")
    voices = [c for track, c in tl.audio_clips() if c.kind == "voice" and not track.muted and not c.muted]
    expected = {f"vo_{row['id']}" for row in plan.get("lines", []) if (row.get("narration") or "").strip()}
    if plan.get("unvoiced") or expected.difference({ref for c in voices for ref in (c.id, c.asset_id)}):
        reasons.append("missing_voice")
    if any(q.get("status", "open") == "open" for q in questions):
        reasons.append("open_review_questions")
    return reasons


def _public_rights(rights: dict) -> dict:
    # Skip download URLs, previews, provider metadata and signed parameters.
    fields = ("source", "title", "author", "license", "license_version", "attribution")
    public = {k: rights[k] for k in fields if isinstance(rights.get(k), str)
              and not Path(rights[k]).is_absolute()}
    if isinstance(rights.get("page"), str):
        page = urlsplit(rights["page"])
        if page.scheme in ("http", "https") and page.hostname:
            public["page"] = page._replace(netloc=page.netloc.split("@")[-1], query="", fragment="").geturl()
    return public


def _package_project(m3: Path, tl: Timeline, assets: dict[str, AssetMeta], package: Path) -> None:
    """Copy only referenced files, including media shared by picture and production sound."""
    used = sorted({clip.asset_id for _, clip in tl.all_clips() if clip.asset_id})
    legacy = {f"s_{row['id']}": row for row in
              _read(m3 / "sourced" / "sourcing.json", {}).get("lines", []) if row.get("path")}
    (package / "assets").mkdir()
    copied = {}
    portable = {}
    for key in used:
        if key not in assets or not Path(assets[key].path).is_file():
            raise DeliveryError("时间线引用的素材文件缺失，请恢复素材后重新导出。")
        asset = assets[key]
        src = Path(asset.path).resolve()
        if src not in copied:
            suffix = src.suffix.lower()
            suffix = suffix if re.fullmatch(r"\.[a-z0-9]{1,8}", suffix) else ""
            copied[src] = f"assets/{len(copied)+1:04}{suffix}"
            shutil.copyfile(src, package / copied[src])
        row = legacy.get(key, {})
        if row:
            original = Path(row["path"])
            if not any((base / original).resolve() == src for base in (Path.cwd(), m3, m3 / "sourced")):
                row = {}
        portable[key] = asset.model_dump() | {
            "path": copied[src],
            "rights": _public_rights(asset.rights or row.get("rights") or {}),
            "generator": asset.generator or row.get("generator") or "",
            "label": asset.label or row.get("label") or "",
        }
    # Do not publish workstation font paths. A local font with the same
    # filename can still be selected on the recipient's machine.
    styles = [tl.captions.style, *(clip.style for _, clip in tl.all_clips() if clip.style)]
    for style in styles:
        if Path(style.font).is_absolute():
            style.font = Path(style.font).name
    _write(package / "timeline.json", {"project_id": tl.project_id, "timeline": tl.model_dump(), "assets": portable})


def _media(video: Path) -> dict:
    # Count decoded frames. A stream can have the correct duration but hold
    # the preceding picture for several missing presentation timestamps.
    result = run_command([which("ffprobe"), "-v", "error", "-count_frames", "-show_streams",
                          "-of", "json", str(video)])
    streams = {s["codec_type"]: s for s in json.loads(result.stdout)["streams"]}
    picture, audio = streams["video"], streams["audio"]
    return {"width": picture["width"], "height": picture["height"],
            "video_codec": picture["codec_name"], "audio_codec": audio["codec_name"],
            "fps": picture["avg_frame_rate"], "frames": int(picture["nb_read_frames"]),
            "duration_s": float(picture["duration"]), "sample_rate": int(audio["sample_rate"]),
            "channels": audio["channels"], "pixel_format": picture["pix_fmt"]}


def _verify_frames(media: dict, tl: Timeline, report: QcReport) -> list[str]:
    fps = tl.format.fps
    target = ticks_to_frames(tl.duration_ticks, fps.num, fps.den)
    count_delta = media["frames"] - target
    rate_delta = (Fraction(media["fps"]) - Fraction(fps.num, fps.den)) * Fraction(tl.duration_ticks, TICKS)
    media.update(expected_frames=target, expected_fps=f"{fps.num}/{fps.den}",
                 frame_count_drift=count_delta, frame_rate_drift_frames=round(float(rate_delta), 6))
    report.metrics.update({k: media[k] for k in ("frames", "expected_frames", "fps", "expected_fps",
                                                 "frame_count_drift", "frame_rate_drift_frames")})
    reasons = []
    if abs(count_delta) > 1:
        reasons.append("frame_count_drift")
        report.issues.append(QcIssue("G4_FRAME_COUNT", "error",
            f"解码得到 {media['frames']} 帧，时间线应有 {target} 帧，相差 {count_delta:+d} 帧。"))
    if abs(rate_delta) > 1:
        reasons.append("frame_rate_drift")
        report.issues.append(QcIssue("G4_FRAME_RATE", "error",
            f"平均帧率 {media['fps']}，目标 {media['expected_fps']}，全片累计偏差 {float(rate_delta):+.3f} 帧。"))
    if reasons:
        report.status = "fail"
    return reasons


def _checksums(package: Path) -> dict[str, str]:
    hashes = {}
    for path in sorted(package.rglob("*")):
        if path.is_file():
            with path.open("rb") as stream:
                hashes[path.relative_to(package).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    return hashes


def _check_destination(path: Path) -> None:
    if path.is_symlink() or path.exists() and (not path.is_dir() or any(path.iterdir())):
        raise DeliveryError("交付目录须为空目录或新路径，不能覆盖已有成果。")


def deliver(run: Path, destination: Path, *, allow_draft: bool = False) -> dict:
    """Export the adopted edit. A blocked export returns written=False without publishing files."""
    from va.cli import load_project

    stage = "检查交付目录"
    try:
        destination = Path(destination)
        _check_destination(destination)
        stage = "读取 m3/animatic.json 和审片记录"
        m3 = Path(run) / "m3"
        tl, assets, _ = load_project(m3 / "animatic.json")
        tl.compute_duration()
        if not tl.video_clips() or tl.duration_ticks <= 0:
            raise DeliveryError("工程没有可导出的画面。")
        reasons = _review(m3, tl)
        if validate_sync(tl, assets):
            reasons.append("source_audio_mismatch")
        review = _read(m3 / "review.json", {})
        if review.get("status") and review["status"] != "done":
            reasons.append("review_incomplete")
        manifest = {"schema_version": 1, "timeline_version": tl.version, "written": False,
                    "status": "needs_review", "reasons": reasons, "qc_status": "not_run",
                    "media": {}, "sha256": {}}
        if reasons and not allow_draft:
            return manifest

        # One 1080-pixel short edge, retaining portrait and square projects.
        scale = 1080 / min(tl.format.width, tl.format.height)
        tl.format.width = 2 * round(tl.format.width * scale / 2)
        tl.format.height = 2 * round(tl.format.height * scale / 2)
        stage = "复制工程素材"
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".va-export-", dir=destination.parent) as temp:
            package = Path(temp) / "package"
            package.mkdir()
            _package_project(m3, tl, assets, package)
            # Reopen the staged project so the film is made from precisely
            # the copies we ship, even if sources change while rendering.
            tl, assets, _ = load_project(package / "timeline.json")
            (package / "captions.srt").write_text(_srt(tl), encoding="utf-8")
            credits = credit_lines(tl, assets)
            (package / "credits.txt").write_text("".join(f"{line}\n" for line in credits), encoding="utf-8")
            stage = "全清渲染"
            film = package / "film.mp4"
            with tempfile.TemporaryDirectory(prefix="va-render-") as work:
                Renderer(work_root=work).render(tl, assets, film, RenderPlan(proxy=False))
            stage = "复核视频与声音"
            media = _media(film)
            report = run_qc(film, tl)
            reasons.extend(_verify_frames(media, tl, report))
            qc = report.to_dict()
            # ffmpeg reports -infinity for silence. Keep draft JSON standard.
            qc["metrics"] = {k: None if isinstance(v, float) and not math.isfinite(v) else v
                             for k, v in qc["metrics"].items()}
            manifest.update(media=media, qc_status=qc["status"])
            if qc["status"] == "fail":
                reasons.append("qc_failed")
            elif (not qc["metrics"].get("intentional_silence")
                  and any(qc["metrics"].get(k) is None for k in ("loudness_lufs", "loudness_true_peak"))):
                reasons.append("loudness_unverified")
            if (media["video_codec"] != "h264" or media["audio_codec"] != "aac"
                    or (media["width"], media["height"]) != (tl.format.width, tl.format.height)):
                reasons.append("media_format")
            if reasons and not allow_draft:
                return manifest
            stage = "写入交付包"
            _write(package / "qc.json", qc)
            manifest.update(written=True, status="needs_review" if reasons else "ready",
                            sha256=_checksums(package))
            _write(package / "manifest.json", manifest)
            _check_destination(destination)
            package.replace(destination)
        return manifest
    except DeliveryError:
        raise
    except Exception as exc:
        # Renderer errors can include paths and full command lines.
        raise DeliveryError(f"{stage}失败（{type(exc).__name__}）。") from exc
