"""Stage-specific guidance. Only bundled skills are trusted, never input documents."""
from __future__ import annotations

import re
from functools import lru_cache
from importlib.resources import files

from va.core.brief import Brief

SEQUENCE = "opendeo-sequence"
_NAMES = ("opendeo-type", "opendeo-motion", "opendeo-image", "opendeo-video", "opendeo-sound")
_STAGES = ("规划", "制作", "验收")
_KINDS = {"text_card": "opendeo-type", "quote_card": "opendeo-type", "animation": "opendeo-motion",
          "ai_image": "opendeo-image", "frame_still": "opendeo-image", "ai_video": "opendeo-video"}


@lru_cache(maxsize=len(_NAMES) + 1)
def _read(name: str) -> dict[str, str]:
    if name not in _NAMES and name != SEQUENCE:
        raise ValueError("unknown openDEO skill")
    md = files(__package__).joinpath(name, "SKILL.md").read_text(encoding="utf-8")
    parts = re.split(r"^## (.+?)\s*$", md, flags=re.M)
    if tuple(parts[1::2]) != _STAGES or f"name: {name}\n" not in parts[0]:
        raise ValueError(f"invalid skill sections in {name}/SKILL.md")
    return {key: value.strip() for key, value in zip(parts[1::2], parts[2::2])}


@lru_cache(maxsize=1)
def drawing_guide() -> str:
    """Only the illustrator needs the bundled renderer contract and worked geometry."""
    return files(__package__).joinpath("opendeo-motion", "references", "drawing.md").read_text(encoding="utf-8")


def guidance(names, stage: str) -> str:
    if not names:
        return ""
    return ("\n以下为本次可用的专项指导，按需采用，须服从已确认的要求与预算。无需为了使用技能额外增加镜头。\n"
            + "\n".join(f"【{name} · {stage}】\n{_read(name)[stage]}" for name in names))


_GRAPHICS = {
    "opendeo-type": re.compile(r"标题|片名|字卡|文字|动排|题字|引语|原句|扉页|章节|text_card|quote_card"),
    "opendeo-motion": re.compile(
        r"图表|可视化|占比|比例图|对比图|数据|动效图|动画|时间轴|时间线|流程图|轨迹|点阵|柱状|条形|标注|"
        r"(?:模拟|简化)界面|界面(?:操作)?(?:演示|示意)|实物计数|"
        r"插画小剧场|原创插画|动态插画|立体机械示意|手机对话|"
        r"(?<![a-z_])(?:animation|illustration|count_up|bar_compare|path_trace|flow|mechanism|vignette|dialogue|walkthrough|timeline|dot_grid|pictogram|image_focus)(?![a-z_])"),
}
_MEDIA = {
    "opendeo-image": re.compile(r"静帧|静态(?:特写|镜头|画面|图(?!表))|图片|图像|插画|照片|配图|静图|ai_image|生图|补图|商品图|海报"),
    "opendeo-video": re.compile(r"视频|动态(?:镜头|片段|画面)|运动镜头|补镜|空镜|ai_video|生成片段"),
}
_NEED = re.compile(r"(?<![a-z])ai(?![a-z])|生成|生图|生视频|绘制|补(?!拍)|缺|没有可用|无可用|待制作")
_NEGATIVE = re.compile(r"禁止|禁用|拒绝|避免|不要|不用|无需|不需|不得|不必|不想|不允许|不使用|不做|不加|"
                       r"不(?=生成|补|生图|生视频)|无(?=标题|图表|动画|字卡|字幕|文字)|去掉|取消|勿|别(?=用|加|做|生成|补)"
                       r"|\b(?:no|without)\s+")
_ONLY_LOCAL = re.compile(r"(?<!不)(?<!并非)(?:只|仅)(?:用|使用|限|要|保留)(?:原片|原视频|原素材|本地|"
                         r"(?:我方?|用户|自己)?(?:已有|现有|给定|提供|上传|自有|原有)|文字|字卡|图表|排版)")


def _clauses(value):
    """Keep negation and generation intent scoped to a clause, never JSON keys."""
    if isinstance(value, dict):
        # An unanswered option in a clarification question is not a request.
        yield from _clauses(value.get("answer") if "question" in value else list(value.values()))
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _clauses(item)
    elif isinstance(value, str):
        for part in re.split(r"[,，。！？?!；;\n]|但是?|而是|改用|改为|(?:并且?|同时)(?=保留|沿用|复用)", value.lower()):
            negative = _NEGATIVE.search(part)
            if negative:
                yield part[:negative.start()], False
                yield part[negative.start():], True
            else:
                yield part, False


def _media_target(text: str) -> str:
    """Identify the missing or requested object, not an input like 照片 in 用照片生成视频."""
    if re.search(r"(?:不足|不够|短缺|缺失|待补)\s*$", text):
        return text
    cue = _NEED.search(text)
    if not cue or re.search(r"(?:保留|复用|沿用|已有|原有|现有|上传|提供|已经|已)的?\s*$", text[:cue.start()]):
        return ""
    return text[cue.start():]


def generation_exclusions(brief: Brief) -> list[str]:
    """Only explicit, confirmed generation limits can disable a source at execution.

    A missing skill, a direction, an unanswered question or a mention of
    existing material is never a generation permission or a prohibition.
    """
    blocked = set()
    for key in ("creative_note", "visual", "avoid", "clarifications"):
        field = brief.fields.get(key)
        if not field or not field.locked:
            continue
        for text, negative in _clauses(field.value):
            if not negative and key != "avoid":
                continue
            target = re.sub(r"\s+", "", _NEGATIVE.sub("", text)).strip("的")
            target = re.sub(r"(?:和|或|及|、)(?:网络|网上|图库)素材$", "", target)
            if not re.match(r"^(?:再|新增|使用|用|任何|额外|进行)*(?:ai|生成|生图|生视频|补图)", target):
                continue
            kinds = {kind for kind in ("ai_image", "ai_video") if _MEDIA[_KINDS[kind]].search(target)}
            if kinds and any(m.end() == len(target) for pattern in _MEDIA.values() for m in pattern.finditer(target)):
                blocked.update(kinds)
            elif re.fullmatch(r"(?:再|新增|使用|用|任何|额外|进行)*(?:ai|生成)+(?:任何|新的?)?(?:画面|素材|镜头)?", target):
                blocked.update(("ai_image", "ai_video"))
    return sorted(blocked)


def choose(brief: Brief, direction: dict, *, allow_ai: bool = False,
           story: dict | None = None, documents_only: bool = False, original_art: bool = False) -> list[str]:
    """Select by the requested treatment. Do not inspect raw documents or filenames."""
    requests = [brief.get(k) for k in ("creative_note", "visual", "structure", "must_use", "clarifications")]
    suggestions = [direction.get(k) for k in ("visual", "structure", "hook", "fill_plan")]
    if story:
        suggestions.extend(b.get("material") for b in story.get("beats") or [] if isinstance(b, dict))
    user = list(_clauses(requests))
    excluded = [text for text, negative in user if negative]
    excluded.extend(text for text, _ in _clauses(brief.get("avoid")))
    blocked = set()
    for text in excluded:
        blocked.update(k for k, pattern in _GRAPHICS.items() if pattern.search(text))
        media = {k for k, pattern in _MEDIA.items() if pattern.search(text)}
        if not media and re.search(r"(?<![a-z])ai(?![a-z])|生成(?:任何|新的?)?(?:画面|素材)|外部(?:素材|画面)", text):
            media.update(_MEDIA)
        blocked.update(media)
    allow_ai = allow_ai and not any(_ONLY_LOCAL.search(text) for text, negative in user if not negative)

    # A direct request for an alternative (e.g. 时间线 instead of 流程图)
    # can still use the same skill. Never let suggestions override a refusal.
    explicit = {"opendeo-sound"}
    # Absence of footage alone is no reason to pitch typography for a text-free cut.
    no_type = any(re.search(r"字幕|文字|字卡|标题|题字", t) for t in excluded)
    inferred = {"opendeo-type"} if documents_only and not no_type else set()
    if original_art:
        inferred.add("opendeo-motion")
    needs_visuals = documents_only
    for clauses, chosen in ((user, explicit), (_clauses(suggestions), inferred)):
        for text, negative in clauses:
            if negative:
                # A preference to use less type still needs the guidance on
                # when to keep it. It does not change any generation permissions.
                if chosen is explicit and re.search(
                        r"(?:避免|(?:不要|不用|别|不想)(?:再)?)(?:用|做|加)?(?:过多|太多|大量|滥用|频繁|过度|反复|连续|一堆)"
                        r"(?:使用|用|加|做|的)?(?:独立)?(?:文字卡|字卡|标题卡)", text):
                    explicit.add("opendeo-type")
                continue
            chosen.update(k for k, pattern in _GRAPHICS.items() if pattern.search(text))
            if allow_ai and (target := _media_target(text)):
                inferred.update(k for k, pattern in _MEDIA.items() if pattern.search(target))
                needs_visuals |= bool(re.search(r"画面|素材|缺镜", target))
    # A text-only story has no footage to fall back on. A suggestion to generate
    # an image must not suppress motion guidance if the director chooses video.
    if allow_ai and needs_visuals and (documents_only or not inferred.intersection(_MEDIA)):
        inferred.update(_MEDIA)
    use = explicit | (inferred - blocked)
    return [key for key in _NAMES if key in use]


def review_skills(plan: dict, sourcing: dict, current: dict[str, str] | None = None) -> list[str]:
    """Use the adopted picture after a replacement, even across revision rounds."""
    use = {"opendeo-sound"}
    active = current or {}
    for row in [*plan.get("lines", []), *sourcing.get("lines", [])]:
        kind = active.get(row.get("id"))
        if kind is None:
            kind = str(row.get("generator") or (row.get("visual") or {}).get("type") or row.get("type") or "")
        if key := _KINDS.get(kind.split(":")[0]):
            use.add(key)
        if kind == "ai_image" and (row.get("overlay_action") or (row.get("visual") or {}).get("overlay_action")):
            use.add("opendeo-motion")
        if kind in ("ai_image", "frame_still") and (row.get("headline") or (row.get("visual") or {}).get("headline")):
            use.add("opendeo-type")
    return [key for key in _NAMES if key in use]
