"""Shape the writing pass around the medium, then check the audible edit."""

from __future__ import annotations

import json
import re


WRITING = """
原创解说先写 spoken.script。按受众和所问的问题选解释路径。讲现象时把观察与推断连起来，讲原理时写清起作用的条件，讲做法时让人知道改哪一步、为什么、怎么验证。已有专业背景时可直接讲关键差异、边界或推导。
把解说连读一次。指代、数字的对象和比较口径听得明白吗？依赖画面才能知道的动作写在对应段落，别把示意当实测。指定原稿照原稿读，省略 spoken。只用原声或无旁白时省略 spoken，各段 narration 留空。
"""


def writing_notes(mode: str, seconds: float) -> str:
    """Apply the same narration decision before scripting as before speech synthesis."""
    if mode == "off":
        return ("\n本片无旁白。每段 narration 留空，省略 spoken。先排真正能听见或看见的内容。"
                "检查没有解说时，观众凭什么注意到下一个细节。用原声就按时间码写进 material。"
                "纯视觉作品把构图、运动、静止和节奏写进段落，别用满屏字幕替代解说。\n")
    lead = ("用户已明确要旁白，请交付可以直接录制的完整台词。"
            if mode == "on" else "依据用户和所选方向决定是否需要旁白。留给原声、音乐或静默的段落不写口播。")
    return (f"\n{lead}若写中文口播，按片长粗估最多约 {max(1, int(seconds * 3.2))} 字，"
            "数字按念法估时，其他语言按实际语速。留白与同期声要另留时间，不用写满。"
            "先把所有要念的话当作一篇连续稿来写，再按自然停连分到各段 narration。"
            "连起来应当就是原稿，别把同一句在段首和段尾各说一遍。"
            "有意的反复、歌词、原文、韵律与指定句式按要求保留。\n")


def prepare_story(story: dict, mode: str) -> str:
    """Clear unwanted voice copy in place and prepare the director's handoff."""
    if mode == "off":
        story.pop("spoken", None)
        for beat in story["beats"]:
            if isinstance(beat, dict) and "narration" in beat:
                beat["narration"] = ""
        return "\n不写旁白。按原声、音乐、动作或画面已有的节奏落剪点，保留指定字幕。\n"
    if mode != "on" and not spoken_script(story):
        return ""
    return ("\n先把各段 narration 当作一份连续台词。保留原稿里能听出作者个性的字眼、"
            "话头、必要限定和情绪转折。每剪一镜不必重新开口。把配音分到各镜后再连读一遍，"
            "检查人称是否变了，铺垫和回应能否接上，最重要的一句是否还听得到。"
            "不要把原话藏在画面说明或改写成标题。若指定照读，逐字保留，按原稿重新分配时间。\n")


def writer_format(base: str) -> str:
    """Keep the shared story schema, but have the model write the read first."""
    intro, _, schema = base.rpartition("\n{")
    shape = json.loads("{" + schema)
    spoken = {"script": "从头讲到尾的口语稿，按理解难度自然分句",
              "topic": "这段话里实际讲到的选题名称",
              "change": "从稿中连续摘出最能解释关键联系的短句，可跨句，不要为了摘录把整段推理塞进一句"}
    shape["beats"][0]["narration"] = "依次截取 script 或指定原稿中本段的原话，连起来还原全文。没有旁白就留空"
    return intro + "\n" + json.dumps({"spoken": spoken, **shape}, ensure_ascii=False, indent=2)


def named_subject(note) -> str:
    """Only extract an explicit short subject, never keywords from a long brief."""
    if not isinstance(note, str):
        return ""
    match = re.fullmatch(
        r"(?:请|帮我|想)?(?:做|剪|拍|讲)?(?:一条|一个|一支)?(?:关于)?"
        r"([a-zA-Z0-9+#.\u4e00-\u9fff ]{2,20}?)(?:的)?(?:科普|教程|入门|原理讲解|知识解说)(?:短片|视频)?[。！!]?",
        note.strip(),
    )
    if not match:
        return ""
    subject = match[1].strip()
    if (_PRESERVE.search(subject) or re.search(
            r"不|别|禁止|只用|逐字|严格|纯|少用|字幕|配音|封面|讲解|风格|视频|原稿|要求|竖屏|横屏"
            r"|怎么|如何|为什么|^(?:给|让|为|用|从|请|帮)|[0-9]秒", subject)):
        return ""
    return subject


def _draft(story: dict) -> str:
    marked = story.get("spoken")
    script = marked.get("script") if isinstance(marked, dict) else None
    return script.strip() if isinstance(script, str) else ""


def spoken_script(story: dict) -> str:
    """Use the continuous draft when present. Older stories have only beat copy."""
    return _draft(story) or "".join(b["narration"] for b in story.get("beats") or []
                                    if isinstance(b, dict) and isinstance(b.get("narration"), str)).strip()


def edit_guidance(story: dict, subject: str = "") -> str:
    """The director already receives the complete story. Rejoin only older drafts."""
    script = spoken_script(story)
    if not script:
        return ""
    read = "spoken.script" if _draft(story) else json.dumps(script, ensure_ascii=False)
    topic = f"「{subject}」" if subject else "选题"
    return (f"\n先连读解说稿 {read}。核对听众能否把{topic}和本片实际讲到的现象、做法或结论联系起来。"
            "保留解释成立的条件，指定的专业深度、原稿、原声和无旁白要求优先。\n")


def _words(value: str) -> str:
    return re.sub(r"[^\w%]", "", value.casefold())


def lost_explanation(story: dict, lines: list[dict], subject: str = "") -> list[dict]:
    """Compare what the writer marked as essential with the *audible* edit.

    Only suggest a revision. The director may still rephrase a sentence or
    split it across several takes. Titles and shot descriptions do not count.
    """
    marked = story.get("spoken")
    if not lines or (not isinstance(marked, dict) and not subject):
        return []
    marked = marked if isinstance(marked, dict) else {}
    text = _words("".join(row.get("narration") or "" for row in lines))
    original = _words(spoken_script(story))
    if not text or not original:
        return []
    topic = marked.get("topic")
    change = marked.get("change")
    missing = []
    # A model may identify a supporting example as the topic. Compare the
    # opening name in a short explicit request independently, allowing for
    # punctuation, mixed scripts, and a verb moving before the subject.
    name = re.match(r"[a-zA-Z][a-zA-Z0-9]+|[\u4e00-\u9fff]{2,}", subject)
    if name and not _mentions_name(_words(name[0]), text):
        missing.append("没有把例子和用户选题「" + subject + "」联系起来")
    elif name and _only_in_summary(lines, _words(name[0])):
        missing.append("到片尾的提纲才提及「" + subject + "」。在例子发生变化时讲清做了哪一步，"
                       "以同一件事的结果收尾。确实需要最后揭晓时保留悬念")
    # A writer's label can summarize the whole explanation. Only words
    # actually spoken in the draft can go missing in the edit.
    elif (isinstance(topic, str) and 2 <= len(key := _words(topic)) <= 24
          and key in original and key not in text):
        missing.append("没有说出主题「" + topic.strip()[:32] + "」")
    if isinstance(change, str) and 7 <= len(key := _words(change)) <= 48 and key in original:
        # Retain paraphrases with some of the original vocabulary. Only
        # flag a wholesale disappearance, not a slightly shorter take.
        pairs = {key[i:i + 2] for i in range(len(key) - 1)}
        if sum(pair in text for pair in pairs) < len(pairs) * .28:
            missing.append("剪掉了编剧说明关键联系的原话「" + change.strip()[:64] + "」")
    if not missing:
        return []
    return [{"line": None, "code": "LOST_EXPLANATION",
             "detail": "单听成片旁白，" + "，".join(missing) + "。请在具体例子里讲清这层联系，"
                       "可改写或调整镜长。不要加片名、字幕或另列一页概念来补。"}]


def _mentions_name(name: str, text: str) -> bool:
    if name.isascii():
        return name in text
    return any(name[i:i + 2] in text for i in range(len(name) - 1))


def _only_in_summary(lines: list[dict], name: str) -> bool:
    """A late reveal is fine. Watch for a disconnected lecture after the story ended."""
    start = len(lines)
    overview = False
    for row in reversed(lines):
        visual = row.get("visual") or {}
        if visual.get("type") == "animation" and visual.get("template") == "flow":
            overview = True
        elif visual.get("type") != "text_card":
            break
        start -= 1
    if not overview or start < 3:
        return False
    before = _words("".join(row.get("narration") or "" for row in lines[:start]))
    return len(before) >= 30 and not _mentions_name(name, before)


_PRESERVE = re.compile(
    r"清单|检查表|核对表|排行榜|盘点|口诀|歌词|诗歌|诗词|朗诵|引语集|引文集|原话|原文朗读|"
    r"(?:照|按|保留|沿用)(?:我的|给定的|提供的)?(?:原稿|原句|原文)|照稿|逐字稿|原文照读|"
    r"逐(?:字|条|项|句)(?:读|念|播|朗读|列出|列举|罗列|报出|介绍|讲解|保留|过一遍)|"
    r"(?:提纲|列表|条目|枚举)(?:式|体|形式)|章节标题|checklist|listicle|lyrics?|verbatim", re.I)
_QUOTED = re.compile(r'[“”「」『』"]|(?:原话|原文|原句|写道|说过|引用)[：:]')
_HEADING = re.compile(
    r"(?:第[一二三四五六七八九十\d]+(?:步|点|条|项|部分|章|节|[、，,:：])|"
    r"[一二三四五六七八九十\d]+(?:是|、|\.(?!\d))|首先是|其次是|最后是)"
    r"[：:，,、]?[^，、,；;：:。！？?!]{1,7}。?")
_SCENE = re.compile(
    r"[?？!！]|例如|比如|假设|想象|这(?:时|次|回|一刻|时候)|刚才|刚刚|现在|原来|没想到|"
    r"却|反而|于是|因此|因为|所以|只好|才发现|终于|直到|变成|变得|只剩|仍然|已经|了(?:[，,。]|$)")
_INTRO = re.compile(r"包括|分为|分别是|包含|有以下|主要有|依次是|最后|(?<!\d)[：:]")


def _items(text: str) -> int:
    """Count short parallel labels. Ordinary commas alone are weak evidence."""
    text = re.sub(r"[a-zA-Z]+", "A", text)
    text = re.sub(r"\s+", "", text)
    if _HEADING.fullmatch(text):
        return 1
    if not re.search(r"[一-鿿]", text):
        return 0
    body = re.split(r"(?<!\d)[:：]", text.rstrip("。"), maxsplit=1)[-1]
    if re.search(r"[。！？!?]", body) or ("、" not in body and not _INTRO.search(text)):
        return 0
    items = re.split(r"[，、,；;]", body)
    if "、" in body:
        items[-1:] = re.split(r"(?:以及|和|与)", items[-1], maxsplit=1)
    if len(items) < 3 or not 1 <= len(items[0]) <= 10 or any(not 1 <= len(s) <= 7 for s in items[1:]):
        return 0
    return len(items)


def narrative_advice(lines: list[dict], intent: str) -> list[dict]:
    """Flag at most one passage for a director rewrite. Never rewrite the copy here."""
    if _PRESERVE.search(intent):
        return []
    hits: list[tuple[int, int]] = []
    scene = None
    anchors = []
    for i, line in enumerate(lines):
        visual = line.get("visual") or {}
        text = (line.get("narration") or "").strip()
        if (not text or line.get("shot_role") == "quote" or visual.get("type") == "quote_card"
                or _QUOTED.search(text) or (line.get("sound") or {}).get("ambience") == "source"):
            hits.clear()
            scene, anchors = None, []
            continue
        # A return to the situation, a consequence or a real explanation
        # separates two useful inventories. Short links need not separate them.
        if _SCENE.search(text):
            hits.clear()
            scene = i
            anchors = re.findall(r"(?=([一-鿿]{2}|[A-Za-z0-9]{3}))", text)
            continue
        count = _items(text)
        if not count:
            # Even a short phrase can pick the example back up. Err on the
            # side of keeping it when a name or detail is repeated.
            if len(text) > 14 or any(word in text for word in anchors):
                hits.clear()
            continue
        # Count only nearby hits. One overview or two short triples on
        # their own aren't enough to justify another director pass.
        if hits and i - hits[-1][0] > 3:
            hits.clear()
        hits = [(j, n) for j, n in hits if i - j <= 5]
        hits.append((i, count))
        lists = [n for _, n in hits if n >= 3]
        headings = len(hits) - len(lists)
        if not (headings >= 3 or (len(lists) >= 2 and sum(lists) >= 7)):
            continue
        start = hits[0][0]
        # Parallel verbs over a continuous demonstration often describe
        # exactly what is happening. Avoid critiquing that edit by syntax.
        if all((row.get("visual") or {}).get("type") in ("user", "ai_video", "retrieve_video")
               for row in lines[start:i + 1]):
            continue
        reason = "旁白连续报出小标题。" if headings >= 3 else "旁白接连念了几组短词，听完很难记住它们的关系。"
        bridge = "从片中选一个具体动作。"
        if scene is not None and start - scene <= 5:
            bridge = f"接回 {lines[scene]['id']} 提到的情境或问题。"
        return [{"from": lines[start]["id"], "line": line["id"], "code": "NARRATION_LIST",
                 "detail": reason + bridge + "保留必要的总览和限定，跟着同一个对象，"
                           "用口语说清它遇到了什么、改了哪一步、结果有何不同。"
                           "没有依据的结果留作未决，别把整份提纲搬到字幕里。"}]
    return []
