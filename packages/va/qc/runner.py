"""Automated QC: rules + metrics, cheap enough to run on every render."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from va.core.models import Timeline
from va.core.time import TICKS, ticks_to_sec
from va.media.ffmpeg import capture_text, ffprobe_json, which


@dataclass
class QcIssue:
    code: str
    severity: str  # error | warning
    message: str
    at_ticks: int | None = None

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "at": round(self.at_ticks / TICKS, 3) if self.at_ticks is not None else None,
        }


@dataclass
class QcReport:
    status: str
    issues: list[QcIssue] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "issues": [i.to_dict() for i in self.issues],
            "metrics": self.metrics,
        }


def _caption_readability(tl: Timeline) -> list[QcIssue]:
    return [issue for _, _, issue in caption_findings(tl)]


def caption_findings(tl: Timeline) -> list[tuple[str, float, QcIssue]]:
    """Measure displayed cues, independently of silence or music in the mix."""
    issues = []
    latest_end = 0
    if not tl.captions.enabled:
        return issues
    for cue in sorted(tl.captions.cues, key=lambda cue: cue.start):
        seconds = (cue.end - cue.start) / TICKS
        if seconds < 0.5:
            issues.append((cue.id, .5 - seconds, QcIssue("QC010", "warning", f"caption {cue.id} lasts {seconds:.2f}s (< 0.5s)", cue.start)))
        if cue.start < latest_end:
            issues.append((cue.id, (latest_end - cue.start) / TICKS, QcIssue("QC011", "warning", f"caption {cue.id} overlaps another caption", cue.start)))
        latest_end = max(latest_end, cue.end)
        han = len(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff]", cue.text))
        if seconds > 0 and han / seconds > 9:
            issues.append((cue.id, han / seconds - 9, QcIssue("QC012", "warning", f"caption {cue.id} has {han / seconds:.1f} Han characters/s (> 9)", cue.start)))
    return issues


def _stderr(cmd: list[str]) -> str:
    return capture_text(cmd).stderr


def _loudness(video: Path, bin_path: str) -> dict:
    err = _stderr(
        [
            bin_path,
            "-hide_banner",
            "-i",
            str(video),
            "-af",
            "loudnorm=I=-14:TP=-1:LRA=11:print_format=json",
            "-f",
            "null",
            "-",
        ]
    )
    matches = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", err, re.S)
    if not matches:
        return {}
    try:
        data = json.loads(matches[-1])
    except json.JSONDecodeError:
        return {}
    return {
        "lufs": float(data.get("input_i") or 0),
        "true_peak": float(data.get("input_tp") or 0),
        "lra": float(data.get("input_lra") or 0),
    }



def _spans(err: str, duration: float = 1e9) -> list[tuple[float, float]]:
    """(start, end) of each blackdetect / freezedetect event in ffmpeg's log.
    A freeze that lasts until the end has no freeze_end; it runs to `duration`."""
    spans = [(float(a), float(b)) for a, b in re.findall(r"black_start:\s*([0-9.]+)\s+black_end:\s*([0-9.]+)", err)]
    starts = [float(x) for x in re.findall(r"freeze_start:\s*([0-9.]+)", err)]
    ends = [float(x) for x in re.findall(r"freeze_end:\s*([0-9.]+)", err)]
    spans += [(a, ends[i] if i < len(ends) else duration) for i, a in enumerate(starts)]
    return spans


def _span_events(video: Path, bin_path: str, vf: str, duration: float) -> list[tuple[float, float]]:
    return _spans(_stderr([bin_path, "-hide_banner", "-i", str(video), "-vf", vf, "-an", "-f", "null", "-"]), duration)


def _silences(video: Path, bin_path: str) -> list[float]:
    err = _stderr(
        [
            bin_path,
            "-hide_banner",
            "-i",
            str(video),
            "-af",
            "silencedetect=n=-40dB:d=2",
            "-f",
            "null",
            "-",
        ]
    )
    return [float(x) for x in re.findall(r"silence_start: ([0-9.]+)", err)]


def run_qc(video: str | Path, tl: Timeline | None = None) -> QcReport:
    video = Path(video)
    bin_path = which("ffmpeg")
    data = ffprobe_json(video)
    fmt = data.get("format", {})
    duration = float(fmt.get("duration") or 0)
    video_stream = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    audio_stream = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), {})

    issues: list[QcIssue] = []
    metrics: dict = {
        "duration_s": round(duration, 3),
        "width": video_stream.get("width"),
        "height": video_stream.get("height"),
        "has_audio": bool(audio_stream),
    }

    if tl is not None and tl.duration_ticks > 0:
        expected = ticks_to_sec(tl.duration_ticks)
        metrics["expected_s"] = round(expected, 3)
        drift = abs(duration - expected) / max(expected, 0.001)
        metrics["duration_drift"] = round(drift, 4)
        if drift > 0.05:
            issues.append(
                QcIssue("QC001", "warning", f"duration {duration:.2f}s vs expected {expected:.2f}s")
            )

    intentional_silence = bool(tl and tl.intentional_silence and not tl.audio_clips())
    if intentional_silence:
        metrics["intentional_silence"] = True
    if audio_stream and not intentional_silence:
        loud = _loudness(video, bin_path)
        metrics.update({f"loudness_{k}": v for k, v in loud.items()})
        if loud and loud["lufs"] == float("-inf"):
            issues.append(QcIssue("QC004", "error", "no sound at all (no voice, music or ambient track)"))
        elif loud:
            if abs(loud["lufs"] - (-14.0)) > 1.0:
                issues.append(
                    QcIssue("QC004", "error", f"loudness {loud['lufs']:.1f} LUFS (target -14)")
                )
            if loud["true_peak"] > -1.0:
                issues.append(
                    QcIssue("QC005", "error", f"true peak {loud['true_peak']:.1f} dBTP > -1")
                )
        silences = _silences(video, bin_path)
        metrics["silence_starts"] = [round(s, 2) for s in silences]
        if silences:
            issues.append(
                QcIssue("QC006", "warning", f"{len(silences)} silence gap(s) > 2s")
            )

    still_spans = []
    if tl is not None:
        # image clips (photos, text and quote cards) are static by design, and cards use a dark
        # background; black/freeze inside them is intended, not a broken shot
        for _track, clip in tl.video_clips():
            if clip.kind == "image":
                a = ticks_to_sec(clip.tl_start)
                still_spans.append((a - 0.1, a + ticks_to_sec(clip.tl_dur) + 0.1))

    def outside_stills(a: float, b: float) -> float:
        """Seconds of [a, b) not covered by a still clip (dark cards and photos are intended)."""
        covered, cur = 0.0, a
        for sa, sb in sorted(still_spans):
            lo, hi = max(cur, sa), min(b, sb)
            if hi > lo:
                covered += hi - lo
                cur = max(cur, hi)
        return max(0.0, (b - a) - covered)

    black = [a for a, b in _span_events(video, bin_path, "blackdetect=d=0.2:pix_th=0.10", duration) if outside_stills(a, b) > 0.2]
    metrics["black_starts"] = [round(s, 2) for s in black]
    if black:
        issues.append(QcIssue("QC002", "error", f"{len(black)} black segment(s) > 0.2s"))

    freeze = [a for a, b in _span_events(video, bin_path, "freezedetect=n=0.001:d=1.5", duration) if outside_stills(a, b) > 1.5]
    metrics["freeze_starts"] = [round(s, 2) for s in freeze]
    if freeze:
        issues.append(QcIssue("QC003", "error", f"{len(freeze)} frozen segment(s) > 1s"))

    if tl is not None:
        metrics["clips"] = sum(len(t.clips) for t in tl.tracks)
        metrics["captions"] = len(tl.captions.cues)
        issues.extend(_caption_readability(tl))
        for cue in tl.captions.cues:
            max_chars = tl.captions.style.max_chars_per_line * tl.captions.style.max_lines
            if len(cue.text) > max_chars:
                issues.append(
                    QcIssue(
                        "QC007",
                        "error",
                        f"caption {cue.id} has {len(cue.text)} chars > {max_chars}",
                        cue.start,
                    )
                )
        seen: list[tuple[str, int, int]] = []
        for _track, clip in tl.video_clips():
            # reusing a still photo is normal; only repeated stretches of video are duplicates
            if not clip.asset_id or not clip.src_out or clip.kind == "image":
                continue
            for asset_id, src_in, src_out in seen:
                if asset_id == clip.asset_id and clip.src_in < src_out and src_in < (clip.src_out or 0):
                    issues.append(
                        QcIssue(
                            "QC009",
                            "warning",
                            f"overlapping source ranges on {asset_id} ({clip.id})",
                            clip.tl_start,
                        )
                    )
            seen.append((clip.asset_id, clip.src_in, clip.src_out or 0))

    status = "fail" if any(i.severity == "error" for i in issues) else (
        "warn" if issues else "pass"
    )
    return QcReport(status=status, issues=issues, metrics=metrics)
