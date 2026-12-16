"""Distinguish a Studio draft from material a user imported."""

from pathlib import Path

DRAFT_NAME = "创意需求.md"
_LEGACY_NOTICE = (
    "这是用户提供的创意需求或故事稿，不能作为真实事件的证据。"
    "未核实的细节不能写成已发生的事实。示意和虚构内容须说明性质。"
)


def is_creative(run: Path, path: str | Path | None) -> bool:
    """Compare the saved path only. Do not open files from card metadata."""
    return isinstance(path, (str, Path)) and Path(path) == run / "creative" / DRAFT_NAME


def clean_note(text: str) -> str:
    """Remove exactly one old Studio preamble at the start of a saved draft."""
    if isinstance(text, str):
        for newline in ("\r\n", "\n"):
            prefix = _LEGACY_NOTICE + newline
            if text.startswith(prefix):
                return text[len(prefix):].removeprefix(newline)
    return text
