"""Genre playbooks: how strict, how much to enrich, how free to create.

Different films need different rules. An investigative explainer must source
every fact; a travel vlog should never be blocked on evidence; a story or a
fun-fact short can dramatize freely. The Brief's genre picks a playbook, and
the playbook text is injected into the Intent, Directions and Writer prompts.

Pure data, no IO. Edit the table, not the prompts.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Playbook:
    key: str
    label: str
    match: tuple[str, ...]  # substrings of Brief.genre / purpose that select this playbook
    rigor: str              # strict | light | none
    facts: str              # how to treat facts
    enrich: str             # what to actively search for / add when materials are thin
    creative: str           # how free narration, structure and visuals can be
    visuals: str            # preferred ways to fill visual gaps


PLAYBOOKS: tuple[Playbook, ...] = (
    Playbook(
        key="investigative",
        label="调查 / 纪实 / 新闻",
        match=("调查", "纪实", "纪录", "新闻", "揭秘", "事件", "非虚构", "真实故事", "真人真事", "investig", "document"),
        rigor="strict",
        facts="涉及真实人物、公司和事件。旁白里的事实要有出处。用素材中可查到的原句或记录。缺少来源时将待核实内容列入问题，先从旁白删去。不渲染阴谋，不把可能说成已发生。",
        enrich="主动从现有记录核对时间、关键引语、各方回应和后续结果。缺口列为待查，不假装已上网核实。",
        creative="按新闻、观察或人物故事的不同需求选结构。用真事引发思考时，先让观众看到具体选择和代价，让后续证据改变对同一件事的看法。结尾可把判断留给观众，不替当事人编动机。",
        visuals="用户素材、检索的 CC 资料图和新闻截图（带来源角标）、文件特写、引语卡、示意动画或 3D 重建（标注\"示意\"）。不用 AI 生成真实人物。",
    ),
    Playbook(
        key="explainer",
        label="科普 / 知识解说",
        match=("科普", "知识", "解说", "教程", "讲解", "原理", "explain", "science", "tutorial"),
        rigor="strict",
        facts="数字、原理、结论要准确。使用素材中的依据，需另查权威来源的说法列为待核实。允许为了好懂而简化和打比方，但比方不能误导。",
        enrich="主动找出关键数字、直观的类比和常见误解。别用资料画面证明未经核实的结论。",
        creative="先想一个看完就能判断的问题。面向新手，用身边能体会的后果、出乎意料的现象或一次实际操作把人带进去。"
                 "让观众先有机会猜，再看到证据。教人制作时尤其要演出改了哪里、重试后哪里不同。"
                 "把新名词放在观众正需要它的瞬间。照清单念过一遍，观众仍然不会做，就缩小范围。"
                 "保留专业观众要求的深度、完整步骤与明确限定。",
        visuals="拍出造成差异的那一下，优先看得到结果的原片、实物演示、操作过程或连续动画。需要比较数据才上图表。"
                "可检索的 CC 图片和视频、AI 生成画面可作情境示意，标明性质。",
    ),
    Playbook(
        key="story",
        label="故事 / 趣事 / 段子",
        match=("故事", "趣事", "段子", "搞笑", "幽默", "剧情", "短剧", "story", "fun"),
        rigor="light",
        facts="以好看为先。可以加工、演绎、补全细节和对白，不需要逐句找出处。只有当片子明确说\"这是真事\"时，核心事件别和公开事实冲突；涉及真实的人，不要编会伤害对方的事。",
        enrich="主动补充：情节转折、人物动机、细节、笑点、结尾反转；可以检索相关的真实背景让故事更立体。",
        creative="自由发挥：可以重新安排顺序、虚构对白和场景、夸张表现。",
        visuals="用户素材为主；AI 生成画面、插画、动画都可以大胆用来补情节，标注\"AI 生成\"即可。",
    ),
    Playbook(
        key="vlog",
        label="Vlog / 旅行 / 生活记录",
        match=("vlog", "旅行", "旅游", "生活", "日常", "记录", "风光", "游记", "travel", "daily"),
        rigor="none",
        facts="不需要证据。地点、日期这类信息有就用，没有就不写，或者用轻松的方式带过；不用为此卡住，也不用为此提问。",
        enrich="主动补充：氛围、情绪、地点的小知识或传说（可检索）、背景音乐、环境声、转场，让片子有感觉；照片太少时可以找同地点的 CC 空镜补画面。",
        creative="以情绪和节奏为主：配乐卡点、第一人称旁白或纯音乐都行，可以写得感性。",
        visuals="用户素材为主；可以加检索的同地点空镜、动态效果（推拉、视差）、手写字、贴纸；用 AI 补画面时不能让人误以为是用户拍的。",
    ),
    Playbook(
        key="commercial",
        label="宣传 / 带货 / 产品",
        match=("宣传", "带货", "产品", "广告", "推广", "品牌", "promo", "product", "ad"),
        rigor="light",
        facts="产品参数、价格、功效按用户给的资料说，不夸大、不编造功效（这涉及广告法）；用户资料里的禁区必须遵守。场景和情绪可以自由演绎。",
        enrich="主动补充：用户痛点场景、使用画面、卖点的直观演示方式、行动号召。",
        creative="可以演情景剧、用对比、用夸张手法表现卖点。",
        visuals="产品素材为主；没有素材时可用 AI 生成场景画面（要标注，且不能把 AI 画的产品冒充真实产品外观），或文字卡、动效。",
    ),
    Playbook(
        key="opinion",
        label="观点 / 评论 / 情感",
        match=("观点", "评论", "情感", "随笔", "思考", "态度", "opinion", "essay"),
        rigor="light",
        facts="观点可以鲜明。拿来支撑观点的事实和数据要真实，可以检索补充；明显是个人看法的不需要出处。",
        enrich="主动补充：支撑观点的例子、数据、名人名言（要真实）、反方观点。",
        creative="可以有强烈的个人风格和情绪。",
        visuals="用户素材、检索资料图、文字卡、AI 生成的氛围画面（标注）。",
    ),
)

DEFAULT_KEY = "explainer"


KEYS = tuple(b.key for b in PLAYBOOKS)


def by_key(key: str | None) -> Playbook | None:
    return next((b for b in PLAYBOOKS if b.key == (key or "").strip().lower()), None)


def pick(genre: str | None, purpose: str | None = None, key: str | None = None) -> Playbook:
    """Choose a playbook.

    Prefer an explicit key (the model is asked to pick one). Otherwise match the
    *leading* phrase of the genre text, because descriptions often add caveats
    later ("旅行vlog；…不预设纪实方向" must not match 纪实). Purpose is the last resort."""
    explicit = by_key(key)
    if explicit:
        return explicit
    for text in (_lead(genre), _lead(purpose), (genre or "").lower(), (purpose or "").lower()):
        if not text:
            continue
        for book in PLAYBOOKS:
            if any(m.lower() in text for m in book.match):
                return book
    return next(b for b in PLAYBOOKS if b.key == DEFAULT_KEY)


def _lead(text: str | None) -> str:
    import re

    return re.split(r"[；;，,。（(]", (text or "").lower(), maxsplit=1)[0].strip()


def prompt_block(book: Playbook) -> str:
    return (
        f"【这条片子的类型：{book.label}】\n"
        f"- 事实：{book.facts}\n"
        f"- 主动补充：{book.enrich}\n"
        f"- 创作空间：{book.creative}\n"
        f"- 补画面：{book.visuals}"
    )


def overview() -> str:
    """All playbooks in one block, for steps that run before the genre is known."""
    lines = ["不同类型的片子规则不同，先判断类型，再按对应规则处理（括号里是类型代号）："]
    for b in PLAYBOOKS:
        lines.append(f"- {b.label}（{b.key}）：事实要求「{b.rigor}」。{b.facts}")
    lines.append("叙事手法和事实要求分开判断。用故事讲述真实事件仍选纪实，用故事解释原理仍选科普。"
                 "虚构、趣事或剧情才优先选 story。表达方式由具体素材、受众和用户目标决定。")
    return "\n".join(lines)
