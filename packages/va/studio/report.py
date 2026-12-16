"""Refresh legacy planning pages at request time only."""
from __future__ import annotations

import base64
import hashlib
import html
import json
import re
from pathlib import Path
from typing import BinaryIO

from va.core.brief import Option, Question
from va.creative import DRAFT_NAME, clean_note, is_creative
from va.studio.library import linked

_SECTION = b"<section id='g1'>"
_RADIO = re.compile(rb"<input type='radio' name='direction' value='([^']+)'( checked)?>")
_END = b"</script></body></html>"
_V2 = b'<meta name="opendeo-report" content="2">'
_V3 = b'<meta name="opendeo-report" content="3">'
# Embedded script and stylesheet digests from earlier v3 writers.
_V3_STYLES = {
    b"3G0Ekb9p6vQzclK71HSjJJCKFfLToL4yO61Gh/dwaxQ=": b"Bkc8x2qliT5LjeuvArkOPnQirlobbZMnvqiNnHdGkps=",
    b"uBD+Zte9rGf9PVpbgruBPsTaaGtg5e+TGhsmzFORpJ8=": b"bdZ96CBApPLrsH9pm0vDg9UhfX525R2XCEf3l5oJ6QY=",
    b"naJWFRqAhhttmgkPoTuZy2o2+PaCXKJ303SC1mP54Ps=": b"VyPEy6fjr5HLCu/ILxOmCZV6OssF+Gk5XBxmNhQar3U=",
}
_LIBRARY = b"<div class='surface library'>"
_NOTE = re.compile(rb"<details id='note'><summary>[^<]*(?:<span[^>]*>[^<]*</span>)?</summary>"
                   rb"<div><textarea id='creative-note' [^>]*>([^<]*)</textarea></div></details>")
_V2_NOTE = ("<details id='note'><summary>创作要求</summary><div>"
            "<textarea id='creative-note' aria-label='创作要求' rows='3' maxlength='24000' "
            "placeholder='想保留哪些细节，或避开哪些画面？'>").encode()
_CREATIVE_TITLE = "<h1 title='选择剪辑方向'>选择剪辑方向</h1>".encode()


def _metadata(path: Path, limit: int):
    if linked(path) or not path.is_file() or path.stat().st_size > limit:
        raise ValueError("Missing or unsafe report metadata")
    return json.loads(path.read_bytes())


def _cards(run: Path) -> tuple[dict[str, str], bool]:
    folder = run / "cards"
    if linked(folder) or not folder.is_dir():
        raise ValueError("Missing or unsafe card directory")
    names = {}
    creative = False
    for path in folder.glob("a*.json"):
        if not re.fullmatch(r"a[0-9]+\.json", path.name):
            continue
        card = _metadata(path, 4 * 1024 * 1024)
        name = card["name"]
        if (card["id"] != path.stem or not isinstance(name, str) or not name
                or len(name) > 255 or any(c in name for c in "/\\\0")):
            raise ValueError("Invalid card name")
        names[path.stem] = name
        # Compare the saved path only. Never open the document or follow its links.
        if name == DRAFT_NAME and run.parent.name == "runs" and run.name.isdecimal():
            creative = is_creative(run, card.get("path", ""))
    if not names:
        raise ValueError("Missing cards")
    return names, len(names) == 1 and creative


def _legacy_choices(questions: list[Question], names: dict[str, str] | None = None, dirs: dict | None = None) -> str:
    """Reproduce the old bytes only to identify untouched forms, including v2 defaults."""
    from va.answers import DIRECTION_DURATION, follow_duration
    from va.understand_report import _asset_text, _e

    if not questions:
        return ""
    names = names or {}
    required, suggested = [], []
    for index, q in enumerate(questions, start=1):
        has_default = q.allow_delegate and any(opt.id == q.default for opt in q.options)
        parts = suggested if has_default else required
        parts.append(
            f"<details class='q' data-id='{_e(q.id)}'><summary>"
            f"<span class='text'>{_asset_text(q.text, names)}</span><span class='value'></span></summary><div class='choices'>"
        )
        if q.why:
            parts.append(f"<p class='mute small'>{_asset_text(q.why, names)}</p>")
        default, options = q.default, q.options
        if dirs and follow_duration(q, dirs):
            default = DIRECTION_DURATION
            options = [Option(id=default, label="按所选方向的时长"), *options]
        for opt in options:
            checked = " checked" if q.allow_delegate and opt.id == default else ""
            label = "<span class='tag'>建议</span>" if checked else ""
            detail = f"<span class='mute small'>{_asset_text(opt.detail, names)}</span>" if opt.detail else ""
            parts.append(
                f"<label class='opt option'><input type='radio' name='{_e(q.id)}' value='{_e(opt.id)}'{checked}>"
                f"<span><span class='label'>{_asset_text(opt.label, names)}</span>{detail}</span>{label}</label>"
            )
        parts.append(
            f"<textarea rows='1' aria-label='问题 {index} 的自定义回答' placeholder='或者写下自己的想法'></textarea>"
            "</div></details>"
        )
    parts = ["<section id='q'>"]
    if required:
        parts.append("<div class='heading'><h2>请你确认</h2></div><div class='surface question-list'>")
        parts.extend(required)
        parts.append("</div>")
    if suggested:
        parts.append("<div class='surface library'><details id='preferences'><summary>剪辑偏好"
                     "<span id='suggestions' class='small mute'></span></summary>")
        parts.extend(suggested)
        parts.append("</details></div>")
    return "".join(parts) + "</section>"


def _preferences(run: Path, page: bytes, offset: int, names: dict, dirs: dict) -> tuple[bytes, int]:
    """Only replace complete forms reproduced from their saved questions."""
    from va.understand_report import _choices

    if page.startswith(b"<section id='q'>", offset):
        try:
            questions = [Question.model_validate(q) for q in _metadata(run / "questions.json", 256 * 1024)]
            for defaults in (None, dirs):
                old = _legacy_choices(questions, names, defaults).encode()
                for candidate in (old, old.replace(b"\n", b"\r\n")):
                    if old and page.startswith(candidate + _LIBRARY, offset):
                        return _choices(questions, names, dirs).encode(), offset + len(candidate)
        except (OSError, TypeError, ValueError):
            pass
    return b"", offset


def _analysis_prefix(run: Path, page: bytes, start: int, names: dict, creative: bool) -> tuple[bytes, int]:
    """Refresh the reading without decoding embedded media or replacing any answers."""
    from va.core.brief import Brief
    from va.understand_report import _analysis, _report_details

    try:
        ref = page.index(b"<details id='references'>", start)
        assets = page.index(b"<details id='assets'>", ref)
        if b"<input" in page[ref:assets] or b"<textarea" in page[ref:assets]:
            return b"", start
        brief = Brief.model_validate(_metadata(run / "brief.json", 512 * 1024))
        lead = page[start:ref]
        facts = b""
        if b"<details id='facts'>" in page[ref:assets]:
            pos = page.index(b"<details id='facts'>", ref)
            facts = page[pos:assets]
        if creative:
            # Only the old, generated text-only report had a document as its sole card.
            resume = page.index(b"<details id='answer-details'>", assets)
            if (b"<input" in page[assets:resume] or b"<textarea" in page[assets:resume]
                    or b"<script" in page[start:resume]):
                return b"", start
            reading = _analysis(brief, {}, {}, creative=True)
            return lead + _report_details(reading, facts.decode()).encode(), resume
        # Keep all existing previews in the streamed part, even for large projects.
        boundary = page.index(b"</summary><div><div class='grid'>", assets) + len(b"</summary>")
        reading = _analysis(brief, {}, names)
        header = ("<details id='references' class='analysis'><summary>查看分析</summary><div>"
                  + reading + facts.decode()
                  + f"<details id='assets'><summary>已导入的素材 <span class='small mute'>{len(names)} 份</span></summary>")
        return lead + header.encode(), boundary
    except (ValueError, OSError, TypeError, KeyError):
        return b"", start


def _digest(data: bytes) -> bytes:
    return base64.b64encode(hashlib.sha256(data.replace(b"\r\n", b"\n")).digest())


def report_parts(run: Path, stream: BinaryIO, size: int) -> tuple[bytes, int, int, bytes]:
    """Serve a prefix, the original file's [start, stop) bytes and a suffix."""
    original = b"", 0, size, b""
    try:
        head = stream.read(1024)
        if _V3 not in head:
            prefix, start = _legacy_prefix(run, stream, size, head)
            return prefix, start, size, b""
        policy = re.search(rb"script-src 'sha256-([^']+)'\">", head)
        if (not policy or policy[1] not in _V3_STYLES or head.count(b"opendeo-report") != 1
                or b'<meta http-equiv="Content-Security-Policy"' not in head or b"<title>openDEO " not in head):
            return original

        # Validate both ends independently without loading embedded previews.
        page = head + stream.read(32 * 1024)
        style = page.index(b"</title><style>") + len(b"</title><style>")
        start = page.index(b"</style></head><body>", style)
        stream.seek(max(0, size - 32 * 1024))
        _, marker, tail = stream.read(32 * 1024).rpartition(b"</footer><script>")
        if (not marker or not tail.endswith(_END) or _digest(tail[:-len(_END)]) != policy[1]
                or _digest(page[style:start]) != _V3_STYLES[policy[1]]):
            return original
        from va.understand_report import CSS, ENHANCE_JS, JS

        script = (JS + ENHANCE_JS).encode()
        header = page[:policy.start(1)] + _digest(script) + page[policy.end(1):style]
        return header + CSS.encode(), start, size - len(tail), script + _END
    except (ValueError, OSError):
        return original


def _legacy_prefix(run: Path, stream: BinaryIO, size: int, head: bytes) -> tuple[bytes, int]:
    try:
        v2 = _V2 in head
        if ((b"opendeo-report" in head and not v2) or not head.startswith(b"<!doctype html><html lang='zh-CN'><head>")
                or b'<meta http-equiv="Content-Security-Policy"' not in head
                or b"script-src 'sha256-" not in head or b"<title>openDEO " not in head):
            return b"", 0
        # The rest can be large: it contains all the inline material previews.
        page = head + stream.read(1024 * 1024 - len(head))
        style = page.index(b"</title><style>") + len(b"</title><style>")
        end_style = page.index(b"</style></head><body>", style)
        start = page.index(_SECTION, end_style)
        end = page.index(b"</section>", start) + len(b"</section>")
        section = page[start:end]
        close = b"</div></div></section>" if v2 else b"</details></div></div></section>"
        if (b"<div class='grid'>" not in section or section.count(b"<section") != 1
                or b"<textarea" in section or b"<script" in section or b"<" in page[style:end_style]
                or not section.endswith(close)
                or not page.startswith((b"<section id='q'>", _LIBRARY), end)):
            return b"", 0
        stream.seek(max(0, size - 8192))
        tail = stream.read(8192).rsplit(b"<script>", 1)
        if len(tail) != 2 or b"va-answers" not in tail[1] or not tail[1].endswith(_END):
            return b"", 0
        script = tail[1][:-len(_END)].replace(b"\r\n", b"\n")
        digest = _digest(script)
        policy = b"script-src 'sha256-" + digest + b"'"
        if policy not in head:
            return b"", 0

        from va.understand_report import CSS, ENHANCE_JS, JS, _directions, _note

        header = page[:style]
        intro = page[end_style:start]
        standard = (script == JS.encode() and header.count(policy + b'">') == 1
                    and b"<script" not in header and b"<script" not in intro)
        if v2 and (not standard or head.count(b"opendeo-report") != 1):
            return b"", 0

        dirs = _metadata(run / "directions.json", 256 * 1024)
        ids = [item["id"] for item in dirs["directions"]]
        recommended = dirs.get("recommended")
        if (not ids or len(set(ids)) != len(ids) or recommended not in ids
                or section.count(b"<div class='idea'>") != len(ids) or section.count(b"<input") != len(ids)):
            return b"", 0
        expected = [(html.escape(key).encode(), b" checked" if key == recommended else b"") for key in ids]
        if _RADIO.findall(section) != expected:
            return b"", 0

        if (v2 and _CREATIVE_TITLE in intro and b"href='#assets'" not in intro
                and b"<details id='assets' class='analysis'>" in page):
            # A text-only v2 project has no material cards or media to load.
            names, creative = {}, True
        else:
            names, creative = _cards(run)
        if standard and page.startswith(_LIBRARY, end) and (run / "questions.json").exists():
            if _metadata(run / "questions.json", 256 * 1024) != []:
                return b"", 0  # The question section has been removed.
        preferences, end = _preferences(run, page, end, names, dirs)
        note = _NOTE.search(page, end)
        if standard and (not note or page[end:note.start()] != _LIBRARY
                         or v2 and not note[0].startswith(_V2_NOTE)):
            # Unmatched questions or a custom note: preserve the user's entire form.
            return b"", 0
        directions = _directions(dirs, {key: "你的想法" for key in names} if creative else names).encode()
        lead = b""
        if note:
            value = html.unescape(note[1].decode())
            if creative and not v2:
                value = clean_note(value)
            lead = page[end:note.start()] + _note(value).encode()
            end = note.end()
        analysis = b""
        if not v2:
            analysis, end = _analysis_prefix(run, page, end, names, creative)
        if creative and not v2:
            intro = intro.replace("<a href='#assets'>1 份素材</a>".encode(), b"")
            intro = re.sub(rb"<h1 title='[^']*'>[^<]*</h1>", b"", intro)
        if standard and ENHANCE_JS:
            # The original footer script and its CSP entry remain byte-for-byte intact.
            extra = ENHANCE_JS.encode()
            extra_digest = _digest(extra)
            header = header.replace(policy, policy + b" 'sha256-" + extra_digest + b"'", 1)
            intro = intro.replace(b"</head>", b"<script>" + extra + b"</script></head>", 1)
        return b"".join((header, CSS.encode(), intro, directions, preferences, lead, analysis)), end
    except Exception:  # The optional restyle must never make an existing report unreadable.
        return b"", 0
