"""A user-confirmed alternative for delegated shoots that lack recordings."""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from pathlib import Path

from va.agent import illustration
from va.agent.finishing import requires_source_audio
from va.agent.planner import requires_footage, story_question
from va.agent.production import production_issue, silent_preview
from va.answers import brief_for_edit, chosen_direction, direction_seconds, resolve_direction
from va.core.brief import Brief, BriefField, patch_brief
from va.skills import generation_exclusions
from va.sourcing.execute import AIBudget

_FIELDS = ("visual", "music", "voiceover", "duration_s")


def redrawable_shots(run: Path, plan: dict) -> list[str]:
    """Use the saved drawing directions, never a client-supplied prompt."""
    if story_question(plan) or not (run / "brief.json").is_file():
        return []
    keys = [line["id"] for line in plan["lines"] if illustration.can_redraw(line)]
    if not keys or not illustration.allowed(brief_for_edit(run)):
        return []
    return keys


def _offer(run, brief, cards, budget):
    from va.studio.projects import load

    if not brief.get("creative_note") or any(c["kind"] in ("video", "audio", "image") for c in cards.values()):
        return None
    decisions = {row.get("subject"): row for row in load(run / "decisions.json", [])}
    if any(decisions.get("brief." + name, {}).get("decided_by") != "system(delegated)"
           or decisions["brief." + name].get("value") != brief.get(name) for name in _FIELDS):
        return None
    direction = chosen_direction(run)
    if not direction or not resolve_direction(load(run / "directions.json", {}), direction["id"]):
        return None
    # Delegated choices have source=user in older locked files. Exclude only
    # those exact choices when checking what the author actually specified.
    authored = Brief(fields={k: v for k, v in brief.fields.items() if k not in _FIELDS})
    note = str(authored.get("creative_note")) + " " + str(authored.get("clarifications") or "")
    if (requires_footage(authored) or requires_source_audio(authored) or "ai_video" in generation_exclusions(authored)
            or re.search(r"只用原|实拍|补拍|同期声|真实录音|不.{0,4}拟音|禁止合成|只用.{0,5}素材|"
                         r"全[程片].{0,4}静音|(?:不要|禁止|不用|不接受).{0,5}(?:AI|生成)|"
                         r"[一二三四五六七八九十百半\d]+\s*(?:分钟|秒)", note, re.I)):
        return None
    if not (requires_source_audio(brief) and requires_footage(brief)):
        return None
    seconds = direction_seconds(brief.get("duration_s"))
    # Whole four-second units leave room for rounding up individual shots.
    available = math.floor(budget / (4 * AIBudget.VIDEO_PER_SEC_CNY)) * 4
    if not seconds or min(seconds, available) < 4:
        return None
    return dict(seconds=min(seconds, available), budget=budget)


def inspect_run(run: Path, plan, cards, options, *, review=False, approved=None):
    from va.studio.projects import load

    if not plan or not plan.get("lines"):
        return None
    brief = brief_for_edit(run) if (run / "brief.json").exists() else Brief()
    cap = options.get("limit_cny", 0)
    if review and not silent_preview(load(run / "m3/qc.json", {})):
        return None
    issue = production_issue(plan, cards, brief, budget=AIBudget(max_cny=approved) if approved is not None else None, tts=options.get("voice", True))
    if review:
        sources = load(run / "m3/sourced/sourcing.json", {}).get("lines", [])
        stills = sources and all(row.get("generator") == "ai_image" for row in sources)
        if issue and issue["code"] == "recording":
            issue["title"] = "这版没有声音，未通过检查"
            issue["message"] = ("分镜只保留现场声，实际用的全是生成的静图。" if stills else
                                "分镜只保留现场声，选中的画面却没有可用的录音。")
        else:
            issue = dict(code="sound", title="这版没有声音，未通过检查",
                         message="请在分镜里检查声音，或补入带声音的原片。")
    if issue and issue["code"] in ("recording", "footage"):
        if offer := _offer(run, brief, cards, cap):
            issue["adapt"] = offer
    return issue


def adapt_fork(target: Path, offer: dict) -> None:
    """Only called on a new branch after explicit confirmation and a fresh eligibility check."""
    from va.studio.projects import load, save

    values = dict(visual="以 AI 视频演绎动作，保留同一对象和场景，允许少量静帧。不要检索图库素材。",
                  music="允许按动作合成拟音，不配乐", voiceover="全程不加旁白", duration_s=offer["seconds"])
    fields = {k: BriefField(value=v, source="user", locked=True, confidence=1) for k, v in values.items()}
    for name in ("brief.json", "brief.locked.json"):
        original = Brief.model_validate(load(target / name, {}))
        save(target / name, patch_brief(original, fields, "user").model_dump())
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    history = load(target / "decisions.json", [])
    history.extend(dict(subject="brief." + key, value=value, decided_by="user", at=now, origin="adapt")
                   for key, value in values.items())
    save(target / "decisions.json", history)
    dirs = load(target / "directions.json")
    direction = resolve_direction(dirs, chosen_direction(target)["id"])
    # Keep the premise, framing and author text, discard the obsolete shooting list.
    revised = {k: direction[k] for k in ("id", "name", "platform", "tone") if k in direction}
    revised.update(values, logline=brief_for_edit(target).get("creative_note"),
                   fill_plan="这是虚构演绎，镜头保持主体、场景和动作衔接。为关键动作安排与画面同步的合成拟音。")
    direction.clear()
    direction.update(revised)
    save(target / "directions.json", dirs)


def record_story_answer(target: Path, question: dict, answer: str) -> None:
    """Keep editorial decisions separate from the author's unedited text."""
    from va.studio.projects import load, save

    history = load(target / "decisions.json", [])
    history.append(dict(subject="story", question="story-" + target.name, text=question["question"],
                        value=answer, decided_by="user", at=datetime.now(timezone.utc).isoformat(timespec="seconds")))
    save(target / "decisions.json", history)
