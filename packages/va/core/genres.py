"""Genre playbooks: how strict, how much to enrich, how free to create.

Different films need different rules. An investigative explainer must source
every fact; a travel vlog should never be blocked on evidence; a story or a
fun-fact short can dramatize freely. The Brief's genre picks a playbook, and
the playbook text is injected into the Intent, Directions and Writer prompts.

Pure data, no IO. Edit the table, not the prompts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from va.core.brief import Brief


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
        facts="旁白里的事实要有出处。区分亲历、转述、公开记录与作者推断。同一消息多次转载只算一个来源。保留重要分歧，缺口列为待查，不编动机。",
        enrich="主动核对时间、地点、对象、原话上下文与后续进展。区分记录时间与发布时间、引用与原始材料。未检索就不声称已查。",
        creative="观察纪实尊重现场节奏。挑一句人物原话时留住能改变其含义的追问和后半句。调查片若承诺回答问题，写出什么材料使原先的解释需要调整，哪条记录能区分不同解释。结论与仍未知的细节分别说清。",
        visuals="保留原件的出处和语境。演示、重建和拟音须与现场记录区分，不暗示未经核实的原因或身份。不用 AI 生成真实人物。",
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
        facts="按约定的虚构范围加工情节、细节和对白。涉及真人真事时保留事实边界，不把编出的对白当作原话。",
        enrich="主动找出人物想要什么、谁还不知道哪件事、什么细节会在后面起作用。按喜剧、悬念或日常戏的需要选择铺垫。",
        creative="试着从角色当下想要什么来写一句话或一个行动。遮住人名，能凭选择和说话方式分辨他们吗？误会可以让观众先知道一点，也能让观众最后才明白。给包袱留反应，感情戏可以让沉默传意。尊重指定结局，不强加反转。",
        visuals="选观众此刻该跟随的视角。角色和空间要接得上。可按授权用表演、插画或标明性质的生成画面补情节。",
    ),
    Playbook(
        key="vlog",
        label="Vlog / 旅行 / 生活记录",
        match=("vlog", "旅行", "旅游", "生活", "日常", "记录", "风光", "游记", "travel", "daily"),
        rigor="none",
        facts="保留真实记录的时间、地点和人物关系。缺少日期或地点可以省略。不要虚构作者经历和感受。",
        enrich="主动找出素材中特别的表情、声响、光线或日常小事。保留让人认得出拍摄者的个人视角。",
        creative="按体验组织段落。可以顺着一段环境声慢慢看，也可以按音乐乐句跳剪。第一人称旁白只写有依据的经历。原声或相册能传达感受时允许全程无解说。",
        visuals="以用户素材为主，保留珍贵瞬间与有意的定格。补入其他来源时交代性质，避免把别处的画面剪成亲历。",
    ),
    Playbook(
        key="commercial",
        label="宣传 / 带货 / 产品",
        match=("宣传", "带货", "产品", "广告", "推广", "品牌", "promo", "product", "ad"),
        rigor="light",
        facts="产品参数、价格、功效按用户给的资料说，不夸大、不编造功效（这涉及广告法）；用户资料里的禁区必须遵守。场景和情绪可以自由演绎。",
        enrich="主动找出目标受众在乎的体验与能展示它的场景。核对品牌规范、上屏文字和需要观众采取的行动。",
        creative="品牌片可以靠声音与造型建立辨识度。功能演示从受众实际使用时在意的细节出发，让人看到可验证的差别，保留使用条件。避免用一串好评形容词替观众做判断。按投放目标决定是否需要行动号召。",
        visuals="产品素材为主；没有素材时可用 AI 生成场景画面（要标注，且不能把 AI 画的产品冒充真实产品外观），或文字卡、动效。",
    ),
    Playbook(
        key="opinion",
        label="观点 / 评论 / 情感",
        match=("观点", "评论", "情感", "随笔", "思考", "态度", "opinion", "essay"),
        rigor="light",
        facts="观点可以鲜明。拿来支撑观点的事实和数据要真实，可以检索补充；明显是个人看法的不需要出处。",
        enrich="主动寻找能把想法说具体的细节。讨论争议时准确呈现对方主张，私人感受不必凑正反两面。",
        creative="保留作者的语气和立场。说理时找出从事实走到判断所依赖的那一步，回应真正有分量的质疑。抒情时可以让一个意象反复出现，让语意随上下文改变。按原作决定需要明确落点还是留白。",
        visuals="用户素材、检索资料图、文字卡、AI 生成的氛围画面（标注）。",
    ),
    Playbook(
        key="general",
        label="其他 / 混合形式",
        match=(),
        rigor="light",
        facts="按内容区分真实记录、创作表达和个人感受。真实陈述须有依据。尊重原作、素材授权和已确认的限制。",
        enrich="主动识别这条片子最重要的观看或聆听体验。从现有素材里找能实现它的部分，缺少必要内容才提出补充。",
        creative="保留用户给出的形式。音乐、表演、画面、原声或文字都可以主导剪辑。按作品决定是否需要情节、解说、论证或结论，允许重复、静止、跳切和开放收尾。",
        visuals="依照主体、节奏和画幅选择合适的素材与剪点。混合形式可分段采用不同拍法，保留有意的风格变化。",
    ),
)

DEFAULT_KEY = "general"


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
            if any(_matches(text, m.lower()) for m in book.match):
                return book
    return next(b for b in PLAYBOOKS if b.key == DEFAULT_KEY)


def _matches(text: str, term: str) -> bool:
    # Short English labels such as "ad" should not match inside other words.
    if term.isascii() and len(term) <= 3:
        return bool(re.search(r"(?<![a-z])" + re.escape(term) + r"(?![a-z])", text))
    return term in text


def for_brief(brief: Brief, understanding: dict | None = None) -> Playbook:
    """Use the same genre precedence for research, direction and the actual cut."""
    hints = understanding or {}
    genre, code = brief.fields.get("genre"), brief.fields.get("genre_key")
    key = brief.get("genre_key") or hints.get("genre_key")
    if genre and genre.locked and not (code and code.locked):
        key = None
    return pick(str(brief.get("genre") or hints.get("likely_genre") or ""),
                str(brief.get("purpose") or ""), key=key if isinstance(key, str) else None)


def _lead(text: str | None) -> str:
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
                 "虚构、趣事或剧情才优先选 story。其他形式、混合创作或类型不明确时选 general，保留用户自己的片型描述。")
    return "\n".join(lines)
