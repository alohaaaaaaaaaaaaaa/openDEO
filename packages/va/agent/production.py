"""Check the actual cut before spending anything on speech or pictures."""
from __future__ import annotations

from copy import deepcopy

from va.agent.finishing import SYNTH_AMBIENCE, requires_source_audio, sound_decisions
from va.agent.planner import requires_footage, story_question, visual_advice
from va.core.brief import Brief
from va.sourcing import generated_picture, original_only
from va.sourcing.execute import AIBudget, _shot_sources, video_seconds


def silent_preview(report: dict) -> bool:
    """QC004 also covers excessive volume. Only the no-sound case needs a new source."""
    return report.get("status") == "fail" and any(
        item.get("code") == "QC004" and item.get("severity") == "error"
        and str(item.get("message", "")).startswith("no sound at all")
        for item in report.get("issues") or [])


def visual_estimate(plan: dict, budget: AIBudget | None = None) -> dict:
    """Use the provider's own units. No reservations, cache writes or network calls."""
    tariff = budget or AIBudget(max_cny=0)
    images = videos = seconds = searches = 0
    for row in plan.get("lines") or []:
        v = row.get("visual") or {}
        kind = v.get("type")
        if kind in ("retrieve_image", "retrieve_video"):
            searches += 1
        if not (v.get("prompt") or v.get("description")):
            continue
        if kind == "ai_image":
            images += 1
        elif kind == "ai_video":
            videos += 1
            seconds += video_seconds(float(row.get("est_sec") or 4))
    amount = round(seconds * tariff.video_per_sec + images * tariff.image_each, 4)
    result = dict(images=images, videos=videos, seconds=seconds, searches=searches, amount=amount)
    target = plan.get("requested_budget_cny")
    if type(target) in (int, float) and 0 <= target <= 1e9:
        result["target"] = target
    return result


def _budget_problem(plan: dict, budget: AIBudget) -> dict | None:
    total = visual_estimate(plan, budget)["amount"]
    if total > budget.limit:
        return dict(code="budget", title="这版分镜超出了画面预算",
                    message=f"生成画面预计需要 {total:g} {budget.unit}，这次同意使用 {budget.limit:g} {budget.unit}。"
                            "可以按新金额重排分镜，或换用已有素材。")
    return None


def illustration_issue(lines: list[dict], missing: list[str]) -> dict | None:
    """A failed drawing leaves an empty user slot, not a request for an upload."""
    pending = set(missing)
    drawings, other = [], []
    for number, row in enumerate(lines, 1):
        if row.get("id") not in pending:
            continue
        visual = row.get("visual") or {}
        if row.get("art_error") and visual.get("type") == "user" and not visual.get("asset"):
            drawings.append(number)
        else:
            other.append(number)
    if not drawings:
        return None

    def shots(numbers: list[int]) -> str:
        if len(numbers) > 2 and numbers[-1] - numbers[0] + 1 == len(numbers):
            return f"第 {numbers[0]}–{numbers[-1]} 镜"
        if len(numbers) > 5:
            return f"{len(numbers)} 个镜头"
        return "第 " + "、".join(map(str, numbers)) + " 镜"

    message = f"{shots(drawings)}的动画没能画好。"
    if other:
        message += f"{shots(other)}还缺画面。"
    return dict(code="illustration", title="暂时无法制作预览",
                message=message + "可以重写分镜，或单独更换画面。",
                shots=missing)


def production_issue(plan: dict, cards: list | dict, brief: Brief, *, budget: AIBudget | None = None,
                     inserts: dict | None = None, sound=True, tts=True, voice=None) -> dict | None:
    """Only hard failures should block a render. Editorial advice stays on the board."""
    if not plan.get("lines"):
        return None
    if question := story_question(plan):
        return dict(code="decision", title=question["question"], message="请先回答剪辑师的问题，再制作预览。",
                    question=question)
    draft = deepcopy(plan)
    if sound:
        sound_decisions(draft, brief)
    lines = draft["lines"]
    for row in lines:
        if not original_only(row.get("visual")):
            continue
        take = (inserts or {}).get(row["id"])
        if take and generated_picture(take):
            return dict(code="footage", title="原件镜头需要核对来源", shots=[row["id"]],
                        message="这镜要求原件，补入的文件已标为生成画面。请换成对应的原素材。")
    # Explicit replacements are supplied independently of the plan's sources.
    draft["lines"] = remaining = [row for row in lines if row.get("id") not in (inserts or {})]
    issues = visual_advice(remaining, cards, brief)
    missing = [i["line"] for i in issues if i["code"] == "NEEDS_FOOTAGE"]
    bad_audio = {i["line"] for i in issues if i["code"] == "NO_SOURCE_AUDIO"}
    original = sound and requires_source_audio(brief)
    if sound and (original or not draft.get("intentional_silence")):
        track = draft.get("music")
        music = track is not False and not (isinstance(track, dict) and track.get("enabled") is False)
        audible = live = False
        for row in lines:
            mix = row["sound"]
            amb = mix.get("ambience")
            live |= amb == "source" and row.get("id") not in bad_audio and row.get("id") not in (inserts or {})
            audible |= bool((row.get("narration") or "").strip() and (tts or row.get("id") in (voice or {}))
                            or amb in SYNTH_AMBIENCE or music and mix.get("music", "full") in ("full", "soft"))
        if not live and (original or bad_audio and not audible):
            return dict(code="recording", title="这版缺少现场声",
                        message="分镜只保留现场声，但选中的画面没有可用的录音。请补入带声音的原片。")
        if any(i["code"] == "NO_FOLEY" for i in issues):
            return dict(code="sound", title="动作还没配上声音",
                        message="请重写分镜，为关键动作配上声音。")
        if not live and not audible:
            return dict(code="sound", title="这版还没有声音",
                        message="请在分镜里加上声音，或重写分镜说明希望听到什么。")
    if missing:
        if issue := illustration_issue(lines, missing):
            return issue
        return dict(code="footage", title="还有镜头需要实拍视频" if requires_footage(brief) else "还有镜头缺少画面",
                    message="请在分镜里补入素材或更换画面。", shots=missing)
    if any(i["code"] == "MOTION_REQUIRED" for i in issues) and all(
        row["visual"].get("type") in ("ai_image", "retrieve_image") for row in remaining
    ):
        return dict(code="motion", title="这版只有静图，动作看不完整",
                    message="请用视频替换关键镜头，或重写分镜让动作连起来。")
    for row in remaining:
        v = row.get("visual") or {}
        if row.get("shot_role") != "footage" and not original_only(v):
            continue
        if v.get("type") == "user" or (v.get("backup_asset") and not original_only(v)):
            continue
        steps = _shot_sources(row, True)
        if not any(s.get("type") in ("ai_image", "ai_video") and s.get("type") not in (draft.get("excluded_generation") or [])
                   and (s.get("prompt") or s.get("description")) or
                   s.get("type") in ("retrieve_image", "retrieve_video") and not draft.get("no_stock")
                   and not draft.get("local_visuals")
                   and (s.get("query") or s.get("subject")) for s in steps):
            return dict(code="footage", title="还有镜头缺少画面", shots=[row["id"]],
                        message="请在分镜里补入素材或更换画面。")
    return _budget_problem(draft, budget) if budget else None
