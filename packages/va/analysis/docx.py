"""Read Word body paragraphs and tables in document order without opening external links."""

from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile


def _name(node: ET.Element) -> str:
    return node.tag.rsplit("}", 1)[-1]


def _value(node: ET.Element | None, key: str = "val") -> str:
    if node is None:
        return ""
    return next((v for k, v in node.attrib.items() if k.rsplit("}", 1)[-1] == key), "")


def _text(p: ET.Element) -> str:
    """Join formatted runs, including hyperlink labels, without inventing spaces."""
    def visible(node):
        tag = _name(node)
        if tag == "t":
            yield node.text or ""
        elif tag in ("br", "cr", "tab"):
            yield "\t" if tag == "tab" else "\n"
        elif tag not in ("del", "moveFrom", "drawing", "pict", "pPr", "rPr"):
            for child in node:
                yield from visible(child)

    return "".join(visible(p)).strip()


def read_docx(path: Path) -> tuple[dict, list[tuple[str, str]]]:
    """Return document metadata and (location, original text) pairs. Word pages can reflow."""
    try:
        with ZipFile(path) as doc:
            body = ET.fromstring(doc.read("word/document.xml")).find("{*}body")
            styles = {}
            if "word/styles.xml" in doc.namelist():
                root = ET.fromstring(doc.read("word/styles.xml"))
                styles = {_value(s, "styleId"): _value(s.find("{*}name")) for s in root.findall("{*}style")}
            title = ""
            if "docProps/core.xml" in doc.namelist():
                title = ET.fromstring(doc.read("docProps/core.xml")).findtext("{*}title", "").strip()
    except (BadZipFile, KeyError, ET.ParseError, RuntimeError, OSError) as exc:
        raise ValueError("无法读取 DOCX。请在 Word 中确认文档可打开，并另存为未加密的 .docx。") from exc
    if body is None:
        raise ValueError("DOCX 缺少正文，请在 Word 中重新另存为 .docx。")

    parts, headings = [], []
    paragraphs = tables = 0

    def blocks(parent, cell=""):
        nonlocal paragraphs, tables
        for node in parent:
            kind = _name(node)
            if kind == "p":
                text = _text(node)
                if not text:
                    continue
                paragraphs += 1
                loc = f"{cell}§{paragraphs}"
                parts.append((loc, text))
                style = _value(node.find("{*}pPr/{*}pStyle"))
                name = styles.get(style) or style
                level = _value(node.find("{*}pPr/{*}outlineLvl"))
                if name.lower().startswith(("heading", "title", "标题")) or (len(level) == 1 and level in "012345678"):
                    headings.append({"loc": loc, "text": text[:200]})
            elif kind == "tbl":
                tables += 1
                table = tables
                for i, row in enumerate(node.findall("{*}tr"), 1):
                    col = 1
                    for tc in row.findall("{*}tc"):
                        blocks(tc, f"表{table}行{i}列{col}")
                        span = _value(tc.find("{*}tcPr/{*}gridSpan"))
                        col += max(1, int(span)) if span.isdecimal() else 1
            elif kind in ("sdt", "sdtContent", "customXml", "ins", "moveTo"):
                blocks(node, cell)

    blocks(body)
    return {"title": title[:200] or (headings[0]["text"] if headings else ""),
            "headings": headings[:40], "paragraphs": paragraphs, "tables": tables}, parts
