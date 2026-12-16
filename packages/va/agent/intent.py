"""Understand + Intent.

  cards ──► understand() ──► MaterialUnderstanding (dict)
        ──► infer_brief() ──► Brief + questions (QuestionBook)
        ──► directions()  ──► 2-3 Direction dicts for G1

Each step is one structured LLM call. Code validates the output: evidence must
point at real asset ids, defaults must be valid options, user-locked fields
are never overwritten.
"""

from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path

from va import activity
from va.agent.llm import LLM, chat_json, image_part
from va.analysis.assets import AssetCard
from va.core import genres
from va.core.brief import (
    FIELD_COST,
    FIELD_LABEL,
    Brief,
    BriefField,
    Option,
    Question,
    QuestionBook,
)
from va.skills import generation_exclusions
from va.sourcing.execute import AIBudget, video_seconds


def _estimate_first() -> bool:
    return os.environ.get("OPENDEO_IDEA_BUDGET_CNY", "").strip().lower() == "auto"


def _idea_budget() -> AIBudget | None:
    """Studio's planning estimate. Absence (e.g. CLI) never grants spending permission."""
    if _estimate_first():
        return None
    try:
        return AIBudget(max_cny=float(os.environ["OPENDEO_IDEA_BUDGET_CNY"]))
    except (KeyError, ValueError):
        return None


def _source_guidance(understanding: dict | None) -> str:
    """Keep the same inventory and cost assumptions through sampling, comparison and G1."""
    kinds = (understanding or {}).get("asset_kinds")
    estimate = (
        "\n本次先估价，分镜确定后由用户确认金额。策划没有预设金额上限，按创意和节奏给出紧凑的方案。"
        "保留用户明确的片长、素材和生成限制。没指定片长时，跟住关键动作和变化，合并重复镜头，"
        "给观众留出看懂变化的时间。优先用合适的已有素材，必要时可规划 AI 图片和视频。"
        "预算待确认不代表禁用生成，也不代表已获扣费授权。请勿向用户承诺金额或把价格写入创意。"
        "备选做法写清是视频还是图片，不要写成已经获准。"
    ) if _estimate_first() else ""
    if not isinstance(kinds, list) or "video" in kinds:
        return estimate
    guidance = [(
        "没有上传视频。“拍一支短片”也可以是创作意图，不能据此假定用户会去实拍。"
        "用户指定实拍、原片、静音、时长或限制素材时先遵守，确实缺的内容才请用户补。"
        "否则推荐可以直接开始制作的方案，补拍及真人录音仅可作为注明前提的备选。"
        "勿把策划时的建议当作授权或真实记录。"
    )]
    if "audio" not in kinds:
        guidance.append(
            "也没有现场录音。可按动作合成拟音。配乐和旁白按创作要求与情绪选择，勿用不存在的同期声或人物原声。"
            "拟音可用按键、轻敲、器皿碰撞、擦拭、翻纸、脚步、倾倒，环境声有风声、水声。"
            "把声音落在可见动作上，留出呼吸，不必逐镜填满。"
        )
    budget = _idea_budget()
    if estimate:
        guidance.append(estimate.strip())
    elif budget is None:
        guidance.append("尚不确定画面预算，生成方案需以用户允许和预算可行为前提。")
    elif not budget.affordable(0):
        guidance.append("本次没有可用于生成图片或视频的预算。按用户要求利用已有素材、可授权的资料和内置动画。")
    elif "ai_video" not in budget.affordable(0):
        guidance.append(f"画面预算 {budget.limit:g} 元，仅足以生成图片，动作过程需另找可授权的视频或用匹配的动画演示。")
    else:
        guidance.append(
            f"本次画面预算上限 {budget.limit:g} 元。{budget.pricing_note()}"
            "动作推动的片子若主要靠生成画面且用户未定片长，应按能拍清的关键动作数倒推时长。"
            "少而完整的运动镜头优先，避免为了拉长片子反复切静帧或堆字卡。"
            "额度只限制生成画面，不要据此截短用户指定的片长、实录、动画或解说。"
        )
    return "\n" + "\n".join(guidance)


# --------------------------------------------------------------------------
# Understand
# --------------------------------------------------------------------------

UNDERSTAND_SYSTEM = """你是资深制片人。有用户剪辑要求时直接遵守，缺少要求时才从素材推断意图。
你的任务是读懂这批素材，不是开始创作。
1) 写出主题、人物、事件时间线、可能的核心论点；每一条标明是从哪个素材读到的（素材 id，可加位置，如 a3#p2、a5@120s），方便后面引用画面和原话。
   用户提供的真实资料中的具体信息（卖点及顺序、价格、日期）保留出处。创作要求写入 intent_clues，
   其中的虚构桥段、预期效果、设计目标不能变成已发生的事实。需求文档本身并非现场画面。
2) 找出意图线索：文件名、手动截取的痕迹、像大纲或文案的文本、素材的组合方式，并说明它暗示了什么。
3) 写出缺口：要做成一条好看的片子还缺什么（画面、声音、情节、信息量）。区分必须补的内容与可选的丰富手段。用户限定只用现有素材时，先考虑调整叙事、缩小范围或留白。
4) 写出你不确定的地方和原因。不确定就写进 uncertain，不要猜一个写进结论。
   每条标 kind：intent = 影响片子怎么做、只有用户能回答（例如这段文字是不是用户写的、两段视频是不是必须用）；
   fact = 查资料就能解决的（例如日期、数字、地点名称、用户大纲里素材没覆盖的说法）。fact 留在待核实清单，不能宣称已核实。
   素材没覆盖的说法不等于错：用户大纲里的情节很可能是对的、只是素材没收全，不要据此怀疑用户的意图。
   不同类型的片子对事实的要求不同（见下），vlog、故事类不需要为事实细节标 uncertain。
只有文字也可能把需求说得很清楚。无需因为没有上传画面，就假定用户还会补拍或要求他证明创意归属。
用户的创作要求和故事稿不能作为真实事件的证据。不要把未核实的细节说成已经发生，示意或虚构内容要说明性质。没有上传素材时，从要求本身提炼主题，不要把要求当成一篇待引用的文献。
{genres}
只输出一个 JSON 对象，不要 markdown，不要解释。"""

UNDERSTAND_PROMPT = """素材卡（共 {n} 个）：
{cards}

输出 JSON：
{{
  "topic": "一句话概括想拍的主题，把缺什么留给 gaps",
  "material_profile": "素材构成概括（例如：只有 1 份文档 / 3 张照片 / 2 段视频 + 5 篇新闻 + 1 段像大纲的文字）",
  "people": [{{"name": "", "role": "", "evidence": ["a1"]}}],
  "timeline": [{{"date": "YYYY-MM", "event": "", "evidence": ["a2#§3"]}}],
  "thesis_candidates": [{{"text": "", "evidence": ["a7"]}}],
  "intent_clues": [{{"clue": "看到了什么", "suggests": "暗示用户想要什么", "evidence": ["a1"]}}],
  "relations": [{{"type": "same_event/same_person/duplicate/sequence", "assets": ["a1","a2"], "note": ""}}],
  "usable_visuals": [{{"asset": "a1", "what": "可用的画面", "seconds": 估计可用秒数}}],
  "key_facts": ["用户写下的具体信息，原样保留（如：卖点1 续航 12 小时；首发价 1299 元，周年庆 999 元）"],
  "likely_genre": "最可能的片子类型（一句话描述）",
  "genre_key": "类型代号，只能是 investigative / explainer / story / vlog / commercial / opinion 之一",
  "gaps": ["缺什么"],
  "enrich_plan": [{{"need": "要补什么（画面/背景信息/情节/声音…）", "how": "检索什么、生成什么，或请用户补什么"}}],
    "uncertain": [{{"about": "", "why": "", "options": ["可能性 A", "可能性 B"],
                   "kind": "fact"}}]
}}"""


_IDEA_SYSTEM = """你在读用户的创作要求。当前只有用户的文字，先把他已经说清的事准确记下来。
保留原题、受众、想看的过程或结局、指定的声音与画面、限制和原稿中的细节。未指定的拍法留给导演。
不要替用户加结论、案例、课程提纲、分镜或备选方案。不要把还没写的剧本、没上传的素材或未选的偏好列作缺口。
gaps 只列影响原意的矛盾或确实缺失的必要依据。uncertain 只记要核实的事实（kind 填 fact）、只有用户能澄清的关键歧义（kind 填 intent）。
用户的设想不能证明真实事件。区分创作空间和事实要求，演绎需要标明性质。
{genres}
只输出一个 JSON 对象。"""

_IDEA_PROMPT = """按下面格式提取用户的原意。能直接摘录就用原话。无对应内容的列表留空。
{
  "topic": "用户想拍什么，一句话",
  "material_profile": "已有的文字写了什么",
  "intent_clues": [{"clue": "用户原话", "suggests": "明确要求"}],
  "key_facts": ["要求中出现的具体信息，保留限定"],
  "likely_genre": "最可能的片子类型", "genre_key": "类型代号",
  "gaps": [],
  "uncertain": [{"about": "待确认的一件事", "why": "具体原因", "kind": "fact"}]
}"""


def _card_text(card: AssetCard) -> str:
    data = card.brief()
    if card.transcript:
        data["transcript_excerpt"] = " ".join(s["text"] for s in card.transcript)[:1200]
    return json.dumps(data, ensure_ascii=False)


def understand(llm: LLM, cards: list[AssetCard], max_images: int = 8, *, notes: str = "") -> dict:
    valid = [c for c in cards if not c.error or c.summary]
    idea = not cards and bool(notes.strip())
    prompt = _IDEA_PROMPT if idea else UNDERSTAND_PROMPT.format(
        n=len(cards), cards="\n".join(_card_text(c) for c in cards))
    if notes:
        prompt += "\n用户对剪辑的要求（用于把握意图，不作为事实来源）\n" + notes
    with_preview = [c for c in valid if c.preview and Path(c.preview).exists()][:max_images]
    content: list[dict] | str = prompt
    if with_preview:
        labels = "，".join(f"第{i + 1}张={c.id}" for i, c in enumerate(with_preview))
        content = [{"type": "text", "text": prompt + f"\n\n附图是部分素材的预览（{labels}）。"},
                   *[image_part(c.preview, max_side=1024) for c in with_preview]]
    kinds = sorted(c.kind for c in cards)
    system = (_IDEA_SYSTEM if idea else UNDERSTAND_SYSTEM).replace("{genres}", genres.overview())
    result = chat_json(llm, system + _source_guidance({"asset_kinds": kinds}), content)
    _check_evidence(result, {c.id for c in cards})
    # Some providers copy the schema's explanation into the enum. Only
    # unambiguous kinds can reach the pipeline's separate fact-check list.
    if isinstance(result.get("uncertain"), list):
        for row in result["uncertain"]:
            if isinstance(row, dict) and isinstance(row.get("kind"), str):
                match = re.fullmatch(r"(fact|intent)\s*(?:[（(][^）)]+[）)])?", row["kind"].strip().lower())
                if match:
                    row["kind"] = match[1]
    result["asset_kinds"] = kinds  # ground truth for situation rules
    return result


def _idea_only(understanding: dict, brief: Brief) -> bool:
    note = brief.fields.get("creative_note")
    return (understanding.get("asset_kinds") == [] and note is not None and note.locked
            and isinstance(note.value, str) and bool(note.value.strip()))


def _planning_context(understanding: dict, brief: Brief) -> dict:
    """For a bare idea each reading gets the actual request, not the first model's pitch."""
    if not _idea_only(understanding, brief):
        return understanding
    # The entire request is already passed as a locked field. Preserve unresolved
    # questions, never an earlier model's suggested answers or proposed outline.
    unresolved = [{k: q[k] for k in ("kind", "about", "why") if k in q}
                  for q in understanding.get("uncertain") or [] if isinstance(q, dict) and q.get("about")]
    return {"asset_kinds": [], "uncertain": unresolved}


_EVID = re.compile(r"^(a\d+)")


def _check_evidence(node, ids: set[str]) -> None:
    """Mark evidence that cites an asset id that does not exist (model hallucination)."""
    if isinstance(node, dict):
        ev = node.get("evidence")
        if isinstance(ev, list):
            bad = [e for e in ev if not (_EVID.match(str(e)) and _EVID.match(str(e)).group(1) in ids)]
            if bad:
                node["evidence_unverified"] = bad
                node["evidence"] = [e for e in ev if e not in bad]
        for v in node.values():
            _check_evidence(v, ids)
    elif isinstance(node, list):
        for v in node:
            _check_evidence(v, ids)


# --------------------------------------------------------------------------
# Brief + questions
# --------------------------------------------------------------------------

_QUESTION_GUIDANCE = """写给第一次剪片的人。每次只问一件事，用片中具体的人、物或动作把问题说清楚。
text 用一句自然的问话。why 说清这个选择会改变哪一处画面、声音或意思，不渲染选错的后果。
每题给 2-4 个能直接选的短答案，两个就能讲清时别凑数。把差别放在开头，用并列短语比较同一件事。
选项原文会成为剪辑要求，单独读也要知道怎么做。别写“是”“按原要求”“我想调整”，别重复题目、加编号或用行话。
可调整的偏好设 allow_delegate=true，结合用户目标和现有素材选一个稳妥的建议。一般剪辑细节直接安排。
需要本人确认的授权、身份、承诺，或会改变原意且只有本人能澄清的歧义和冲突，放进 questions，每件事用独立的
understanding.英文短名，设 allow_delegate=false。default 仍填有效选项 id，不能默认已获许可、已作承诺或已证实。
不能把必须本人回答的事藏进普通偏好。不要因缺少素材就假设存在权利争议。"""

_SCENE_GUIDANCE = """先试着讲出一小段能拍出来的事。画面里谁或什么值得多看一眼，发生了什么，观众怎么察觉？
把术语和图例暂时遮住。如果只剩图标亮起、标签移动或人物对着屏幕点头，换到真正发生变化的地方。
画面有自己的信息，旁白解释眼睛看不出的原因。教人制作时，演出改变做法的那一下，并让观众能判断它有什么用。
先按用户指定的形式做。实录要有原片，示意要说明性质。指定图解、原文、静态展示、非叙事作品或专业操作时保留它们的表达方式。
"""

INTENT_SYSTEM = """你是导演。根据素材理解，推断这条片子的 Brief，并起草要问用户的问题。
{genres}
规则：
1) Brief 每个字段给出 value、confidence（0-1，诚实评估；仅凭常识默认的不超过 0.4）、evidence（素材 id 或线索）、source（inferred 或 default）。
   用户已确认的字段（locked）原样保留。
2) 先从用户原话中找答案。明确的剪辑要求也属于已确认信息，换一个推断角度不能推翻它。用途、主题已经说清楚时，
   不要重问。不要把导演可以自行确定的构图、剪点、秒级分配、技术实现或缺少偏好当成必须打断用户的难题。
   只有会明显改变成片且目前无法判断的关键问题才请用户决定。待核实的事实留在核查清单。
3) 有具体素材来源不明或缺少关键段落，才问是否能用或是否会补。不要把需求稿当成要入镜的素材。
   价格、在线处理和生成权限由产品另行确认，不能在这里替用户授权。缺画面时先说明可行做法和限制。
4) 没有要问的就让 questions 为空。同一选择只问一次，类型代号 genre_key 仅供内部使用。画幅已明确时，无需再确认平台，只有发布要求互相冲突才问。
5) 如果用户只给了主题，在 thesis 里写他想讲明白的事，把你想到的例子和拍法留在 visual。未指定的片型偏好不能变成禁令。
""" + _SCENE_GUIDANCE + _QUESTION_GUIDANCE + """
只输出一个 JSON 对象，不要 markdown，不要解释。"""

INTENT_PROMPT = """素材理解：
{understanding}

用户已确认的字段（不要改）：
{locked}

Brief 字段说明：
{fields}

输出 JSON：
{{
  "brief": {{
    "字段名": {{"value": ..., "confidence": 0.0, "evidence": ["..."], "source": "inferred|default"}}
  }},
  "questions": [
    {{
      "subject": "brief.字段名 或 understanding.英文短名",
      "text": "一句话问清一个选择",
      "why": "一句话说清对这条片子的影响",
      "options": [{{"id": "o1", "label": "可独立执行的短答案", "detail": "必要时补一句，否则留空"}}],
      "default": "o1",
      "allow_delegate": true,
      "rework_cost": "high|medium|low",
      "confidence": 当前对推荐项的把握 0-1
    }}
  ]
}}"""

FIELD_DOC = {
    "purpose": "用途：科普/宣传/带货/记录/回顾/教程/观点…",
    "platform": "用户指定的发布平台和画幅。只定了画幅就填画幅，不要猜平台。",
    "duration_s": "时长，秒（整数）",
    "genre": "片子类型：调查解说/产品宣传/旅行vlog/活动回顾/教程/观点短片…（第一个词写类型本身，补充说明放后面）",
    "genre_key": "类型代号：investigative / explainer / story / vlog / commercial / opinion 之一",
    "thesis": "核心观点或一句话故事",
    "audience": "受众",
    "tone": "调性：克制/热血/温暖/幽默/冷峻…",
    "structure": "建议的叙事顺序。普通观众听完能复述发生了什么？按实际观察、选择和后果展开。避免列课程目录，尊重用户明确要求的提纲。",
    "visual": "描述最值得看的瞬间、主体和可见的细节。先考虑已有素材。用户没指定媒介时，具体拍法留给各个方向决定。",
    "voiceover": "旁白：{enabled, voice 风格, 语速}",
    "music": "音乐：{enabled, mood}",
    "must_use": "必须用的素材 id 列表",
    "avoid": "禁区列表",
}


def infer_brief(llm: LLM, understanding: dict, book: QuestionBook, prior: Brief | None = None) -> Brief:
    """Infer a brief in a single model call."""
    prior = prior or Brief()
    activity.step("perspectives", total=1)
    data = _brief_sample(llm, understanding, prior, lens=None)
    activity.step("perspectives", done=1, total=1)
    brief = _brief_from_sample(data, prior)
    for raw in data.get("questions") or []:
        q = _question(raw, len(book.questions) + 1, brief)
        if q is not None:
            book.ask(q)
    _ground_recommendations(understanding, brief, book)
    _ensure_low_confidence_asked(brief, book)
    return brief


def _brief_sample(llm: LLM, understanding: dict, prior: Brief, lens: str | None) -> dict:
    locked = {k: f.value for k, f in prior.fields.items() if f.locked}
    prompt = INTENT_PROMPT.format(
        understanding=json.dumps(_planning_context(understanding, prior), ensure_ascii=False, indent=1),
        locked=json.dumps(locked, ensure_ascii=False) if locked else "（无）",
        fields="\n".join(f"- {k}: {v}" for k, v in FIELD_DOC.items()),
    )
    if lens:
        prompt += f"\n\n推断时请站在这个角度：{lens}"
    system = INTENT_SYSTEM.replace("{genres}", genres.overview())
    return _normalize_sample(chat_json(llm, system + _source_guidance(understanding), prompt))


def _normalize_sample(data: dict) -> dict:
    """Models sometimes return a bare value for a field instead of {value, confidence, ...}."""
    fields = data.get("brief") if isinstance(data.get("brief"), dict) else {}
    for name, raw in list(fields.items()):
        if not isinstance(raw, dict) or "value" not in raw:
            fields[name] = {"value": raw, "confidence": 0.3, "evidence": [], "source": "default"}
    data["brief"] = fields
    if not isinstance(data.get("questions"), list):
        data["questions"] = []
    return data


def _brief_from_sample(data: dict, prior: Brief) -> Brief:
    brief = prior.model_copy(deep=True)
    for name in FIELD_COST:
        if name in brief.fields and brief.fields[name].locked:
            continue
        raw = (data.get("brief") or {}).get(name)
        if not isinstance(raw, dict):
            brief.fields[name] = BriefField(value=None, confidence=0.0, source="default")
            continue
        brief.fields[name] = BriefField(
            value=raw.get("value"),
            confidence=max(0.0, min(1.0, float(raw.get("confidence") or 0))),
            evidence=[str(e) for e in raw.get("evidence") or []],
            source="inferred" if raw.get("source") == "inferred" else "default",
        )
    brief.version += 1
    return brief


# --------------------------------------------------------------------------
# Brief by disagreement
# --------------------------------------------------------------------------

# Independent stances. Sampling the same prompt three times gives near-identical
# answers; different stances surface where the materials genuinely allow more
# than one reading.
LENSES = (
    "从原意出发。挑用户特意留下的细节，沿着这个人、物或动作往下看，找到最能体现他原意的一个瞬间。",
    "从观众的切身感受出发。设想他就在现场。哪个声音、动作或意外会让他停下来？接着他会想知道什么？",
    "从结果或证据出发。哪一处真实的变化、对照或痕迹最有说服力？倒推那个关键瞬间。创作可以设计情境，纪实先看依据。",
)

COMPARE_SYSTEM = """你是负责最终取舍的导演。先读用户的原话，再看各份建议。用户明确的要求优先，冲突的猜测直接舍弃。
逐项比较剩下的做法。只有观众看完会觉得是明显不同的片子，才算真正分歧。导演可以自行决定的实现细节要合并。
三份建议也可能一起走偏。若都在念提纲，回到选题另想一个能演出来的场面。别向用户提样本编号、内部字段、模型意见或评分。
""" + _SCENE_GUIDANCE + _QUESTION_GUIDANCE + """
只输出一个 JSON 对象，不要 markdown，不要解释。"""

COMPARE_PROMPT = """用户亲自确认的要求（包括 creative_note 的创意说明）：
{locked}
已有哪些素材：
{assets}
各份建议：
{samples}

候选的补充问题：
{drafted}

一、依次检查下面的字段：
{fields}
先排除违背要求或凭空增加限制的意见。画幅相同而具体平台未定、同一动作如何分配几秒、同一观感的不同措辞、
同一份资料与其中的段落编号等，不构成不同创作意图。创意稿规定要讲什么，不能强制当作画面使用。
可以兼容的意见合并为 agree=all。其余只在两种做法都可行且观众能感到实质区别时保留分歧。
{always} 这些关键决定保留确认入口。用户已有要求时，在 value 和推荐选项里写出具体要求，其他选项也要符合要求。
若用户已给出用途或想表达的主题，分别把 creative_note 中对应的连续原文短句放入 purpose 或 thesis 的 user_quote。
未提到的留空，不能编造或改写。其余字段一致时不给选项。genre_key 只在内部记录，不向用户展示类型代号。需要选片型时用 genre 描述观众会看到什么。
用户已定画幅时只保留这个要求，平台未定不算分歧。发布要求有实质冲突时，另列需要本人决定的问题。
fields 里的选项都是可委托的偏好。先想观众会感到什么区别，再写选项。why_differs 只说本片值得考虑的一处取舍。
推荐项适用于不同方向，别在其中写死某个自拟案例或分镜。画幅、旁白、配乐各管一件事，不能借这些选项绑定画面或提纲。
{option_rules}

二、补充问题只保留尚未决定、上面没有覆盖且确实需要用户回答的事。没有就给空列表。
同一问题出现几次也只问一次，不能因多位导演提到就反复问。仅有一段视频时，保留剪成什么形式的选择。
逐条判断是否必须本人确认，即使候选问题没有 allow_delegate 标记。实际存在的来源、授权或后续补拍疑问要点明具体素材和用途。
必须本人决定的疑问单独列入 questions，不得被 fields 的建议覆盖。仅因没上传素材、没有音乐文件或技术实现待定，不追问是否授权、提供或付费。
事实核查另列，不能经默认答案变成已证实的事实。

输出 JSON：
{{
  "fields": {{
    "字段名": {{
      "agree": "all|two|none",
      "user_quote": "仅在用途或主题有明确原话时填写，否则空字符串",
      "value": "保留用户要求，给出与推荐项一致的可行做法。三份建议都不合适时重新构思",
      "options": ["有分歧或需确认时列出 2-4 个短答案，每个都是字符串，否则为空"],
      "recommended": 推荐的选项序号（从 0 开始，选最能实现用户目标的可行做法）,
      "why_differs": "一句话说清选择对观看的影响，不重复选项，无需解释时留空"
    }}
  }},
  "questions": [
    {{"subject": "understanding.英文短名", "text": "一句话问清一个选择", "why": "对这条片子的具体影响",
      "options": [{{"id": "o1", "label": "可独立执行的短答案"}}], "default": "o1", "allow_delegate": true,
      "rework_cost": "high|medium|low", "confidence": 0.5}}
  ]
}}"""

AGREE_CONFIDENCE = {"all": 0.85, "two": 0.55, "none": 0.25}

# Decisions whose wrong guess means redoing the whole film. Three readings can
# share the same blind spot (e.g. none of them thinks of 3D animation), so
# agreement alone is not enough to skip asking.
ALWAYS_CONFIRM = ("duration_s", "platform", "visual", "voiceover", "music")

# What the options of an always-confirmed field must differ in. Without this
# the model offers three voice timbres instead of asking whether to narrate.
OPTION_RULES = {
    "visual": "用本片的主体和动作区分拍法，说清哪些能直接用、哪些需要补，考虑获取成本。"
              "可选原片动作、检索可授权的照片和视频、内置动画、获准的 AI 图像和视频（须标注）或补拍。"
              "只有文稿也先找可以呈现的行动和变化。别因为缺原片就默认推荐全片用流程图和字卡。"
              "不要把内部选用的模板、逐项点亮或分屏排版写成用户偏好。让用户选想看哪种经历、实验或观察视角。"
              "若会演示操作，写清观众会看到哪个对象怎样改变。简化示意和真实录屏要分清。"
              "尊重有意的文字作品、章节和引语。除非用户要求，避免推荐逐页读标题。区分少用和禁用。",
    "voiceover": "区分谁来讲、讲多少或不加旁白。可让动作自己说话、用旁白点出关键处或从某个人的视角讲。"
                 "原片确有对白才可选保留原声加字幕。不要只换音色或替真人编造自述。",
    "music": "区分不配乐、关键时刻才进音乐或一路轻伴。确有现场声才提哪些声音值得留下。和旁白的选择分开。",
    "platform": "按观看场景说清横屏或竖屏。平台已知时用实际名称，未知时别替用户指定发布平台。",
    "duration_s": "每项以具体秒数开头，后接该长度能保留的内容。更长的选择要能多看见一件事，说明是否需要补素材。"
                  "不写时长区间，不靠相近的秒数凑选项。",
    "purpose": "用途未知时，即便判断一致也给 2-4 个选择。说清打算给谁看、希望对方看完能做什么。",
    "thesis": "主题未知时，即便判断一致也给 2-4 个具体角度。沿着片中不同的人、细节或问题展开，别强加寓意或杜撰情节。",
}

FIELD_QUESTIONS = {
    "purpose": "这条片子主要用来做什么？",
    "platform": "准备发到哪里，横着看还是竖着看？",
    "duration_s": "想剪多长？",
    "thesis": "最想让观众记住什么？",
    "genre": "你想看哪种拍法？",
    "genre_key": "你想看哪种拍法？",
    "visual": "画面主要怎么拍或怎么找？",
    "voiceover": "想让谁来讲，还是只看画面？",
    "music": "想听到哪些声音？",
    "structure": "故事想从哪里讲起？",
    "must_use": "哪些素材一定要出现？",
    "avoid": "有没有需要避开的内容？",
}

# purpose / thesis are asked even on agreement only when the materials carry no
# explicit statement of intent from the user (no outline, notes or brief-like text).
CONDITIONAL_CONFIRM = ("purpose", "thesis")


def _format_chosen(brief: Brief) -> bool:
    """A specific output shape is enough; do not guess a distribution platform."""
    from va.agent.finishing import _ASPECT_TOKEN, _ASPECTS, frame_size

    note = brief.fields.get("creative_note")
    if not note or not note.locked or not isinstance(note.value, str):
        return False
    text = re.sub(r"\s*[:：]\s*", ":", note.value.lower())
    tokens = set(_ASPECT_TOKEN.findall(text))
    formats = [size for size, words in _ASPECTS.items() if tokens.intersection(words)]
    if len(formats) != 1:
        return False
    if re.search(r"(?:横|竖)(?:屏|版)(?:的)?(?:素材|原片|原视频|吗|合适吗)|(?:画幅|比例|横竖屏)(?:还)?(?:待定|没定|未定)", text):
        return False
    # Reuse the renderer's handling of exclusions and descriptions of the
    # *input*. A real request takes precedence even over a contrary fallback.
    other = next(words[0] for size, words in _ASPECTS.items() if size != formats[0])
    return frame_size(Brief(fields={"creative_note": note}), {"aspect_ratio": other}) == formats[0]


def _skip_preference(name: str, brief: Brief) -> bool:
    return name == "genre_key" or (name == "platform" and _format_chosen(brief))


def infer_brief_by_disagreement(
    llm: LLM, understanding: dict, book: QuestionBook, prior: Brief | None = None,
    samples: list[dict] | None = None, sample_llm: LLM | None = None,
) -> tuple[Brief, dict]:
    """Infer the Brief from three independent readings and ask where they disagree.

    Returns (brief, report). `report` keeps the raw samples and the per-field
    comparison so the UI and evaluation can show why a question was asked.

    sample_llm: the readings only need to be independent opinions, so a fast
    model is enough (21 s vs 145 s per reading on g06); `llm` does the compare."""
    prior = prior or Brief()
    if samples is not None:
        samples = [_normalize_sample(dict(x)) for x in samples]
    else:
        from concurrent.futures import ThreadPoolExecutor, as_completed

        activity.step("perspectives", total=len(LENSES))
        readings = {}
        with ThreadPoolExecutor(max_workers=len(LENSES)) as pool:
            pending = {pool.submit(_brief_sample, sample_llm or llm, understanding, prior, lens): i
                       for i, lens in enumerate(LENSES)}
            for future in as_completed(pending):
                try:
                    readings[pending[future]] = future.result()
                except (ValueError, RuntimeError):
                    continue  # one bad reading should not sink the run
                activity.step("perspectives", done=len(readings), total=len(LENSES))
        # Record arrivals immediately but keep A/B/C in the original lens order.
        samples = [readings[i] for i in sorted(readings)]
        if not samples:
            raise RuntimeError("all Brief readings failed")
    activity.step("compare")
    compare = _compare_samples(llm, samples, prior, understanding)

    brief = prior.model_copy(deep=True)
    sample_briefs = [_brief_from_sample(s, prior) for s in samples]
    for name in FIELD_COST:
        if name in brief.fields and brief.fields[name].locked:
            continue
        verdict = (compare.get("fields") or {}).get(name) or {}
        agree = verdict.get("agree") if verdict.get("agree") in AGREE_CONFIDENCE else "none"
        own = [b.fields.get(name) for b in sample_briefs if b.fields.get(name)]
        self_reported = sum(f.confidence for f in own) / len(own) if own else 0.0
        # Agreement across independent readings sets the level; a low
        # self-reported number can still pull it down, never up.
        confidence = min(AGREE_CONFIDENCE[agree], max(self_reported, 0.2))
        evidence = sorted({e for f in own for e in f.evidence})[:8]
        brief.fields[name] = BriefField(
            value=verdict.get("value", own[0].value if own else None),
            confidence=round(confidence, 2),
            evidence=evidence,
            source="inferred" if any(f.source == "inferred" for f in own) else "default",
        )
    brief.version += 1

    user_stated = _user_stated_intent(understanding)
    for name in FIELD_COST:
        verdict = (compare.get("fields") or {}).get(name) or {}
        f = brief.fields.get(name)
        quote = verdict.get("user_quote")
        stated = user_stated or (isinstance(quote, str) and len(quote.strip()) >= 2
                                  and quote in str(prior.get("creative_note") or ""))
        always = name in ALWAYS_CONFIRM or (name in CONDITIONAL_CONFIRM and not stated)
        if not f or f.locked or _skip_preference(name, brief) or (verdict.get("agree") == "all" and not always):
            continue
        options = [str(o) for o in verdict.get("options") or [] if str(o).strip()][:4]
        if len(options) < 2:
            continue
        rec = verdict.get("recommended")
        default = f"o{int(rec) + 1}" if isinstance(rec, (int, float)) and 0 <= int(rec) < len(options) else "o1"
        why = str(verdict.get("why_differs") or "")
        if not why:
            why = "已选好建议做法，需要时可以调整。"
        book.ask(Question(
            id=f"q{len(book.questions) + 1:02d}",
            subject=f"brief.{name}",
            stage="g0",
            asked_by="intent(confirm)" if always and verdict.get("agree") == "all" else "intent(disagreement)",
            text=FIELD_QUESTIONS.get(name, f"{FIELD_LABEL[name]}有什么偏好？"),
            why=why,
            options=[Option(id=f"o{i}", label=o) for i, o in enumerate(options, start=1)],
            default=default,
            affects=[f"brief.{name}"],
            rework_cost=FIELD_COST[name],
            confidence=f.confidence,
        ), force=always)
    # Questions the readings drafted (merged and deduped by the compare step). When one
    # targets a Brief field that already has a generic field question, the merged one is
    # the better-phrased question the readings actually wanted to ask, so it replaces it.
    for raw in compare.get("questions") or []:
        # Filtered model questions must not consume ids later reused by a guard.
        q = _question(raw, len(book.questions) + 1, brief)
        if q is None:
            continue
        q.asked_by = "intent(merged)"
        existing = next((x for x in book.questions if x.subject == q.subject and x.status == "open"), None)
        field = q.subject.removeprefix("brief.")
        if existing is not None and field in ALWAYS_CONFIRM:
            # A must-confirm field keeps its own question (its options are the field's
            # values); a merged question about the same field asks something else
            # (e.g. "wait for more material?"), so it gets its own subject instead.
            q.subject = f"understanding.{field}_detail"
        elif existing is not None and existing.asked_by.startswith("intent(") and existing.asked_by != "intent(merged)":
            existing.status = "superseded"
        book.ask(q, force=True)
    _ensure_situation_questions(understanding, book)
    _ground_recommendations(understanding, brief, book)
    _ensure_low_confidence_asked(brief, book)
    return brief, {"samples": samples, "compare": compare}


_NEEDS_SHOOT = re.compile(r"补拍|待拍|现场拍摄|实地拍摄|实景跟拍|实拍(?!感|质感|风格|效果)|(?:上传|提供)原片")
_NEEDS_RECORDING = re.compile(r"现场(?:动作|环境|自然|录制)?声|同期声|原声|实录|真实录音|补录|现场录音")
_GENERATED = re.compile(r"AI\s*(?:生成|示意|视频|图像|图片|绘制)|生成(?:画面|视频|图片|镜头|影像)", re.IGNORECASE)
_SILENT = re.compile(r"(?:全片|整片|全程|成片)(?:保持|完全|都)?(?:静音|无声|不要声音)|^(?:静音|完全静音|默片|无声片)$")
_NO_MUSIC = re.compile(r"(?:不|无|别)(?:要|加|用|使用)?(?:配乐|音乐|背景音乐)")
_NO_VOICE = re.compile(r"(?:不|无|别)(?:要|加|配|用|使用)?(?:旁白|解说|配音)")
_DURATION_GIVEN = re.compile(r"秒|分钟|小时|半分|时长|片长|\d\s*(?:s|min)\b|\d[:：]\d", re.IGNORECASE)
_GRAPHIC_TREATMENT = re.compile(
    r"信息图|图解|图表|流程(?:图|动画)|步骤图|卡片式|字卡|文字卡|关键词(?:字幕|动画)|"
    r"大字(?:字幕|标题)|字幕片|纯文字|动排|幻灯片|课件|可视化|infographic|\bslides?\b|typography", re.IGNORECASE)
_DRAWN_TREATMENT = re.compile(r"动画|插画|分层原画|绘本|手绘|剪纸|定格|卡通|水墨|漫画|animation|illustration", re.I)


def _requested(text: str) -> str:
    from va.agent.planner import _visual_intent

    return re.sub(r"(?:不方便|不是|不作|不会|不靠|不依赖|没有|无)(?:补拍|实拍|同期声|现场声|原声|补录)", "",
                  _visual_intent([text]))


def _needs_original(brief: Brief) -> bool:
    from va.agent.planner import _source_limits, requires_footage

    local, _, _ = _source_limits(brief)
    note = _requested(str(brief.get("creative_note") or ""))
    return local or requires_footage(brief) or bool(re.search(
        r"补拍|现场拍摄|实拍(?!感|风格|质感|效果)|真实记录|真人真事|纪录片(?!感|风格|质感)|"
        r"(?:只|仅)(?:使用|用|保留)(?:自己|我|用户)的(?:素材|原片|视频)", note))


def _unavailable_visual(text: str, allowed: set[str]) -> bool:
    text = _requested(text)
    if _NEEDS_SHOOT.search(text) and not re.search(r"可授权|检索|图库", text):
        return True
    return bool(_GENERATED.search(text) and (
        not allowed or ("视频" in text and "ai_video" not in allowed)
        or (re.search("图片|图像", text) and "ai_image" not in allowed)))


def _visual_sources(brief: Brief, budget: AIBudget | None) -> set[str]:
    # Only an explicit limit vetoes a conditional proposal. Neither branch grants access.
    possible = budget.affordable(0) if budget else ("ai_image", "ai_video")
    return set(possible) - set(generation_exclusions(brief))


def _picture_source(kinds: list, generated: bool, no_stock: bool) -> str:
    if "image" in kinds:
        return "用已有照片和动画呈现关键变化"
    if generated:
        return "用 AI 视频呈现关键动作，标明为示意"
    if no_stock:
        return "用动画演示关键变化"
    return "查找可授权的视频，用能找到的画面讲清过程"


def _action_limit(understanding: dict, brief: Brief, budget: AIBudget | None) -> int | None:
    """A planning target only for all-generated action scenes without a requested runtime."""
    if (understanding.get("asset_kinds") != [] or not budget or "ai_video" not in budget.affordable(0)
            or "ai_video" in generation_exclusions(brief)
            or (brief.fields.get("duration_s") and brief.fields["duration_s"].locked)
            or (brief.get("genre_key") or understanding.get("genre_key")) not in ("story", "vlog")):
        return None
    note = str(brief.get("creative_note") or "")
    visual = str(brief.get("visual") or "")
    if (_DURATION_GIVEN.search(note) or not _GENERATED.search(visual)
            or not re.search(r"动作|运动|跟随|跟拍|过程|制作|手部|移动|动态|视频", note + visual)
            or re.search(r"照片|相册|图片|图像|静帧|插画|绘本|文字|字卡|图解|动画|资料|检索", _requested(note + "，" + visual))):
        return None
    minimum = video_seconds(0)
    clips = math.floor(budget.limit / (minimum * budget.video_per_sec) + 1e-9)
    return minimum * clips


def _ground_recommendations(understanding: dict, brief: Brief, book: QuestionBook) -> None:
    """G1 sees Brief values, but delegation later locks option labels. Repair both before G1."""
    from va.agent.finishing import _NO_FOLEY, requires_source_audio
    from va.agent.planner import _duration, _source_limits

    kinds = understanding.get("asset_kinds")
    if not isinstance(kinds, list) or "video" in kinds or _needs_original(brief):
        return
    budget = _idea_budget()
    allowed = _visual_sources(brief, budget)
    wishes = " ".join(str(f.value) for f in brief.fields.values() if f.locked)
    _, _, no_stock = _source_limits(brief)
    foley = not (_NO_FOLEY.search(wishes) or _SILENT.search(wishes)
                 or re.search("只(?:用|保留)(?:配乐|音乐|旁白)", wishes))
    questions = {q.subject.removeprefix("brief."): q for q in book.open()}
    for name in ("visual", "music", "voiceover", "duration_s"):
        field = brief.fields.get(name)
        q = questions.get(name)
        if not field or field.locked or (q and not q.allow_delegate):
            continue
        default = next((o for o in q.options if o.id == q.default), None) if q else None
        value = _text(field.value) or ""
        selected = default.label if default else value
        options = q.options if q else []
        alternatives = options[:3]
        target = None
        if name == "visual":
            unavailable = _unavailable_visual(selected, allowed) or _unavailable_visual(value, allowed)
            # A delegated preference becomes locked *after* the viewer picks a
            # direction. Don't let a speculative graphic treatment override it.
            if (not unavailable and _idea_only(understanding, brief)
                    and field.source in ("default", "inferred")
                    and (_GRAPHIC_TREATMENT.search(_requested(selected))
                         or _DRAWN_TREATMENT.search(_requested(selected)) and not _DRAWN_TREATMENT.search(_requested(wishes)))
                    and not _GRAPHIC_TREATMENT.search(_requested(wishes))):
                # Following the chosen direction is extra. All four manual choices may be valid.
                alternatives = options
                label = "按所选方向安排画面"
                why = "每个方向都有自己的拍法，也可以单独选一种。"
            elif not unavailable:
                if default and _GENERATED.search(_requested(selected)) and not _GENERATED.search(value):
                    field.value = selected
                continue
            else:
                label = next((o.label for o in [default, *options] if o and not _unavailable_visual(o.label, allowed)
                              and not (no_stock and re.search(r"可授权|检索|图库", o.label))
                              and re.search(r"可授权|检索|动画|示意|生成|AI|图库", o.label, re.IGNORECASE)), "")
                generated = (budget is not None or _estimate_first()) and "ai_video" in allowed
                if not label or (generated and _GENERATED.search(label) and re.search("已获|获准|经授权", label)
                                 and not re.search("动画|插画|图片|照片|图像", label)):
                    label = _picture_source(kinds, generated, no_stock)
                why = "没有上传视频。选实拍需要先补充原片。" if _NEEDS_SHOOT.search(selected) else "按当前画面预算选择。"
        elif name == "duration_s":
            target = _action_limit(understanding, brief, budget)
            seconds = _duration(selected) or _duration(field.value)
            if not target or not seconds or seconds <= target:
                continue
            label = f"{target} 秒"
            why = "按画面预算保留完整的动作。想剪得更长，可以补充视频。"
        else:
            if "audio" in kinds or requires_source_audio(brief):
                continue
            needs_sound = (name == "music" and foley and _NO_MUSIC.search(selected) and "拟音" not in selected
                           and re.search("动作声|音效|拟音|声音", _requested(wishes)))
            if not needs_sound and not _NEEDS_RECORDING.search(_requested(selected + "，" + value)):
                continue
            why = "没有上传现场录音。"
            if _SILENT.search(wishes):
                label = "全片静音" if name == "music" else "不加旁白"
            elif default and not needs_sound and not _NEEDS_RECORDING.search(_requested(selected)):
                label = selected
            elif name == "voiceover":
                voice = re.search("旁白|解说|配音", _requested(wishes)) and not _NO_VOICE.search(wishes)
                label = "加旁白" if voice else "不加旁白"
            else:
                music = wishes if re.search("音乐|配乐|器乐", wishes) else selected
                silent_music = _NO_MUSIC.search(music) or not re.search("音乐|配乐|器乐", music)
                label = "不配乐" if silent_music else "轻声配乐"
                if foley:
                    label = "按动作合成拟音，" + label
                    why += "可以按画面里的动作配声音。"
        if q:
            match = next((o for o in options if o.label == label), None)
            if not match:
                key = next(f"o{i}" for i in range(1, len(options) + 2) if all(o.id != f"o{i}" for o in options))
                match = Option(id=key, label=label)
                q.options = [match, *alternatives]
            q.default, q.why = match.id, why
        field.value = target if target is not None else label
        field.source = "default"


FORM_WORDS = ("剪成", "形态", "精华", "原片加字幕", "字幕版", "重新包装")


def _ensure_situation_questions(understanding: dict, book: QuestionBook) -> None:
    """Questions that a material situation always needs, whatever the model drafted.

    Only one video and nothing else: ask what to make of it.
    The model often folds this into a duration question with only explainer options.
    `understanding["asset_kinds"]` is filled by code from the asset cards."""
    if understanding.get("asset_kinds") != ["video"]:
        return
    asked = " ".join(q.text + " " + " ".join(o.label for o in q.options) for q in book.questions if q.status == "open")
    if any(w in asked for w in FORM_WORDS):
        return
    book.ask(Question(
        id=f"q{len(book.questions) + 1:02d}", subject="brief.form", stage="g0", asked_by="intent(situation)",
        text="只有这一段视频，想把它剪成什么？",
        why="同一段素材可以做成完全不同的片子，选错要整片重做。",
        options=[Option(id="o1", label="精华短片：挑最好看的几段，30-60 秒"),
                 Option(id="o2", label="重新包装成解说：加旁白和资料，1-3 分钟"),
                 Option(id="o3", label="原片加字幕：基本保留原长，只加字幕和轻包装")],
        default="o1", affects=["brief.duration_s", "brief.structure"], rework_cost="high", confidence=0.3,
    ), force=True)


def _user_stated_intent(understanding: dict) -> bool:
    """True when the materials include the user's own words about the film
    (an outline, notes, a brief). Then purpose/thesis need no extra confirmation."""
    for clue in understanding.get("intent_clues") or []:
        text = f"{clue.get('clue', '')} {clue.get('suggests', '')}"
        if any(k in text for k in ("大纲", "策划", "文案", "用户写", "用户自己写", "brief", "备注", "说明了")):
            return True
    return False


def _compare_samples(llm: LLM, samples: list[dict], prior: Brief | None = None,
                     understanding: dict | None = None) -> dict:
    table = {
        label: {k: (_normalize_sample(s)["brief"].get(k) or {}).get("value") for k in FIELD_COST}
        for label, s in zip("ABC", samples)
    }
    drafted = [
        {"from": label, "subject": q.get("subject"), "text": q.get("text"),
         "options": [o.get("label") for o in q.get("options") or []]}
        for label, s in zip("ABC", samples)
        for q in s.get("questions") or []
        if not str(q.get("subject", "")).startswith("brief.")
    ]
    locked = {k: f.value for k, f in (prior or Brief()).fields.items() if f.locked}
    inventory = {k: v for k, v in _planning_context(understanding or {}, prior or Brief()).items()
                 if k in ("asset_kinds", "material_profile", "intent_clues", "uncertain")}
    prompt = COMPARE_PROMPT.format(
        locked=json.dumps(locked, ensure_ascii=False) if locked else "（无）",
        assets=json.dumps(inventory, ensure_ascii=False) if inventory else "（未提供）",
        samples=json.dumps(table, ensure_ascii=False, indent=1),
        drafted=json.dumps(drafted, ensure_ascii=False, indent=1) if drafted else "（无）",
        fields="\n".join(f"- {k}: {FIELD_DOC[k]}" for k in FIELD_COST),
        always="、".join(k for k in ALWAYS_CONFIRM if not _skip_preference(k, prior or Brief())),
        option_rules="仅对未指定的内容参考以下选择范围。\n" + "\n".join(f"- {k}：{v}" for k, v in OPTION_RULES.items()),
    )
    return chat_json(llm, COMPARE_SYSTEM + _source_guidance(understanding), prompt)


def _question(raw: dict, index: int, brief: Brief) -> Question | None:
    options = [
        Option(id=str(o.get("id") or f"o{i}"), label=str(o.get("label", "")), detail=str(o.get("detail", "")))
        for i, o in enumerate(raw.get("options") or [], start=1)
        if o.get("label")
    ][:4]
    if len(options) < 2:
        return None
    subject = str(raw.get("subject") or "understanding")
    field = subject.removeprefix("brief.")
    if field == "genre_key" or (field in brief.fields and brief.fields[field].locked):
        return None
    default = str(raw.get("default") or options[0].id)
    if default not in {o.id for o in options}:
        default = options[0].id
    cost = raw.get("rework_cost") if raw.get("rework_cost") in ("high", "medium", "low") else FIELD_COST.get(field, "medium")
    conf = raw.get("confidence")
    if conf is None and field in brief.fields:
        conf = brief.fields[field].confidence
    needs_owner = re.search(r"版权|肖像权|有权使用|获[得取]?授权|你(?:本人|自己)?(?:拍摄?|录制|创作|写)的吗",
                            str(raw.get("text") or ""))
    delegate = raw.get("allow_delegate", True) is True and not needs_owner
    if delegate and _skip_preference(field, brief):
        return None
    return Question(
        id=f"q{index:02d}",
        subject=subject,
        stage="g0",
        asked_by="intent",
        text=str(raw.get("text", "")),
        why=str(raw.get("why", "")),
        options=options,
        default=default,
        affects=[subject],
        allow_delegate=delegate,
        rework_cost=cost,
        confidence=max(0.0, min(1.0, float(conf if conf is not None else 0.5))),
    )


def _ensure_low_confidence_asked(brief: Brief, book: QuestionBook) -> None:
    """Contract C5: ask about unresolved high-cost user choices below 0.6 confidence.

    If the model forgot to ask, add a generic one so the gap is visible."""
    asked = {q.subject for q in book.questions}
    for name, f in brief.fields.items():
        if f.locked or FIELD_COST.get(name) != "high" or f.confidence >= 0.6 or _skip_preference(name, brief):
            continue
        if f"brief.{name}" in asked:
            continue
        value = f.value if f.value not in (None, "", []) else "（还没有推断）"
        book.ask(Question(
            id=f"q{len(book.questions) + 1:02d}",
            subject=f"brief.{name}",
            stage="g0",
            asked_by="intent(guard)",
            text=f"{FIELD_LABEL[name]}：按「{_short(value)}」来做可以吗？",
            why="这会影响整片，请核对一下。",
            allow_delegate=f.value not in (None, "", []),
            options=[Option(id="o1", label=f"可以，就按{_short(value)}"),
                     Option(id="o2", label="不对，我来说")],
            default="o1",
            affects=[f"brief.{name}"],
            rework_cost="high",
            confidence=f.confidence,
        ))


def _short(value, n: int = 30) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= n else text[:n] + "…"


# --------------------------------------------------------------------------
# Directions (G1)
# --------------------------------------------------------------------------

DIRECTION_SYSTEM = """你是导演。根据素材理解和 Brief，给第一次剪片的人 2-3 个值得挑的方向。
遵守所有已确认的要求，包括 creative_note。先找本片最吸引人的细节，再选不同的观看视角、揭示顺序或声画关系。
同一个主题也可以让人跟着不同的线索往下看。只换形容词、时长或音乐风格不算新方向。两个足够好就不凑第三个。
未确认的建议可以重想。只给选题时，从不同的具体场面挑方向，别让几个选项共用同一段自拟情节。用户给了情节或原片就保留它。
用户最先看到 name 和 logline。只读这两句就要能选。标题抓住一个具体动作、意象或疑问，简介再给出接下来的变化或收获。
用片中独有的细节，避免“方案一”、片型加“版”、给任何题材都能用的口号。别让每个标题都套同一句式。
hook 写出按下播放后第一眼看到或最先听到的事。可从现场声、动作中途、画面细节、已知事实、人物或问题进入。
气氛片可以静静开始，简报可以直接给信息。无需为区别方案强造悬念。用户指定开场时保留它，从后续展开上区分。
structure 里的每段推进一个动作、发现或感受。让后一段接住前一段，不要把开场、简介、第一段和旁白写成同一句话。
面向观众的文字中不提方向编号、素材 id、模板名或参数。具体来源写在 visuals，缺口和风险各归其位，没内容的列表留空。
交付前把各方向的名字和简介互换一遍。若换了也看不出区别，回到素材重选切入点。推荐理由只说最贴合用户需要的一点。
每个方向写清现有素材能支撑哪些场面、如何连起来、还缺什么、获取办法和成本。检索可授权的图片和视频，解释关系可用内置代码动画，允许生成时按需要用 AI 图像或视频补情境。生成内容要标注，不能生成真实具体人物或充当事件证据。
同一场戏内让观众始终能认出主体，衔接好动作和空间关系。需要隐去的细节向观众隐去，写给制作的 visuals 要讲清物件是什么、发生怎样的变化。不要用多张相似的静态图拼接同一连续动作。
独立字卡留给确实需要读的内容或用户想要的文字表达。别把文档的小标题直接当片中的分段页。动作缺失就写明要补的镜头，不能靠标签替代。保留有意义的悬念、反应和未决问题，不能把预期写成已实现的结果。
只有文字时可按要求构思画面，分清拟拍或拟生成的内容与已有素材，不杜撰现场记录、人物原话或未核实的结果。
做知识短片时，读准用户想了解的是现象、原理、做法还是使用效果。讲创作、设计或制作过程时，简介点明做的人改了什么，正片演出这个决定怎样影响结果。只演成品功能、到片尾才念几个术语会跑题。
只给题目时，各方向要让观众有不同的发现。去掉人物名和道具名，若仍是同一套步骤，就换一个观察角度。先决定这段靠什么吸引人，再按现有素材、题材和成本选择拍法。不同方向可以使用相同媒介，也可以不同。visuals 说清要看见的变化与可用来源，把图层清单、道具颜色、分秒调度和字幕排版留到制作阶段。
交稿前连看每段 visuals。拿掉标签，观众能指出哪里变了吗？若接连几段都在一张图上换内容，试着拍动作发生的地方、决定结果的局部和它带来的影响。指定文字作品、图解、专业演示或静态对照优先按要求做。
id 各不相同，recommended 填其中一个 id。duration_s 为正数秒，结构中各段 dur_s 相加等于总时长。
优先使用已有的画面和同期声。缺口写到 research_needs，检索和生成受用户约束和预算限制，不能承诺已经查到事实、获得授权、录制拟音或实现任意特效。不要许诺不存在的图标、物体动画、转场或声音。\n{templates}
按这条片子的类型规则处理事实和创作空间：
{playbook}
只输出一个 JSON 对象，不要 markdown，不要解释。"""

DIRECTION_PROMPT = """素材理解：
{understanding}

Brief（含置信度；locked=用户已确认）：
{brief}

输出 JSON：
{{
  "directions": [
    {{
      "id": "d1",
      "name": "一眼能记住的具体片名，4-8 字",
      "logline": "用一句话回答原题最吸引人的部分，讲做法时写出影响结果的那一步，尽量 40 字以内",
      "why_this": "为什么会是用户想要的（引用素材线索）",
      "platform": "", "duration_s": 0, "genre": "", "tone": "",
      "hook_type": "贴合本片的开场手法",
      "hook": "用一两句短话描述开头实际看到和听到什么，避免复述旁白",
      "structure": [{{"beat": "用短语点出这段发生的事", "dur_s": 0, "content": "一句话写观众看到或听到的新进展", "visuals": "这段最值得看的具体动作或细节，怎样接上前一段，用哪份素材或怎样补"}}],
      "visual": "最值得看的那个瞬间如何呈现，哪些画面能取得。不要列标题页、图形或标签清单",
      "voiceover": {{"enabled": true, "voice": "音色风格", "sample_line": "能直接念出来的第一句旁白，无旁白时留空"}},
      "music": {{"enabled": true, "mood": "用短语写听感，无配乐时留空"}},
      "material_coverage": 0.0,
      "fill_plan": ["缺口怎么补"],
      "research_needs": [{{"claim": "要补的信息、情节或画面", "search": "去哪查、搜什么、生成什么"}}],
      "risks": [""],
      "est_cost_level": "low|medium|high"
    }}
  ],
  "recommended": "d1",
  "recommend_reason": "这个方向最适合用户的一个具体原因"
}}"""


def _can_start(direction: dict, allowed: set[str], recording: bool, target: int | None) -> bool:
    """Check proposed sources, not descriptions of contingencies in risks or fill_plan."""
    from va.answers import direction_seconds

    visuals = [direction.get("visual")]
    visuals.extend(b.get("visuals") for b in direction.get("structure") or [] if isinstance(b, dict))
    for item in visuals:
        text = _text(item) or ""
        if _unavailable_visual(text, allowed):
            return False
        if not recording and re.search(r"只(?:用|保留|使用)(?:真实)?(?:现场声|同期声|原声)|必须补录", _requested(text)):
            return False
    return not target or (direction_seconds(direction.get("duration_s")) or 0) <= target


def _adapt_direction(original: dict, und: dict, brief: Brief, budget: AIBudget | None,
                     target: int | None) -> dict:
    """Reuse the dramatic arc, never a production plan for missing footage or recordings."""
    from va.agent.illustration import allowed as can_draw
    from va.agent.planner import _duration, _source_limits
    from va.answers import direction_seconds

    kinds = und["asset_kinds"]
    allowed = _visual_sources(brief, budget) if budget or _estimate_first() else set()
    _, _, no_stock = _source_limits(brief)
    draw = can_draw(brief)
    stock = re.compile(r"检索|图库|搜索|资料库|素材库|可授权|下载|retrieve_|stock", re.I)
    claimed = re.compile(r"已(?:经)?(?:获准|授权|获授权|购入|购买|生成|取得|找到|录制)|未经授权|需(?:要)?授权")

    def duration(value):
        seconds = direction_seconds(_duration(value))
        return seconds if seconds and seconds >= .01 else None

    def conflicts(text: str) -> bool:
        return bool(_NEEDS_SHOOT.search(text) or _NEEDS_RECORDING.search(text) or claimed.search(text)
                    or (no_stock and stock.search(text)) or (not draw and _DRAWN_TREATMENT.search(text))
                    or re.search(r"原片|原视频|录屏|现场跟拍|上传视频", text)
                    or ("image" not in kinds and re.search(r"(?:现有|已有|提供|上传)的?(?:照片|图片|画面)", text)))

    def story_text(value) -> str:
        text = value.strip() if isinstance(value, str) else ""
        if conflicts(text) or _GENERATED.search(text) or re.search(r"ai_(?:video|image)|生图|生视频", text, re.I):
            return ""
        return text

    idea = str(brief.get("creative_note") or und.get("topic") or brief.get("thesis") or "")
    name = story_text(original.get("name")) or str(und.get("topic") or idea)[:10]
    logline = story_text(original.get("logline")) or idea
    beats = []
    for row in original.get("structure") or []:
        if not isinstance(row, dict):
            continue
        beat, content = story_text(row.get("beat")), story_text(row.get("content"))
        # Keep independent staging notes, not a rejected source or a promise of
        # rights. A missing note is covered once by the direction's fill plan.
        visual = row.get("visuals")
        detail = "".join(story_text(s) for s in re.split(r"(?<=[。！？；])", visual)) if isinstance(visual, str) else ""
        content = content or beat or detail
        if content:
            beats.append({"beat": beat or content[:8], "content": content,
                          "visuals": detail if detail != content else "", "dur_s": duration(row.get("dur_s"))})
    if not beats:
        beats = [{"beat": name, "content": logline, "visuals": "", "dur_s": None}]

    source = _text(brief.get("visual")) or ""
    if (conflicts(source) or _unavailable_visual(source, allowed)
            or not re.search("检索|可授权|动画|示意|AI|生成|照片", source, re.IGNORECASE)):
        source = _picture_source(kinds, "ai_video" in allowed, no_stock)
        if conflicts(source):
            source = "沿用已有照片" if "image" in kinds else "按已确认的画面要求补足缺镜"
    durations = [b["dur_s"] for b in beats if b["dur_s"]]
    total = sum(durations) if len(durations) == len(beats) else None
    seconds = duration(brief.get("duration_s")) or duration(original.get("duration_s")) or total or target or 15
    if target:
        seconds = min(seconds, target)
    count = max(1, int(seconds // (video_seconds(0) if target else 1)))
    typical = sum(durations) / len(durations) if durations else 1
    for row in beats:
        row["dur_s"] = row["dur_s"] or typical
    if len(beats) > count:
        # Keep reveals and intermediate results in order when combining adjacent actions.
        compact = []
        for i in range(count):
            group = beats[round(i * len(beats) / count):round((i + 1) * len(beats) / count)]
            text = "".join(b["content"] if b["content"][-1] in "。！？" else b["content"] + "。" for b in group)
            compact.append({"beat": group[-1]["beat"], "content": text if len(group) > 1 else group[0]["content"],
                            "visuals": " ".join(dict.fromkeys(b["visuals"] for b in group if b["visuals"])),
                            "dur_s": sum(b["dur_s"] for b in group)})
        beats = compact
    # Allocate by original duration. For capped action clips, keep whole
    # seconds and leave at least one minimum billable clip for each later beat.
    weight, start = sum(b["dur_s"] for b in beats), 0
    minimum = video_seconds(0) if target else .01
    for i, row in enumerate(beats):
        remaining = len(beats) - i - 1
        end = seconds
        if remaining:
            share = round((seconds - start) * row["dur_s"] / weight, 0 if target else 2)
            end = min(start + max(minimum, share), seconds - minimum * remaining)
        weight -= row["dur_s"]
        row["dur_s"] = round(end - start, 6)
        start = end

    mix, voice = brief.get("music"), brief.get("voiceover")
    mute = _SILENT.search(idea)
    music = mix if isinstance(mix, dict) else {
        "enabled": bool(mix and not _NO_MUSIC.search(str(mix))), "mood": str(mix or "")}
    narrator = voice if isinstance(voice, dict) else {
        "enabled": bool(voice and not _NO_VOICE.search(str(voice))), "voice": str(voice or "")}
    sound = [mix] if isinstance(mix, str) and "拟音" in mix and not mute else []
    return {
        "id": "d-ready", "name": name, "logline": logline,
        "why_this": source, "platform": brief.get("platform") or original.get("platform"),
        "duration_s": seconds, "genre": brief.get("genre"), "tone": brief.get("tone"),
        "visual": source, "hook": story_text(original.get("hook")) or beats[0]["content"],
        "structure": beats, "voiceover": {"enabled": False} if mute else narrator,
        "music": {"enabled": False} if mute else music,
        "fill_plan": [source, *sound],
    }


def directions(llm: LLM, understanding: dict, brief: Brief, facts: list[dict] | None = None) -> dict:
    und = dict(_planning_context(understanding, brief))
    if facts:
        und["facts_to_verify"] = [f.get("about") for f in facts]
    # A plot invented by a previous reading must not be the premise of
    # *every* option. The actual story/constraints remain in creative_note.
    suggestions = {"structure", "thesis", "visual"} if _idea_only(understanding, brief) else {"structure"}
    fields = {k: f.model_dump() for k, f in brief.fields.items()
              if k not in suggestions or f.locked or f.source in ("user", "preference")}
    prompt = DIRECTION_PROMPT.format(
        understanding=json.dumps(und, ensure_ascii=False, indent=1),
        brief=json.dumps(fields, ensure_ascii=False, indent=1),
    )
    book = genres.pick(_text(brief.get("genre")) or understanding.get("likely_genre"), _text(brief.get("purpose")),
                       key=_text(brief.get("genre_key")) or understanding.get("genre_key"))
    from va.skills import SEQUENCE, guidance
    from va.sourcing import motion

    system = DIRECTION_SYSTEM.replace("{playbook}", genres.prompt_block(book)).replace("{templates}", motion.STORY_CAPABILITIES)
    system += guidance([SEQUENCE], "规划")
    system += _source_guidance(und)
    kinds = und.get("asset_kinds")
    budget = _idea_budget()
    if book.key == "explainer" and isinstance(kinds, list) and not {"image", "video"}.intersection(kinds):
        system += _illustration_guidance(brief, budget)
    check = isinstance(kinds, list) and "video" not in kinds and not _needs_original(brief)
    target = _action_limit(understanding, brief, budget) if check else None
    if target:
        system += f"\n以生成动作镜头为主。每个方向控制在 {target} 秒以内，动作太多就只跟最值得看的变化。"
    data = chat_json(llm, system, prompt)
    items = [d for d in data.get("directions") or [] if isinstance(d, dict)][:3]
    if check and (items or brief.get("creative_note")):
        from va.agent.finishing import requires_source_audio

        allowed = _visual_sources(brief, budget)
        recording = "audio" in kinds or requires_source_audio(brief)
        feasible = [d for d in items if _can_start(d, allowed, recording, target)]
        preferred = next((d for d in items if d.get("id") == data.get("recommended")), items[0] if items else {})
        items = feasible or [_adapt_direction(preferred, understanding, brief, budget, target)]
    for i, d in enumerate(items, start=1):
        d.setdefault("id", f"d{i}")
    data["directions"] = items
    if data.get("recommended") not in {d["id"] for d in items} and items:
        data["recommended"] = items[0]["id"]
        data["recommend_reason"] = items[0].get("why_this", "")
    data["playbook"] = book.key
    return data


def _illustration_guidance(brief: Brief, budget: AIBudget | None) -> str:
    """Plan a filmable scene before choosing a way of illustrating the explanation."""
    allowed = _visual_sources(brief, budget)
    wishes = " ".join(str(f.value) for k, f in brief.fields.items() if f.locked and k != "avoid")
    if _needs_original(brief) or _GRAPHIC_TREATMENT.search(_requested(wishes)):
        return ""
    source = "获准演绎时可计划用生成视频表现动作，留到分镜后确认费用。" if "ai_video" in allowed else ""
    return (
        "\n用户指定的专业视角、界面教学、原稿和表现形式优先。面向新手或未指定受众时，"
        "把最精彩的篇幅留给用户问的那件事。让不懂术语的人能看出差别，"
        "需要动手就看清操作，需要比较就让条件和结果对得上。复杂表演优先找视频，真实运行需要实录。"
        "看不见的机制可以用示意解释。除非用户要学的正是界面操作，"
        "先在脑中关掉示意屏幕，想象摄影机能拍到怎样的变化，用它构思主场面。"
        "把每个概念依次画成符号、让它们移动和亮起，做成动画也会像课件。"
        f"{source}"
    )


def _text(value) -> str | None:
    if value is None:
        return None
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
