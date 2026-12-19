"""A disk-backed, local project. Every new render gets its own media directory."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from collections import Counter
from contextlib import contextmanager, suppress
from pathlib import Path
from tempfile import TemporaryDirectory

from va.activity import Job
from va.analysis.assets import kind_of
from va.answers import apply_answers, draft_text, legacy_draft
from va.creative import DRAFT_NAME, clean_note, is_creative
from va.media.ffmpeg import ffmpeg
from va.studio import conversation, library
from va.studio.recovery import adapt_fork, inspect_run, record_story_answer, redrawable_shots
from va.studio.storage import ProjectLocations

DELIVERY_MESSAGES = {
    "visual_gaps": "有画面缺口，请回到分镜补齐",
    "missing_voice": "有未完成的旁白，请检查配音设置和录音",
    "open_review_questions": "请在审片页的「待确认」中回答问题并提交",
    "review_incomplete": "自动审片未核对全部终版画面，请提交反馈让剪辑师复核",
    "source_audio_mismatch": "同期声与原片不一致，请核对入点或换回原镜头",
    "qc_failed": "全清影片未通过技术检查，可另存待复核草稿查看报告",
    "loudness_unverified": "无法验证声音响度，请检查音频与 FFmpeg",
    "frame_count_drift": "成片帧数不符",
    "frame_rate_drift": "成片帧率不符",
    "media_format": "输出格式与预期不符",
}

ACTIONS = {"local", "understand", "answers", "script", "replan", "redraw", "render", "revise", "deliver", "restore"}

# Older browser windows only use these markers. Never forward lines from job.log.
_PROGRESS = {
    "materials": "[1/4]", "story": "[2/4]", "perspectives": "[3/4]", "compare": "[3/4]",
    "directions": "[4/4]", "report": "[4/4]", "script": "plan:", "shots": "plan:",
    "visuals": "sourcing:", "assemble": "animatic:", "review": "review:", "quality": "review:",
}

# Match known failure classes locally. A provider response or FFmpeg diagnostic
# can contain arbitrary text, keys, and paths, so only send our own wording.
_MISSING_PICTURE = "有镜头缺少画面，请回到分镜补充或替换素材。"
_UNFINISHED_ART = "有动画没能画好，请重写分镜或更换画面。"
_REDRAW_FAILED = "这次没能补好动画，已保留原分镜。可以再试一次，或为这些镜头换画面。"
_JOB_LOG_HINT = "详情见项目内的 job.log。"
_JOB_ERRORS = (
    (r"submission uncertain", "生成请求可能已提交，请先在服务平台查看任务，避免重复计费。"),
    (r"qc=fail", "影片未通过质量检查，请查看预览和检查报告。"),
    (r"^production check: decision$", "请先回答剪辑师的问题。"),
    (r"^production check: (recording|sound)$", "这版缺少可用的声音，请检查分镜或补入带声音的原片。"),
    (r"^production check: budget$", "配音后镜头变长，画面估价已更新。请重新查看估价，尚未生成画面。"),
    (r"^production check: illustration$", _UNFINISHED_ART),
    (r"^production check: (motion|footage)$", _MISSING_PICTURE),
    (r"unusable shot|visual_gaps", _MISSING_PICTURE),
    (r"no space left|disk full|磁盘空间不足", "磁盘空间不足，请腾出空间后重试。"),
    (r"insufficient[_ -](quota|balance|credit)|exceeded your current quota|余额不足|额度不足|HTTP 402",
     "服务账户的余额或额度不足，请到服务平台确认。"),
    (r"HTTP (Error )?429|rate[_ -]?limit|too many requests|限流|请求过于频繁",
     "请求过于频繁，请稍等一会儿再试。"),
    (r"timed out|timeout(?!\s*=)|request gave up|HTTP (408|504)|超时", "服务响应超时，请检查网络后重试。"),
    (r"HTTP (Error )?40[13]|API_KEY|invalid api key|authentication failed|密钥无效",
     "服务未授权，请在设置中检查密钥和模型权限。"),
    (r"VA_LLM_MODEL|model[_ -]not[_ -]found|HTTP 404|模型不存在", "找不到所选模型，请在高级设置中检查服务地址和模型名称。"),
    (r"request failed|URLError|ConnectionError|HTTP 5\d\d", "暂时无法连接在线服务，请检查网络或稍后再试。"),
    (r"empty plan|编剧未提供有效段落|分镜没有可剪的镜头", "未能生成可用的分镜，请调整创作要求后重试。"),
    (r"no such file|cannot read duration|invalid data found|无法读取|无法解码|素材没有可预览",
     "无法读取项目文件，请检查素材是否完整、能否正常打开。"),
)


def _job_error(log: Path) -> str:
    hint = "本次制作未完成。"
    try:
        with log.open("rb") as stream:
            stream.seek(max(0, os.fstat(stream.fileno()).st_size - 8192))
            lines = stream.read(8192).decode("utf-8", errors="replace").splitlines()
        hint = next((message for line in reversed(lines[-8:]) for pattern, message in _JOB_ERRORS
                     if re.search(pattern, line, re.I)), hint)
        if hint == "本次制作未完成。" and any(
                re.match(r"^(?:revision r\d+|animatic): .*\bqc=fail\b", line) for line in lines):
            hint = "影片未通过质量检查，请查看预览和检查报告。"
    except OSError:
        pass
    return hint + _JOB_LOG_HINT


def load(path: Path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default


def save(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def _check_budget(state, body):
    """A second open window must not restore an older budget silently."""
    current = state.get("options", {}).get("limit_cny", 0)
    if "expectedLimitCny" in body and body["expectedLimitCny"] != current:
        raise ValueError("这支影片的画面预算已更新，请刷新页面后确认。")


def _amount(value):
    if (type(value) not in (int, float) or not 0 <= value <= 1e9
            or round(value, 2) != value):
        raise ValueError("请填写有效的人民币金额，最多两位小数。")
    return value


def _project_options(values):
    """Keep the visual budget and speech choices separate from provider settings."""
    if (not isinstance(values, dict) or set(values) != {"limit_cny", "asr", "voice"}
            or type(values["asr"]) is not bool or type(values["voice"]) is not bool
            or type(values["limit_cny"]) not in (int, float) or not 0 <= values["limit_cny"] <= 1e9):
        raise ValueError("请检查画面预算、语音转文字和配音设置。")
    return dict(values)


def _next(directory: Path) -> str:
    return f"{max((int(p.name) for p in directory.glob('*') if p.name.isdecimal()), default=0)+1:03d}"


def _cards(run):
    files = (run / "cards").glob("a*.json")
    return {row["id"]: row for row in (load(p) for p in files)
            if not row.get("error") and not is_creative(run, row.get("path"))}


def _chat(p, run):
    chat = load(p / "conversation.json")
    if chat and clean_note(chat["brief"]) != chat["brief"] and legacy_draft(run):
        chat["brief"] = clean_note(chat["brief"])
    return chat


def _fork(run: Path, *, revision=False) -> Path:
    """Copy analysed inputs, including media owned by *any* older run.

    Uploaded materials and supplements live at project level and stay shared.
    A regenerated script must start without the previous edit, QC or review.
    """
    target = run.parent / _next(run.parent)
    target.mkdir()

    def relocate(data):
        if isinstance(data, list):
            return [relocate(item) for item in data]
        if not isinstance(data, dict):
            return data
        for key, value in data.items():
            if (key in ("path", "preview", "source_path") and isinstance(value, str) and value
                    and "://" not in value and kind_of(Path(value))):
                src = Path(value)
                if not src.is_absolute():
                    src = run / src
                src = src.resolve()
                if src.is_relative_to(run.parent):
                    if not src.is_file() and key == "preview":
                        data[key] = None
                        continue
                    if src.parent == run / "m3/voice" and revision:
                        dest = target / "m3/voice" / src.name
                    else:
                        bucket = hashlib.sha256(str(src).encode()).hexdigest()[:20]
                        dest = target / "inputs" / bucket / src.name
                    if not dest.exists():
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(src, dest)
                    data[key] = str(dest)
                else:
                    data[key] = str(src)
            else:
                data[key] = relocate(value)
        return data

    try:
        draft = legacy_draft(run)
        if (run / "thumbs").is_dir():
            shutil.copytree(run / "thumbs", target / "thumbs")
        patterns = ["*.json", "cards/a*.json"]
        if revision:
            patterns += ["m3/*.json", "m3/sourced/sourcing.json", "m3/voice/*.mp3",
                         "m3/revisions/r*/*.json", "m3/revisions/r*/task.txt"]
        for pattern in patterns:
            for src in run.glob(pattern):
                dest = target / src.relative_to(run)
                dest.parent.mkdir(parents=True, exist_ok=True)
                if src.suffix == ".json":
                    data = load(src)
                    if draft and src == run / "cards/a1.json":
                        continue
                    if draft and src.name in ("brief.json", "brief.locked.json"):
                        fields = data.setdefault("fields", {})
                        if "creative_note" in fields:
                            field = fields["creative_note"]
                            field["value"] = clean_note(field.get("value"))
                        elif src.name == "brief.json":
                            if text := draft_text(draft):
                                fields["creative_note"] = dict(value=text, source="user", locked=True, confidence=1)
                    save(dest, relocate(data))
                else:
                    shutil.copyfile(src, dest)
    except Exception:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return target


def _previews(run, pick=None):
    for aid, card in _cards(run).items():
        if (pick and pick != aid) or card["kind"] not in ("image", "video"):
            continue
        dest = run / "thumbs" / (aid + ".jpg")
        dest.parent.mkdir(exist_ok=True)
        try:
            ffmpeg(["-v", "error", "-i", card["path"], "-frames:v", "1",
                    "-vf", "scale=320:200:force_original_aspect_ratio=decrease", "-q:v", "3", str(dest)], timeout=30)
        except (RuntimeError, subprocess.SubprocessError):
            continue


def _graphic_layout(visual: dict, change: dict, cards: dict) -> None:
    """Validate artwork separately from the shot's primary picture."""
    layout = change.get("layout", visual.get("layout"))
    if layout in ("", None):
        visual.pop("layout", None)
        visual.pop("art_asset", None)
        return
    if layout not in ("poster", "photo"):
        raise ValueError("版式无效，请选择标准版、彩印动排或实景叠字。")
    from va.sourcing.graphic import supported
    if not supported(visual):
        raise ValueError("此版式仅支持标题、单值计数、点阵和两至三项的条形图。")
    art = change.get("art_asset", visual.get("art_asset"))
    if art in ("", None):
        if layout == "photo":
            raise ValueError("实景叠字需要选择一张项目图片作为底图。")
        visual.pop("art_asset", None)
    elif not isinstance(art, str) or cards.get(art, {}).get("kind") != "image":
        raise ValueError("请从当前项目中选择有效图片作为配图或底图。")
    else:
        visual["art_asset"] = art
    visual["layout"] = layout


def _editable_plan(run: Path) -> tuple[dict | None, set[str]]:
    """Present and edit the same recovered shots, leaving the saved version intact."""
    plan = load(run / "m3/plan.json")
    if not plan or plan.get("direction_id") == "local" or (run / "m3/animatic.mp4").exists():
        return plan, set()
    from va.agent.planner import repair_visuals

    return plan, repair_visuals(plan)


def _board(run: Path, edits: list[dict], *, base=None) -> dict:
    """Only allow edits to presentation fields and sources that belong to this project."""
    from va.media.captions import PRODUCTION_NOTE

    plan = base if base is not None else _editable_plan(run)[0]
    candidates = {r["id"]: r for r in plan["lines"]}
    shots = []
    used_ids = set()
    replaced_drawings = set()
    cards = _cards(run)
    if not isinstance(edits, list) or not edits:
        raise ValueError("至少保留一个镜头。")
    local = plan.get("direction_id") == "local"
    for change in edits:
        lid = change.get("id")
        line = copy.deepcopy(candidates.get(lid))
        # A local shot can be split, or repeated with a different in point.
        if local and not line and re.fullmatch(r"l[0-9]+", lid or ""):
            line = copy.deepcopy(candidates.get(change.get("copy_of")))
            if line:
                line["id"] = lid
        if not line or lid in used_ids:
            raise ValueError("镜号已改变或重复，请刷新分镜。")
        used_ids.add(lid)
        for field in ("narration", "caption"):
            if field in change:
                value = str(change[field]).strip()
                if value and PRODUCTION_NOTE.search(value):
                    raise ValueError("请将制作备注移出字幕与旁白。")
                line[field] = value
        original_duration = float(line["est_sec"])
        duration = float(change.get("est_sec", original_duration))
        if not math.isfinite(duration) or duration < .04:
            raise ValueError("镜头时长至少为一帧。")
        # A video cut and its original audio share the output frame clock.
        if local:
            duration = math.ceil(duration*25 - 1e-6) / 25
        line["est_sec"] = duration
        aid = change.get("asset")
        v = line["visual"]
        if aid:
            card = cards.get(aid, {})
            if card.get("kind") not in ("image", "video"):
                raise ValueError("请从当前项目选择已有的图片或视频。")
            if line.pop("art_error", None) or (
                    v.get("template") == "illustration" and "program" in (v.get("params") or {})):
                replaced_drawings.add(lid)
            if v.get("type") != "user" or aid != v.get("asset"):
                v = line["visual"] = {"type": "user", "asset": aid}
                line["shot_role"] = "footage"
                line["camera"] = {"motion": "hold", "focus": [.5, .5], "zoom": 1}
            if card["kind"] == "video":
                start = float(change.get("in", v.get("in", 0)))
                end = float(card.get("meta", {}).get("duration_s") or start + duration)
                # An unchanged online board carries an independent source out
                # point. The slot can include narration that bridges the next cut.
                keep = (not local and v.get("out") is not None and duration == original_duration
                        and start == float(v.get("in", 0)))
                out_point = float(v["out"]) if keep else start + duration
                if not 0 <= start < out_point <= end + .040001 or start >= end:
                    raise ValueError(f"{line['id']} 的截取范围超出视频（原片 {end:.2f} 秒）。")
                if local:
                    frames = min(round(duration*25), math.floor((end-start)*25 + 1e-6))
                    if frames < 1:
                        raise ValueError(f"{line['id']} 的截取范围不足一帧。")
                    duration = line["est_sec"] = frames/25
                v.update({"in": start, "out": min(end, out_point if keep else start + duration)})
        prior_art = v.get("art_asset")
        _graphic_layout(v, change, cards)
        if v.get("art_asset") != prior_art:
            # A crop belongs to one image. Explicit edits below apply to the new one.
            line.setdefault("camera", {}).update(focus=[.5, .5], zoom=1)
        image_title = (v.get("type") == "ai_image" and isinstance(v.get("headline"), str)
                       and bool(v["headline"].strip()))
        if "headline" in change and not image_title:
            raise ValueError("只能修改已有的画面标题。")
        if image_title:
            headline = change.get("headline", v["headline"])
            if not isinstance(headline, str) or len(headline.strip()) > 20:
                raise ValueError("画面标题请控制在 20 字以内。")
            headline = headline.strip()
            if not headline:
                v.pop("headline")
                v.pop("theme", None)
            else:
                if PRODUCTION_NOTE.search(headline):
                    raise ValueError("请将制作备注移出画面标题。")
                v["headline"] = " ".join(headline.split())
                if "theme" in change:
                    if change["theme"] not in ("cinema", "paper", "studio"):
                        raise ValueError("请选择有效的画面标题样式。")
                    v["theme"] = change["theme"]
        if v.get("type") == "text_card" and "text" in change:
            text = str(change["text"]).strip()
            if not text or PRODUCTION_NOTE.search(text):
                raise ValueError("请填写希望在片中显示的标题。")
            v["text"] = text
        if v.get("type") in ("text_card", "quote_card", "animation"):
            if change.get("theme") in ("cinema", "paper", "studio"):
                v["theme"] = change["theme"]
            if v.get("type") == "text_card":
                for key in ("kicker", "translation", "highlight"):
                    if key not in change:
                        continue
                    content = str(change[key]).strip()
                    if content and PRODUCTION_NOTE.search(content):
                        raise ValueError("请将制作备注移出观众看到的文字。")
                    if key == "highlight" and content and content not in v.get("text", ""):
                        raise ValueError("请确保重点词出现在标题原文里。")
                    v["focus" if key == "highlight" else key] = content
        if change.get("motion") in ("hold", "push", "pull", "pan_left", "pan_right"):
            line.setdefault("camera", {})["motion"] = change["motion"]
        can_frame = v.get("type") == "user" or bool(v.get("art_asset"))
        if "focus" in change and can_frame:
            focus = change["focus"]
            if not (isinstance(focus, list) and len(focus) == 2 and all(
                type(x) in (int, float) and 0 <= x <= 1 for x in focus)):
                raise ValueError("请选择画面内的主体位置。")
            line.setdefault("camera", {})["focus"] = focus
        if "zoom" in change and can_frame:
            try:
                scale = float(change["zoom"])
            except (TypeError, ValueError, OverflowError):
                raise ValueError("照片放大倍数应在 1 到 3 之间。") from None
            if isinstance(change["zoom"], bool) or not 1 <= scale <= 3:
                raise ValueError("照片放大倍数应在 1 到 3 之间。")
            line.setdefault("camera", {})["zoom"] = scale
        if change.get("transition") in ("cut", "dissolve"):
            line["transition"] = change["transition"]
        if change.get("music") in ("full", "soft", "out", "none"):
            line.setdefault("sound", {})["music"] = change["music"]
        if local:
            card = cards.get(v.get("asset"), {})
            live = plan.get("keep_original") and card.get("kind") == "video" and card.get("meta", {}).get("has_audio")
            sound = line.setdefault("sound", {})
            sound["ambience"] = "source" if live else "none"
            if plan.get("music", {}).get("enabled") is False:
                sound["music"] = "none"
            line["viewer_task"] = card.get("name") or v.get("text", "")
        shots.append(line)
    if local:
        plan["intentional_silence"] = all(
            row["sound"]["ambience"] == "none" and row["sound"].get("music") in ("none", "out")
            for row in shots)
        if shots[0]["visual"].get("type") == "text_card":
            plan["title"] = shots[0]["visual"]["text"]
    plan["lines"] = shots
    if replaced_drawings:
        plan["issues"] = [issue for issue in plan.get("issues", [])
                          if issue.get("line") not in replaced_drawings
                          or issue.get("code") not in ("NEEDS_FOOTAGE", "ART_REVIEW", "PROGRAM_REVIEW")]
    return plan


def _local_changes(run, plan, ops):
    """Run conversational changes through the ordinary board validation too."""
    from va.agent.finishing import time_shots

    plan = conversation.local_plan(plan, list(_cards(run).values()), ops)
    edits = []
    for row in plan["lines"]:
        v = row["visual"]
        change = {"id": row["id"], "caption": row.get("caption", "")}
        if v.get("type") == "user":
            change["asset"] = v["asset"]
        elif v.get("type") == "text_card":
            change["text"] = v["text"]
        edits.append(change)
    plan = _board(run, edits, base=plan)
    # This edit sets the new target. time_shots compares against it while
    # computing issues, so don't compare a recut to the previous duration.
    plan["target_s"] = sum(row["est_sec"] for row in plan["lines"])
    time_shots(plan, {}, fps=25)
    plan["target_s"] = plan["total_s"]
    return plan


def _redraw_plan(run: Path, info: dict, body: dict) -> dict:
    """The confirmed IDs must exactly cover the still-empty shots in the submitted edit."""
    from va.agent.planner import story_question

    if (info.get("mode") != "online" or info.get("stage") != "board"
            or info.get("archived") or (run / "m3/animatic.mp4").exists()):
        raise ValueError("请回到当前分镜再重画动画。")
    original, _ = _editable_plan(run)
    if not original or not original.get("lines"):
        raise ValueError("请先生成分镜。")
    if story_question(original):
        raise ValueError("请先回答剪辑师的问题。")
    edits = body.get("lines")
    if not isinstance(edits, list) or any(
        not isinstance(row, dict) or not isinstance(row.get("id"), str) for row in edits
    ):
        raise ValueError("请确认需要重画的分镜。")
    plan = _board(run, edits, base=original)
    ids = redrawable_shots(run, plan)
    chosen = body.get("shots")
    if (not ids or not isinstance(chosen, list) or not all(isinstance(s, str) for s in chosen)
            or len(chosen) != len(ids) or set(chosen) != set(ids)):
        raise ValueError("需要重画的镜头已变化，请重新确认。")
    plan["total_s"] = round(sum(row["est_sec"] for row in plan["lines"]), 3)
    return plan


def _sync_local_brief(run, plan):
    # An old "no music" lock otherwise silently cancels the new score.
    data = load(run / "brief.json")
    music = plan.get("music", {})
    mood = "none" if music.get("enabled") is False else music.get("mood", "uploaded")
    width, height = plan["frame_size"]
    aspect = "1:1" if width == height else "9:16" if width < height else "16:9"
    for key, value in (("music", mood), ("duration_s", plan["target_s"]), ("platform", aspect)):
        data["fields"][key]["value"] = value
    save(run / "brief.json", data)


def _suggestion(run):
    """Expose one-click delegation only for a complete, valid set of defaults."""
    from va.answers import DIRECTION_DURATION, direction_seconds, follow_duration, resolve_direction
    from va.core.brief import Question

    choices = load(run / "directions.json", {})
    selected = resolve_direction(choices, "auto")
    if selected is None:
        return None
    result = {"name": str(selected.get("name") or "推荐方向"),
              "logline": str(selected.get("logline") or ""), "answers": None}
    duration = direction_seconds(selected.get("duration_s"))
    if duration is not None:
        result["duration_s"] = duration
    answers = {"direction": "auto"}
    questions = load(run / "questions.json")
    if not isinstance(questions, list):
        return result
    for raw in questions:
        try:
            q = Question.model_validate(raw)
        except ValueError:
            return result
        options = [o for o in q.options if o.id == q.default]
        if (not q.allow_delegate or q.status != "open" or not q.default.strip() or not q.id.strip()
                or q.id in answers or q.id in ("creative_note", "__proto__") or len(options) != 1
                or not options[0].label.strip()):
            return result
        answers[q.id] = {"delegate": True}
        if follow_duration(q, choices):
            answers[q.id]["option_id"] = DIRECTION_DURATION
    result["answers"] = answers
    return result


class Workspace:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.locations = ProjectLocations(self.root)
        self.lock = threading.RLock()
        self.active = set()
        self._writers = Counter()
        self.processes = {}
        self._jobs = {}
        self._covers = None
        # External drives may reconnect after startup. Recover each interrupted
        # project on first access, never a live job when changing destinations.
        self._recover = self._ids()
        for pid in tuple(self._recover):
            with suppress(OSError, ValueError):
                self.project(pid)

    def _ids(self):
        return self.locations.external.keys() | {
            p.name for p in self.root.iterdir() if re.fullmatch("[0-9a-f]{12}", p.name)
        }

    def project(self, pid):
        if not isinstance(pid, str) or not re.fullmatch("[0-9a-f]{12}", pid):
            raise ValueError("找不到此项目。")
        with self.lock:
            base = self.locations.checked(self.locations.external.get(pid, self.root))
            p = base / pid
            path = p / "project.json"
            if library.linked(p) or library.linked(path) or not path.is_file() or p.is_mount():
                raise ValueError("找不到此项目。")
            if pid in self._recover:
                self._recover_project(p)
                self._recover.remove(pid)
            return p

    @staticmethod
    def _recover_project(p):
        path = p / "project.json"
        meta = load(path)
        if not isinstance(meta, dict) or meta.get("id") != p.name:
            raise ValueError("找不到此项目。")
        if meta.get("busy"):
            meta.update(busy="", error="上一次任务中断。已保留输入和完成的版本，可重试。")
            save(path, meta)
        if library.linked(p / "conversation.json"):
            return
        history = load(p / "conversation.json")
        if history and (history.get("pending") or "submitted" in history):
            history.pop("submitted", None)
            history.update(pending=False, proposals=[])
            conversation.message(history, meta, "上次讨论已中断，要求已保留。请再发一句补充以重新整理。")
            save(p / "conversation.json", history)

    def _editable(self, p):
        if load(p / "project.json").get("archived"):
            raise ValueError("项目已归档，请先恢复项目。")

    def archive(self, pid, body):
        if not isinstance(body, dict) or set(body) != {"archived"} or type(body["archived"]) is not bool:
            raise ValueError("请选择归档或恢复。")
        with self.lock:
            p = self.project(pid)
            info = load(p / "project.json")
            if pid in self.active or info.get("busy") or load(p / "conversation.json", {}).get("pending"):
                raise ValueError("请等制作或对话完成后再归档。")
            info.update(archived=body["archived"], time=time.time())
            save(p / "project.json", info)
        return {"archived": body["archived"]}

    @contextmanager
    def _writing(self, pid):
        # Uploads and model calls release the workspace lock during I/O.
        with self.lock:
            p = self.project(pid)
            self._writers[pid] += 1
        try:
            yield p
        finally:
            with self.lock:
                self._writers[pid] -= 1
                if not self._writers[pid]:
                    del self._writers[pid]

    def delete(self, pid, body):
        if not isinstance(body, dict) or set(body) != {"run", "name", "confirm"} or body["confirm"] is not True:
            raise ValueError("请先确认要删除的项目。")
        with self.lock:
            p = self.project(pid)
            info = load(p / "project.json")
            if (info.get("id") != pid or info["run"] != body["run"] or info["name"] != body["name"]
                    or p.resolve().parent != self.locations.external.get(pid, self.root)):
                raise ValueError("项目已更新，请刷新后再确认删除。")
            if pid in self.active or info.get("busy") or self._writers[pid]:
                raise ValueError("请等制作、上传或对话完成后再删除。")
            # Inspect the entire tree first. A linked directory or mount could
            # otherwise cross into an original media folder outside this project.
            directories = [p]
            while directories:
                folder = directories.pop()
                if folder.is_mount() or not os.access(folder, os.W_OK | os.X_OK):
                    raise ValueError("无法删除项目，请检查项目文件夹和访问权限。")
                with os.scandir(folder) as entries:
                    for entry in entries:
                        if entry.is_symlink() or entry.is_junction():
                            raise ValueError("项目内有链接，请移除链接后再删除。")
                        if entry.is_dir(follow_symlinks=False):
                            directories.append(Path(entry.path))
            if load(p / "conversation.json", {}).get("pending"):
                raise ValueError("请等对话结束后再删除。")
            try:
                shutil.rmtree(p)
            except OSError:
                # On Windows an open movie can block removal after other files
                # have gone. Preserve the project entry so deletion is retryable.
                if p.is_dir() and not (p / "project.json").exists():
                    save(p / "project.json", info)
                raise ValueError("删除未完成。请关闭正在使用的项目文件，检查剩余内容后重试。") from None
            self.locations.forget(pid)
            return {"deleted": True}

    def storage(self, pid):
        p = self.project(pid)
        return library.storage(p, load(p / "project.json")["name"])

    def reveal(self, pid, body):
        return library.reveal(self.project(pid), body)

    def cover(self, pid):
        with self.lock:
            p = self.project(pid)
            run = load(p / "project.json")["run"]
            if self._covers is None:
                self._covers = TemporaryDirectory(prefix="opendeo-covers-")
        return library.cover(p, run, Path(self._covers.name))

    def create(self, name, options=None):
        defaults = {} if options is None else {"options": _project_options(options)}
        with self.lock:
            base = self.locations.checked(self.locations.current)
            pid = uuid.uuid4().hex[:12]
            if pid in self.locations.external or (self.root / pid).exists():
                raise ValueError("创建项目时遇到重名，请重试。")
            folder = base / pid
            # mkdir must be exclusive and non-recursive. Never recreate a
            # missing mount point or overwrite a pre-existing project folder.
            folder.mkdir()
            try:
                (folder / "materials").mkdir()
                save(folder / "project.json", {**defaults, "id": pid, "name": str(name).strip()[:100] or "未命名项目",
                     "stage": "import", "time": time.time(), "run": "001", "busy": "", "error": "", "mode": "", "archived": False})
                self.locations.register(pid)
            except Exception:
                with suppress(OSError):
                    (folder / "project.json").unlink(missing_ok=True)
                    (folder / "materials").rmdir()
                    folder.rmdir()
                raise
            return self.state(pid)

    def save_brief(self, pid, body):
        """Replace the local idea without asking the editor or queueing an edit."""
        text = body.get("text")
        if not isinstance(text, str) or len(text) > 24000 or "\0" in text:
            raise ValueError("请填写不超过 24000 字的想法。")
        with self.lock:
            p = self.project(pid)
            self._editable(p)
            info = load(p / "project.json")
            if info["run"] != body.get("run"):
                raise ValueError("项目版本已更新，请刷新后再保存。")
            if pid in self.active or info.get("busy") or info["stage"] != "import":
                raise ValueError("分析已开始，请在选择方向时修改「我的想法」。")
            path = p / "conversation.json"
            chat = load(path) or conversation.empty()
            # Supersede the old import proposals, not the user's transcript.
            chat.update(brief=text.strip(), draft=True, todo=[], proposals=[], pending=False,
                        turn=uuid.uuid4().hex, history_from=len(chat["messages"]), settings={})
            save(path, chat)
            return conversation.public(chat)

    def list(self):
        with self.lock:
            projects = []
            for pid in self._ids():
                try:
                    f = self.project(pid) / "project.json"
                    info = load(f)
                except (OSError, ValueError):
                    continue
                if not isinstance(info, dict) or info.get("id") != pid:
                    continue
                info.setdefault("archived", False)
                info["hasCover"] = library.has_cover(f.parent, info.get("run"))
                projects.append(info)
            return sorted(projects, key=lambda m: -m["time"])

    def library_summary(self):
        with self.lock:
            projects = self.list()
            # An unavailable drive leaves an entry in our index. Ignore any
            # other directories, including projects owned by other libraries.
            missing = self.locations.external.keys() - {p["id"] for p in projects}
            return {"projects": projects, "unavailableCount": len(missing), "root": str(self.locations.current)}

    def chat(self, pid, body, *, editor_only=False):
        with self._writing(pid) as p:
            return self._chat(p, body, editor_only)

    def _chat(self, p, body, editor_only):
        pid = p.name
        path = p / "conversation.json"
        with self.lock:
            self._editable(p)
            state = self.state(pid)
            if body.get("run") not in (None, state["run"]):
                raise ValueError("项目版本已更新，请刷新后再发送。")
            chat = _chat(p, p / "runs" / state["run"]) or conversation.empty()
            # Studio only accepts an editor conversation once a direction is saved.
            # Older clients also used this endpoint to store their initial idea locally.
            preparing = state["stage"] in ("import", "direction") or state["busy"] == "answers"
            if editor_only and preparing:
                legacy = body.get("text")
                if (not state["busy"] and state["stage"] == "import" and body.get("online") is False
                        and not body.get("refresh") and not body.get("discard")
                        and isinstance(legacy, str) and legacy.strip()):
                    if not path.exists():
                        return self.save_brief(pid, {"run": state["run"], "text": legacy})
                    if legacy.strip() == chat["brief"]:
                        return state["conversation"]
                if (state["busy"] or body.get("refresh") is not True
                        or body.get("text") or body.get("discard") or body.get("online")):
                    raise ValueError("请先确认剪辑方向，再给剪辑师留言。")
            if body.get("discard") is True:
                conversation.discard(chat, state)
                save(path, chat)
                return conversation.public(chat)
            if not state["busy"]:
                _check_budget(state, body)
            conversation.receive(chat, state, body)
            if body.get("at_s") is not None and body.get("refresh") is not True:
                # A real timestamp refers to the rendered cut, including L-cuts
                # and inserts. Reject out-of-range feedback before queueing it.
                timeline = p / "runs" / state["run"] / "m3/animatic.json"
                if timeline.exists():
                    from va.core.models import Timeline
                    from va.revise import _line_at

                    line = _line_at(Timeline.model_validate(load(timeline)["timeline"]), body["at_s"])
                    if line is None:
                        raise ValueError("请在画面内重新选择时间。")
                    chat["todo"][-1] = dict(chat["todo"][-1], line=line)
                elif state.get("busy"):
                    raise ValueError("当前还没有可以定位的预览。")
            if body.get("refresh") is True and not state["busy"]:
                # Keep the per-film budget across browsers, even before analysis.
                prefs = body.get("settings", {})
                if state["mode"] != "local" and {"limit_cny", "asr", "voice"} <= prefs.keys():
                    info = load(p / "project.json")
                    opts = _project_options({key: prefs[key] for key in ("limit_cny", "asr", "voice")})
                    if info["stage"] != "import":
                        opts["asr"] = info.get("options", {}).get("asr", False)
                    info["options"] = state["options"] = opts
                    save(p / "project.json", info)
                if preparing and (editor_only or chat.get("draft") or not chat["messages"]):
                    return state["conversation"]
                conversation.propose(chat, state, refresh=True)
                save(path, chat)
                return conversation.public(chat)
            token = chat["turn"]
            save(path, chat)
            if state["busy"]:
                return conversation.public(chat)
        # No workspace or project lock is held during the network call. A later
        # request may supersede this one even if the provider is still running.
        data, notice = None, ""
        if body.get("online") is True and conversation.configured():
            try:
                data = conversation.consult(chat, state)
            except Exception:
                notice = "这次未能收到回复，已保存你的要求。没有自动重试。"
        with self.lock:
            latest = load(path)
            if latest["turn"] == token:
                conversation.propose(latest, state, data, notice)
                save(path, latest)
            return conversation.public(latest)

    def _refresh_chat(self, p):
        """A changed inventory requires a fresh review, even on the same run."""
        path = p / "conversation.json"
        chat = load(path)
        if chat and not chat.get("draft"):
            chat.update(turn=uuid.uuid4().hex, mode="online")
            conversation.propose(chat, self.state(p.name), refresh=True)
            save(path, chat)

    def _import_items(self, p):
        self._editable(p)
        meta = load(p / "project.json")
        if p.name in self.active or meta.get("busy") or meta["stage"] != "import":
            raise ValueError("请在素材导入阶段操作。")
        return load(p / "imports.json", [])

    def begin_import(self, pid, body):
        """Record the selection before the first byte arrives, even for unsupported names."""
        names = body.get("names") if isinstance(body, dict) else None
        if not isinstance(names, list) or not names or not all(isinstance(n, str) and n for n in names):
            raise ValueError("请选择要导入的文件。")
        p = self.project(pid)
        token = uuid.uuid4().hex
        with self.lock:
            # Reselecting a name retries one outstanding copy. Keep any other
            # copies so a duplicate can never masquerade as a completed upload.
            retries = Counter(names)
            pending = []
            for row in self._import_items(p):
                if retries[row["name"]]:
                    retries[row["name"]] -= 1
                else:
                    pending.append(row)
            pending.extend({"name": name, "token": token} for name in names)
            save(p / "imports.json", pending)
        return {"token": token}

    def dismiss_import(self, pid, body):
        p = self.project(pid)
        with self.lock:
            names = [row["name"] for row in self._import_items(p)]
            if not names or not isinstance(body, dict) or body.get("names") != names:
                raise ValueError("待导入清单已更新，请刷新后再确认忽略。")
            save(p / "imports.json", [])
        return {"missingImports": []}

    @staticmethod
    def _require_complete_import(p):
        if load(p / "imports.json", []):
            raise ValueError("还有素材未导入，请重新选择缺失的文件，或确认忽略后继续。")

    def upload(self, pid, name, stream, length, *, version=None, batch=None):
        with self._writing(pid) as p:
            return self._upload(p, name, stream, length, version, batch)

    def _upload(self, p, name, stream, length, version, batch):
        self._editable(p)
        filename = Path(name.replace("\\", "/")).name
        if batch is not None and (version is not None or filename != name or "\0" in name or name.startswith("~$")):
            raise ValueError("请从当前导入批次选择有效文件。")
        name = filename
        if not kind_of(Path(name)) or name.startswith(".") or not length or length < 0:
            raise ValueError("不支持该格式或文件为空。")
        item = {"name": name, "token": batch}
        if batch is not None:
            with self.lock:
                if item not in self._import_items(p):
                    raise ValueError("此文件不在当前导入批次中，请重新选择。")
        dest = p / "materials" / name
        temp = p / (".upload-" + uuid.uuid4().hex)
        try:
            with temp.open("wb") as out:
                while length:
                    data = stream.read(min(length, 1024*1024))
                    if not data:
                        raise ValueError("文件未完整传输，请重试。")
                    out.write(data)
                    length -= len(data)
            with self.lock:
                if version is not None:
                    self._editable(p)
                    result = self._supplement(p, version, name, temp)
                    self._refresh_chat(p)
                    return result
                pending = self._import_items(p)
                # Another tab may have retried or dismissed this item while streaming.
                if batch is not None:
                    if item not in pending:
                        raise ValueError("导入批次已更新，请重新选择文件。")
                    pending.remove(item)
                if dest.exists():
                    raise ValueError(f"同名文件 {name} 已存在。")
                temp.rename(dest)
                if batch is not None:
                    save(p / "imports.json", pending)
                self._refresh_chat(p)
        finally:
            temp.unlink(missing_ok=True)
        return {"name": name}

    def _supplement(self, project, version, name, temp):
        """Inspect an extra take locally. Changing the cut is a separate action."""
        from va.studio.local import _card

        meta = load(project / "project.json")
        run = project / "runs" / meta["run"]
        if (project.name in self.active or meta["run"] != version
                or not (run / "m3/plan.json").is_file()):
            raise ValueError("分镜已更新，请刷新后重试。")
        kind = kind_of(Path(name))
        if kind not in ("image", "video"):
            raise ValueError("替换画面需要照片或视频。")
        folder = project / "supplements" / uuid.uuid4().hex
        folder.mkdir(parents=True)
        source = folder / name
        aid = "a" + str(1 + max((int(f.stem[1:]) for f in (run / "cards").glob("a*.json")
                                 if f.stem[1:].isdecimal()), default=0))
        try:
            temp.rename(source)
            card = _card(source, kind, aid, folder / "work")
            if card.kind == "video" and card.meta["duration_s"] < .04:
                raise ValueError("视频不足一帧。")
            save(run / "cards" / f"{aid}.json", card.to_dict())
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        _previews(run, aid)
        return {"id": aid, "name": card.name, "kind": card.kind, "seconds": card.meta.get("duration_s"),
                "thumb": (run / "thumbs" / f"{aid}.jpg").is_file()}

    def source(self, pid, version, asset):
        """Return a browser preview only for a visual indexed in this project."""
        p = self.project(pid)
        run = p / "runs" / version
        card = _cards(run).get(asset)
        if card and card["kind"] in ("image", "video"):
            path = Path(card["path"]).resolve()
            if path.is_file() and path.is_relative_to(p) and kind_of(path) in ("video", "image"):
                return path
        raise ValueError("未找到该画面。")

    def remove(self, pid, name):
        """Only remove a copied input while building the initial inventory."""
        p = self.project(pid)
        with self.lock:
            self._editable(p)
            if pid in self.active or load(p / "project.json")["stage"] != "import":
                raise ValueError("分镜已经开始制作，不能在此版本移除素材。")
            folder = p / "materials"
            if not name or Path(name).name != name or name.startswith(".") or not kind_of(Path(name)):
                raise ValueError("请选择已导入的文件。")
            (folder / name).unlink()
            self._refresh_chat(p)
        return {"removed": name}

    def activity(self, pid):
        """A small live snapshot that does not re-read the entire storyboard."""
        with self.lock:
            job = self._jobs.get(pid)
            return job.snapshot(running=pid in self.processes) if job else {}

    def state(self, pid):
        p = self.project(pid)
        with self.lock:
            meta = load(p / "project.json")
            meta.pop("progress", None)
            meta.pop("activity", None)
            meta.setdefault("busy", "")
            if meta["busy"]:
                meta["activity"] = self.activity(pid) or dict(elapsed=0, waiting=False, steps=[])
                meta["activity"].pop("outputs", None)
                meta["activity"].pop("explanations", None)
                steps = meta["activity"]["steps"]
                meta["progress"] = _PROGRESS.get(steps[-1]["code"], "") if steps else ""
            meta.setdefault("archived", False)
            opts = meta.get("options", {})
            if "limit" in opts and "limit_cny" not in opts:
                # USD estimates from earlier versions cannot authorize a new CNY spend.
                meta["needsBudgetReview"] = bool(opts.pop("limit"))
                opts["limit_cny"] = 0
            if opts:
                opts.setdefault("voice", False)
                opts.setdefault("asr", False)
            meta["conversation"] = conversation.public(_chat(p, p / "runs" / meta["run"]) or conversation.empty())
            meta["missingImports"] = [row["name"] for row in load(p / "imports.json", [])]
            meta["files"] = [{"name": f.name, "bytes": f.stat().st_size, "kind": kind_of(f)}
                             for f in sorted((p / "materials").iterdir()) if f.is_file()]
        run = p / "runs" / meta["run"]
        meta["versions"] = sorted(f.parent.parent.name for f in (p/"runs").glob("*/m3/animatic.mp4")
                                  if (f.parent / "index.html").is_file())
        meta["boards"] = sorted(f.parent.parent.name for f in (p / "runs").glob("*/m3/plan.json")
                                if meta.get("mode") == "online" and f.parent.parent.name.isdecimal()
                                and f.parent.parent.name not in meta["versions"]
                                and not (f.parent / "animatic.json").exists())
        meta["exports"] = sorted(f.parent.name for f in (p / "exports").glob("*/manifest.json")
                                 if f.parent.with_suffix(".zip").is_file())
        if meta["busy"]:
            return meta
        meta["hasReport"] = (run / "report.html").is_file()
        if meta["stage"] == "direction":
            meta["suggestion"] = _suggestion(run)
        meta["hasPreview"] = (run / "m3/index.html").is_file() and (run / "m3/animatic.mp4").is_file()
        meta["gaps"] = load(run / "m3/visual_gaps.json", [])
        if meta["stage"] == "board" and meta.get("mode") == "online":
            meta["plan"], repaired = _editable_plan(run)
            # The board links to individual gaps. Never dismiss a different
            # failure or a missing shot that cannot be located on this board.
            ids = {line["id"] for line in (meta["plan"] or {}).get("lines", [])}
            missing = {gap.get("id") for gap in meta["gaps"]}
            if missing and missing <= ids and meta.get("error") in (_MISSING_PICTURE, _MISSING_PICTURE + _JOB_LOG_HINT):
                meta["error"] = ""
            if repaired:
                meta["repairedShots"] = sorted(repaired)
                meta["gaps"] = [gap for gap in meta["gaps"] if gap.get("id") not in repaired]
        else:
            meta["plan"] = load(run / "m3/plan.json")
        fields = load(run / "brief.json", {}).get("fields", {})
        cards = _cards(run)
        if meta.get("mode") == "online" and meta["plan"]:
            from va.agent.production import visual_estimate

            meta["estimate"] = visual_estimate(meta["plan"])
            issue = inspect_run(run, meta["plan"], cards, opts, review=meta["hasPreview"])
            if issue:
                meta["productionIssue"] = issue
                if issue["code"] == "illustration" and meta["stage"] == "board" and not meta["hasPreview"]:
                    eligible = redrawable_shots(run, meta["plan"])
                    meta["redrawableShots"] = eligible
                    if eligible and set(eligible) == set(issue["shots"]):
                        if meta.get("error") == _REDRAW_FAILED:
                            meta["redrawFailed"] = True
                        issue.update(title=f"还差 {len(eligible)} 段动画",
                                     message="点「让 AI 补画」就能单独重试。想用自己的画面，可以选「调整镜头」。")
                # The per-shot notice also explains failures saved under the
                # former generic missing-media message. Keep unrelated errors.
                if (issue["code"] == "illustration" and meta["stage"] == "board"
                        and all(gap.get("id") in issue["shots"] for gap in meta["gaps"])
                        and (meta.get("error") or "").removesuffix(_JOB_LOG_HINT) in (_UNFINISHED_ART, _MISSING_PICTURE)):
                    meta["error"] = ""
                if meta.get("error") == issue["message"] or (meta["stage"] == "review" and
                    meta.get("error") in ("本次制作未完成。" + _JOB_LOG_HINT,
                                          "影片未通过质量检查，请查看预览和检查报告。" + _JOB_LOG_HINT)):
                    meta["error"] = ""
        if meta["stage"] == "board" and meta.get("mode") == "online" and meta.get("plan"):
            # Advise about older drafts too. Reading the project must never
            # spend money or overwrite the user's choice of illustrations.
            from va.agent.planner import reading_advice, visual_advice
            issues = meta["plan"].get("issues") or []
            lines = meta["plan"].get("lines", [])
            known = {i.get("code") for i in issues}
            advice = reading_advice(lines, fields) + visual_advice(lines, cards, fields)
            if advice:
                meta["plan"]["issues"] = issues + [i for i in advice if i["code"] not in known]
        meta["creativeNote"] = (fields.get("creative_note") or {}).get("value") or ""
        if clean_note(meta["creativeNote"]) != meta["creativeNote"] and legacy_draft(run):
            meta["creativeNote"] = clean_note(meta["creativeNote"])
        meta["review"] = load(run / "m3/review.json")
        meta["qcStatus"] = load(run / "m3/qc.json", {}).get("status")
        pending = [q for q in load(run / "m3/review_questions.json", []) if q.get("status", "open") == "open"]
        meta["openQuestions"] = len(pending)
        meta["reviewQuestions"] = [dict(id=q["id"], question=q["text"], why=q.get("why", ""),
                                       options=[o["label"] for o in q.get("options") or []])
                                   for q in pending if q.get("id") and q.get("text")]
        meta["revision"] = (run / "m3/revisions").is_dir()
        meta["warnings"] = load(run / "m3/sound_warnings.json", [])
        meta["cards"] = [{"id": aid, "kind": c["kind"], "name": c["name"],
                          "seconds": c["meta"].get("duration_s"), "thumb": (run/"thumbs"/f"{aid}.jpg").exists()}
                         for aid, c in cards.items()]
        return meta

    def estimate(self, pid, body):
        """Quote the submitted edit including manual replacements, without saving anything."""
        from va.agent.production import visual_estimate

        p = self.project(pid)
        with self.lock:
            info = load(p / "project.json")
            if info.get("busy") or info["run"] != body.get("run") or info["mode"] != "online":
                raise ValueError("项目已变化，请刷新后重新查看估价。")
            _check_budget(info, body)
            run = p / "runs" / info["run"]
            plan = _board(run, body["lines"]) if "lines" in body else _editable_plan(run)[0]
            if not plan:
                raise ValueError("请先生成分镜。")
            if issue := inspect_run(run, plan, _cards(run), info["options"]):
                raise ValueError(issue["message"])
            return visual_estimate(plan)

    def start(self, pid, action, body):
        if action not in ACTIONS and action != "confirm":
            raise ValueError("未知操作。")
        p = self.project(pid)
        with self.lock:
            self._editable(p)
            info = load(p / "project.json")
            if pid in self.active or info.get("busy"):
                raise ValueError("已有任务在运行，请稍后再试。")
            if body.get("run") != info["run"]:
                raise ValueError("工程已更新，请刷新页面。")
            if action in ("local", "understand", "confirm"):
                self._require_complete_import(p)
            if action == "understand":
                settings = body.get("settings", {})
                if not isinstance(settings, dict):
                    raise ValueError("请检查剪辑选项。")
                if "limit" in settings and "limit_cny" not in settings:
                    raise ValueError("预算已改用人民币，请刷新页面后重新设置。")
            if action in ("understand", "script", "replan", "redraw", "render", "revise", "confirm"):
                _check_budget(info, body)
            if action in ("understand", "redraw") and not conversation.configured():
                raise ValueError(conversation.SETUP_PROMPT)
            path = p / "conversation.json"
            chat = _chat(p, p / "runs" / info["run"])
            approval = body.get("approvedVisualCny")
            estimate_first = body.get("estimateFirst") is True or info.get("estimateFirst", False)
            confirmed = action == "confirm"
            if confirmed:
                keep = body.get("keepOutstanding") is True
                action, body = conversation.confirm(chat or conversation.empty(), info, body)
                if action == "deliver" and keep:
                    body = {**body, "keepOutstanding": True}
            else:
                body = copy.deepcopy({key: value for key, value in body.items() if not key.startswith("_")})
                if action == "redraw":
                    if set(body) - {"run", "lines", "shots", "expectedLimitCny", "estimateFirst"}:
                        raise ValueError("重画动画时请勿更改制作选项。")
                    if (chat or {}).get("pending") or self._writers[pid]:
                        raise ValueError("请等当前操作完成后再重画。")
                    self._require_complete_import(p)
                    body["_board"] = _redraw_plan(p / "runs" / info["run"], info, body)
                # Only direct online production can change these two settings.
                # Confirmations use the immutable options shown in the proposal.
                if (action in ("script", "render", "revise", "replan") and info["mode"] == "online"
                        and "onlineOptions" in body):
                    options = body.pop("onlineOptions")
                    if (not isinstance(options, dict) or set(options) != {"limit_cny", "voice"}
                            or type(options["voice"]) is not bool or type(options["limit_cny"]) not in (int, float)
                            or not 0 <= options["limit_cny"] <= 1e9):
                        raise ValueError("请检查单次画面预算。")
                    body["_chat_options"] = {"asr": info.get("options", {}).get("asr", False), **options}
            if estimate_first and action in ("understand", "script", "replan", "render", "revise"):
                info["estimateFirst"] = True
            if info.get("mode") == "online" and action in ("render", "revise"):
                if approval is None:
                    raise ValueError("请先查看估价，确认本次画面金额。")
                body["_approved"] = _amount(approval)
                if approval and not (info.get("options", {}).get("limit_cny") and body.get("_chat_options",info["options"]).get("limit_cny")):
                    raise ValueError("画面生成已关闭。请先在剪辑选项中开启。")
            if action == "replan" and "planLimitCny" in body:
                if _amount(body["planLimitCny"]) and not info.get("options", {}).get("limit_cny"):
                    raise ValueError("画面生成已关闭。")
            if chat and chat.get("draft"):
                if action == "understand":
                    settings = body.setdefault("settings", {})
                    notes = settings.setdefault("notes", chat["brief"])
                    if not isinstance(notes, str) or notes.strip() != chat["brief"]:
                        raise ValueError("想法已更新，请刷新后再开始分析。")
                    if chat["brief"] and not any((p / "materials").iterdir()):
                        body.update(_chat_source=True, _chat_document=chat["brief"])
                elif action == "local" and chat["brief"]:
                    # Match only when the user actually requests a local cut.
                    row = {"text": chat["brief"], "run": info["run"]}
                    conversation.prepare_job({**chat, "todo": [row]}, self.state(pid), action, body, confirmed=False)
            elif chat:
                conversation.prepare_job(chat, self.state(pid), action, body, confirmed=confirmed)
                if action in ("understand", "local"):
                    # If this job fails, keep the next proposal on the requested path.
                    chat["mode"] = "online" if action == "understand" else "local"
                chat.update(turn=uuid.uuid4().hex, proposals=[], pending=False, submitted=len(chat["todo"]))
                save(path, chat)
            info.update(busy=action, error="", time=time.time())
            (p / "job.log").write_text("", encoding="utf-8")
            save(p / "project.json", info)
            self.active.add(pid)
            self._jobs[pid] = Job()
        threading.Thread(target=self._worker, args=(p, info, action, body), daemon=True).start()
        return {"busy": action}

    def _worker(self, p, info, action, body):
        try:
            self.execute(p, info, action, body)
        except Exception as exc:
            info["error"] = str(exc)[:500]
        finally:
            with self.lock:
                self._finish_worker(p, info, action, body)

    def _finish_worker(self, p, info, action, body):
        job = self._jobs.pop(p.name, None)
        if job:
            job.close()
        info.update(busy="", time=time.time())
        self.active.discard(info["id"])
        try:
            # A removable volume may have disappeared during a long render.
            # Never recreate its project tree on the system disk.
            self.project(p.name)
            save(p / "project.json", info)
        except (OSError, ValueError):
            self._recover.add(p.name)
            return
        path = p / "conversation.json"
        chat = load(path)
        if chat and not (chat.get("draft") and info["stage"] in ("import", "direction")):
            chat.pop("draft", None)
            state = self.state(p.name)
            conversation.finish_job(chat, state, body, not info["error"] or body.get("_chat_saved"))
            if info.get("error") and not state.get("productionIssue"):
                conversation.message(chat, state, "本次操作未完成，请查看项目提示。")
            if chat["pending"] or chat["todo"] or not info["error"] and action in ("local", "answers", "script", "replan", "redraw", "understand"):
                conversation.propose(chat, state)
            elif state.get("productionIssue"):
                issue = state["productionIssue"]
                # A failed retry keeps the same cut. Avoid repeating its
                # initial instructions or forwarding arbitrary log text.
                text = (_REDRAW_FAILED if action == "redraw" and info["error"] == _REDRAW_FAILED
                        else issue["title"] + " " + issue["message"])
                last = chat["messages"][-1] if chat["messages"] else {}
                if (last.get("run"), last.get("role"), last.get("text")) != (state["run"], "assistant", text):
                    conversation.message(chat, state, text)
            elif not info["error"]:
                run = info["run"]
                preview = f"预览 V{run} 已做好，可以暂停画面告诉我哪里想改。"
                if action == "render" and info["mode"] == "local":
                    report = load(p / "runs" / run / "m3/qc.json", {})
                    seconds = report.get("metrics", {}).get("duration_s")
                    if isinstance(seconds, (float, int)):
                        preview = f"本机预览 V{run} 已做好，共 {seconds:g} 秒。"
                conversation.message(chat, state, {
                    "render": preview,
                    "revise": f"已保存 V{run}，可以和上一版对比。",
                    "deliver": ("已保存待复核草稿，请先核对提示。" if info.get("delivery") == "needs_review"
                                else "导出已完成，可以保存影片和工程。"),
                    "restore": "已切换版本。"
                }.get(action, "已保存。"))
            save(path, chat)

    def _command(self, p: Path, *args):
        log = p / "job.log"
        with log.open("ab") as out:
            # Windows redirects Python output to the local code page by default.
            env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
            with self.lock:
                if job := self._jobs.get(p.name):
                    job.connect(env)
                    if args[0] == "understand" and job.idea_budget_cny is not None:
                        env["OPENDEO_IDEA_BUDGET_CNY"] = str(job.idea_budget_cny)
            # The parent already loaded its chosen configuration. Child jobs
            # must not pick up a second planner or key from the working directory.
            config = ["--env", os.devnull] if args[0] in ("understand", "plan", "revise") else []
            proc = subprocess.Popen([sys.executable, "-u", "-m", "va.cli", *map(str, args), *config],
                                    stdout=out, stderr=subprocess.STDOUT, start_new_session=True, env=env)
            with self.lock:
                self.processes[p.name] = proc
            try:
                rc = proc.wait()
            finally:
                with self.lock:
                    self.processes.pop(p.name, None)
        if rc:
            raise ValueError(_job_error(log))

    def execute(self, p, info, action, body):
        if action in ("local", "understand"):
            self._require_complete_import(p)
        run = p / "runs" / info["run"]
        run.parent.mkdir(exist_ok=True)
        run.mkdir(exist_ok=True)
        settings = body.get("settings", {})
        if action == "understand":
            settings = {**info.get("options", {}), **settings}
        if "_chat_options" in body and info.get("mode") == "online":
            info["options"] = body["_chat_options"]
        options = info.get("options", {})
        if action in ("local", "understand"):
            if info["stage"] != "import":
                raise ValueError("此版本已有分镜。")
            source = p / "materials"
            if action == "understand" and body.get("_chat_source") and not any(source.iterdir()):
                source = run / "creative"
                source.mkdir(exist_ok=True)
                (source / DRAFT_NAME).write_text(body["_chat_document"], encoding="utf-8")
            if not any(source.iterdir()):
                raise ValueError("先导入素材。")
            if action == "local":
                from va.studio.local import prepare_local
                plan = prepare_local(run, settings, materials=p / "materials")
                if body.get("_chat_ops"):
                    plan = _local_changes(run, plan, body["_chat_ops"])
                    save(run / "m3/plan.json", plan)
                    _sync_local_brief(run, plan)
                info.pop("options", None)
                info.update(mode="local", stage="board")
            else:
                cap = float(settings.get("limit_cny", 0))
                if not math.isfinite(cap) or cap < 0:
                    raise ValueError("生成预算无效。")
                media = bool(os.environ.get("MINIMAX_API_KEY"))
                options = {"limit_cny": cap, "asr": bool(settings.get("asr", media)),
                           "voice": bool(settings.get("voice", media))}
                info.update(mode="online", options=options)
                note = str(settings.get("notes") or "").strip()
                with self.lock:
                    if job := self._jobs.get(p.name):
                        job.idea_budget_cny = "auto" if cap and info.get("estimateFirst") else cap
                self._command(p, "understand", source, "-o", run,
                              *(["--notes=" + note] if note else []),
                              *([] if options["asr"] else ["--no-asr"]))
                info["stage"] = "direction"
            _previews(run)
            return
        if action == "restore":
            key = body["version"]
            state = self.state(p.name)
            if key not in state["versions"] + state["boards"]:
                raise ValueError("未找到该版本。")
            info.update(run=key, stage="review" if key in state["versions"] else "board")
            for field in ("export", "delivery"):
                info.pop(field, None)
            return
        if action == "answers":
            answers = body["answers"]
            if info["mode"] != "online" or info["stage"] not in ("direction", "script"):
                raise ValueError("请在确认方向时保存回答。")
            if not answers.get("direction"):
                raise ValueError("请选择一个方向。")
            for q in load(run / "questions.json", []):
                answer = answers.get(q["id"])
                if (q.get("allow_delegate", True) is False and isinstance(answer, dict)
                        and answer.get("delegate")):
                    raise ValueError("有一项需要你亲自确认，请查看报告。")
            result = apply_answers(run, answers)
            if not result["direction"] or result["open_questions"] or result["unknown"]:
                raise ValueError("请在报告里补齐回答并选择有效方向。")
            info["stage"] = "script"
            return
        if action == "redraw":
            plan = body.get("_board") or _redraw_plan(run, info, body)
            target = _fork(run)
            last_attempt, attempt = (folder / "m3/drawing_attempt.json" for folder in (run, target))
            try:
                save(target / "m3/plan.json", plan)
                if last_attempt.is_file() and not last_attempt.is_symlink() and last_attempt.stat().st_size <= 4_000_000:
                    shutil.copyfile(last_attempt, attempt)
                self._command(p, "plan", target, "--reuse-plan", "--script-only", "--redraw", "--no-ai")
                # A failed drawing is not a new version. Keep any successful
                # shots in a partial retry and let the usual preflight block holes.
                revised = load(target / "m3/plan.json", {})
                if not any(row["id"] in body["shots"] and not row.get("art_error")
                           and row["visual"].get("template") == "illustration"
                           for row in revised.get("lines", [])):
                    raise ValueError(_REDRAW_FAILED)
            except Exception as exc:
                # Keep the latest study for the next artist, without replacing
                # the current board or publishing a failed fork as a version.
                if attempt.is_file() and not attempt.is_symlink():
                    try:
                        attempt.replace(last_attempt)
                    except OSError:
                        pass
                shutil.rmtree(target, ignore_errors=True)
                hint = str(exc).removesuffix(_JOB_LOG_HINT)
                if not any(hint == message for _, message in _JOB_ERRORS):
                    hint = _REDRAW_FAILED
                raise ValueError(hint) from None
            info.update(run=target.name, stage="board")
            for field in ("export", "delivery"):
                info.pop(field, None)
            return
        cap = body.get("_approved", 0) if action in ("render", "revise") else options.get("limit_cny", 0)
        if action == "replan" and "planLimitCny" in body:
            cap = _amount(body["planLimitCny"])
        paid = ["--max-ai-cny", str(cap)] if cap else ["--no-ai"]
        if action in ("script", "replan") and info.get("estimateFirst") and cap and "planLimitCny" not in body:
            paid = ["--estimate-first"]
        if action == "replan":
            if info["mode"] != "online" or not (run / "m3/plan.json").is_file():
                raise ValueError("请先完成分析并生成分镜。")
            # A fresh pass uses the forked brief verbatim. Only actual edits
            # (including requests bound by prepare_job) become user decisions.
            reuse_brief = body.get("automatic") is True and not body.get("_chat_replan")
            note = body.get("notes")
            if reuse_brief and "notes" in body:
                raise ValueError("请确认要沿用原要求还是使用新要求。")
            if not reuse_brief and (
                not isinstance(note, str) or not note.strip() or len(note) > (24000 if body.get("_chat_replan") else 4000)
            ):
                raise ValueError("请填写本版剪辑要求，最多 4000 字。")
            offer = None
            from va.agent.planner import story_question

            question = story_question(load(run / "m3/plan.json"))
            answer = body.get("storyAnswer")
            if question:
                if (not isinstance(answer, str) or not answer.strip() or len(answer) > 1000
                        or body.get("storyQuestion") != question["question"]):
                    raise ValueError("请先回答剪辑师的问题，再重写分镜。")
            elif answer is not None:
                raise ValueError("分镜问题已更新，请刷新后确认。")
            if body.get("adaptToGenerated") is True:
                issue = inspect_run(run, load(run / "m3/plan.json"), _cards(run), options,
                                    review=info["stage"] == "review")
                offer = (issue or {}).get("adapt")
                if not reuse_brief or not offer or body.get("adaptOffer") != offer:
                    raise ValueError("创作要求或画面预算已变化，请先确认当前要求。")
                paid = ["--max-ai-cny", str(offer["budget"])]
            target = _fork(run)
            try:
                if offer:
                    adapt_fork(target, offer)
                elif not reuse_brief:
                    apply_answers(target, {"creative_note": note.strip()})
                if question:
                    record_story_answer(target, question, answer.strip())
                self._command(p, "plan", target, "--script-only", *paid)
                revised_plan = load(target / "m3/plan.json", {})
                if not revised_plan.get("lines"):
                    raise ValueError("新分镜为空，已保留原版本。")
                if "planLimitCny" in body:
                    # A planning target is never authorisation to spend.
                    revised_plan["requested_budget_cny"] = body["planLimitCny"]
                    save(target / "m3/plan.json", revised_plan)
            except Exception:
                shutil.rmtree(target, ignore_errors=True)
                raise
            info.update(run=target.name, stage="board")
            for field in ("export", "delivery"):
                info.pop(field, None)
            return
        if action == "script" and info["mode"] == "online" and info["stage"] == "script":
            if body.get("_chat_note"):
                apply_answers(run, {"creative_note": body["_chat_note"]})
            self._command(p, "plan", run, "--script-only", *paid)
            info["stage"] = "board"
            return
        if action == "render":
            if "_chat_ops" in body and info["mode"] == "local":
                # A direct preview may contain manual edits in addition to the chat changes.
                base = _board(run, body["lines"]) if "lines" in body else load(run / "m3/plan.json")
                plan = _local_changes(run, base, body["_chat_ops"])
            else:
                plan = _board(run, body["lines"])
            if info["mode"] == "online" and not options["voice"]:
                for row in plan["lines"]:
                    row["caption"] = row.get("caption") or row.get("narration") or ""
                    row["narration"] = ""
            if info["mode"] == "local":
                if any(r.get("narration") for r in plan["lines"]):
                    raise ValueError("快剪不自动配旁白，请改用字幕。")
                plan["target_s"] = sum(r["est_sec"] for r in plan["lines"])
            elif issue := inspect_run(run, plan, _cards(run), options, approved=cap):
                raise ValueError(issue["message"])
            # The first pass and every re-edit retain their own immutable media paths.
            target = _fork(run)
            if info["mode"] == "local":
                _sync_local_brief(target, plan)
            if options.get("voice") and (run / "m3/voice").is_dir():
                shutil.copytree(run / "m3/voice", target / "m3/voice", ignore=shutil.ignore_patterns("*.json"))
            save(target / "m3/plan.json", plan)
            info.update(run=target.name, stage="board")
            # Retrying a failed encode starts from this saved board. Do not
            # reverse or move the same shots twice.
            if "_chat_ops" in body and info["mode"] == "local":
                body["_chat_saved"] = True
            for field in ("export", "delivery"):
                info.pop(field, None)
            flags = ["--offline"] if info["mode"] == "local" else ["--reuse-plan", *paid]
            if info["mode"] == "online" and not options["voice"]:
                flags.append("--no-tts")
            try:
                self._command(p, "plan", target, *flags)
            finally:
                if (target / "m3/index.html").exists():
                    info["stage"] = "review"
            return
        if not (run / "m3/index.html").is_file():
            raise ValueError("请先完成预览。")
        if action == "revise" and info["mode"] == "online":
            if issue := inspect_run(run, load(run / "m3/plan.json"), _cards(run), options, review=True):
                raise ValueError(issue["message"])
            target = _fork(run, revision=True)
            feedback = target / "feedback" / f"{time.time_ns()}.json"
            save(feedback, body["feedback"])
            try:
                self._command(p, "revise", target, feedback, *paid)
            finally:
                if (target / "m3/index.html").is_file():
                    info.update(stage="review", run=target.name)
                    for field in ("export", "delivery"):
                        info.pop(field, None)
            return
        if action == "deliver":
            from va.delivery import deliver
            dest = p / "exports" / _next(p/"exports")
            with self.lock:
                if job := self._jobs.get(p.name):
                    job.step("export")
            result = deliver(run, dest, allow_draft=body.get("draft") is True)
            if not result["written"]:
                raise ValueError("尚需复核，已暂停正式导出。" + " / ".join(
                    f"{DELIVERY_MESSAGES.get(key, key)}（{key}）" for key in result["reasons"]))
            partial = dest.with_suffix(".part")
            with zipfile.ZipFile(partial, "w", zipfile.ZIP_STORED, allowZip64=True) as bundle:
                for f in dest.rglob("*"):
                    if f.is_file():
                        bundle.write(f, f.relative_to(dest))
            partial.replace(dest.with_suffix(".zip"))
            info.update(stage="deliver", export=dest.name, delivery=result["status"])
            return
        raise ValueError("当前模式无法执行该动作。")
