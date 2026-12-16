"""Draft the spoken explanation before splitting it into scenes."""

from __future__ import annotations

import json
import re


WRITING = """
原创解说先写 spoken.script。想象给一个看不到屏幕的人发一条语音，他只听得到这段话。
面向新手，从他熟悉的一件小事讲起。等他好奇“怎么会这样”，就在这里点出选题，用日常的话把原因讲透。
教人制作时，要说清动手的人具体做了什么、为什么有效，再拿同一件事试一遍。只讲成品会做什么，听众仍然不知道怎么做出来，就要重写。让听众知道这回究竟有何不同，保留真实的不确定性。
连读一遍。哪里还会追问“谁做的”“这个数指什么”“后来呢”，就把那句讲明白。顺着这段话的转折分配画面。
按指定受众说话，面向专业同行时保留术语、深度和条件。指定原稿照原稿读，省略 spoken。只用原声或无旁白时省略 spoken，各段 narration 留空。
"""


def writer_format(base: str) -> str:
    """Keep the shared story schema, but have the model write the read first."""
    intro, _, schema = base.rpartition("\n{")
    shape = json.loads("{" + schema)
    spoken = {"script": "从头讲到尾的一段口语，能单独听懂",
              "topic": "这段话里实际讲到的选题名称",
              "change": "从原话中摘出听众能听懂变化原因和结果的一句"}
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
    return (f"\n先连读解说稿 {read}。按说话的停顿选剪点，超时先减支线，保留整句和必要限定。"
            f"把{topic}讲在事情起变化的那一刻。画面跟着动作走，示意只演出看不见的那一步。"
            "最后单听各镜的 narration，能听出来谁想做什么、原因在哪、这件事后来怎么样了吗？"
            "漏掉的意思补回口语里。指定的专业深度、原稿、原声和无旁白要求优先。\n")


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
            missing.append("剪掉了编剧写清原因的一句「" + change.strip()[:64] + "」")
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
