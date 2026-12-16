"""M1 pipeline: material folder -> G0 understanding + questions -> G1 directions.

    va understand <素材目录> -o out/<name>

Writes ingest_issues.json, understanding.json, brief.json, questions.json,
directions.json, cards/*.json and report.html. Per-asset analysis is cached by sha256, so a
re-run only pays for changed files and the cross-asset steps.
"""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path
from tempfile import mkdtemp

from va import activity
from va.agent.intent import directions, infer_brief, infer_brief_by_disagreement, understand
from va.agent.llm import LLM
from va.analysis.assets import (CONVERT_EXT, AssetCard, analyze, kind_of, prepare_image,
                                refresh_video_preview, sha256, verify_quotes)
from va.answers import legacy_draft
from va.core.brief import Brief, QuestionBook
from va.creative import DRAFT_NAME, clean_note, is_creative
from va.understand_report import write_report


def _files(folder: Path, out: Path | None = None):
    files = []
    for root, dirs, names in folder.walk():
        dirs[:] = [d for d in dirs if not d.startswith(".") and root / d != out
                   and not (root == out and d in ("cards", "work", "m3"))]
        for name in names:
            if name.startswith((".", "~$")) or (root == out and name == "report.html"):
                continue
            if (root / name).is_file():
                files.append(root / name)
    return sorted(files)


def collect(folder: Path) -> list[Path]:
    return [p for p in _files(folder) if kind_of(p)]


def creative_document(folder: Path, out: Path) -> Path | None:
    """Only Studio's own single draft is a request. Uploaded documents are assets."""
    path = folder / DRAFT_NAME
    if is_creative(out, path) and not path.is_symlink() and _files(folder, out) == [path]:
        return path
    return None


def _draft_notes(original: str, notes: str) -> str:
    """Merge complete blocks only. An instruction can reverse an earlier one."""
    source, extra = (text.replace("\r\n", "\n").strip() for text in (original, notes))
    if not source:
        return notes
    if not extra or f"\n{extra}\n" in f"\n{source}\n":
        return original
    if f"\n{source}\n" in f"\n{extra}\n":
        return notes
    return original.rstrip("\r\n") + "\n" + notes


def _cached_card(cache: Path, path: Path, work: Path) -> AssetCard | None:
    if not cache.is_file():
        return None
    try:
        card = AssetCard.from_dict(json.loads(cache.read_text(encoding="utf-8")))
        if (card.error or card.id != cache.stem or card.name != path.name
                or Path(card.source_path or card.path) != path or card.sha256 != sha256(path)):
            return None
        if card.kind == "image" and (card.source_path or path.suffix.lower() in CONVERT_EXT):
            # A cleaned work directory should cost a local decode, not another model call.
            if not Path(card.path).is_file() or Path(card.path).parent != work or not card.source_path:
                image, card.meta = prepare_image(path, work)
                card.path = card.preview = str(image)
                card.source_path = str(path)
        if card.kind == "video":
            try:
                refresh_video_preview(card, work)
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                # A failed local upgrade must not silently trigger another paid analysis.
                card.meta["visual_summary_note"] = "多帧预览未能更新，请人工核对原片动作。"
                if card.preview and not Path(card.preview).is_file():
                    card.preview = None
        if card.preview and not Path(card.preview).is_file():
            return None
        if card.kind == "doc":
            verify_quotes(card.summary, card.chunks)
        return card
    except (OSError, ValueError, TypeError, KeyError):
        return None


def run(folder: Path, out: Path, llm: LLM, fast_llm: LLM | None = None, asr=None,
        log=print, skip_directions: bool = False, single_sample: bool = False,
        intent_llm: LLM | None = None, notes: str = "") -> dict:
    folder, out = folder.resolve(), out.resolve()
    if not folder.is_dir():
        raise SystemExit(f"素材目录不存在或不可读：{folder}")
    card_dir = out / "cards"
    card_dir.mkdir(parents=True, exist_ok=True)
    work = out / "work"
    timings: dict[str, float] = {}

    draft = creative_document(folder, out)
    # Detect an old input before retiring its card. New writing may itself
    # quote the old notice and must reach the model unchanged.
    original = draft.read_text(encoding="utf-8") if draft else ""
    legacy = (draft is not None and clean_note(original) != original
              and legacy_draft(out, archived_sha256=sha256(draft)) is not None)
    files, skipped, issues = [], [], []
    for path in ([] if draft else _files(folder, out)):
        if kind_of(path):
            files.append(path)
            continue
        name = str(path.relative_to(folder))
        why = "旧版 Word 文档请另存为 .docx。" if path.suffix.lower() == ".doc" else "暂不支持此文件格式。"
        issues.append({"file": name, "error": why})
        log(f"  跳过 {name}：{why}")
        skipped.append(AssetCard(id=f"skip{len(skipped) + 1}", path=str(path), name=name,
                                 kind="unsupported", sha256="", error=why))

    # CLI planning enumerates cards/a*.json. Keep removed or replaced cards out of that glob.
    archive = None

    def retire(path: Path) -> None:
        nonlocal archive
        if archive is None:
            archive = Path(mkdtemp(prefix="previous-", dir=card_dir))
        path.replace(archive / path.name)

    expected = {f"a{i}.json" for i in range(1, len(files) + 1)}
    for old in card_dir.glob("a*.json"):
        if old.is_file() and old.name not in expected:
            retire(old)
    if not files and not draft:
        _dump(out / "ingest_issues.json", issues)
        raise SystemExit(f"目录中没有可用素材：{folder}。请查看 {out / 'ingest_issues.json'}")
    t = time.time()
    cards: list[AssetCard] = []
    completed = 0
    if files:
        log(f"[1/4] 单素材分析：{len(files)} 个文件")
        activity.step("materials", total=len(files))
    for index, path in enumerate(files, start=1):
        asset_id = f"a{index}"
        cache = card_dir / f"{asset_id}.json"
        cached = _cached_card(cache, path, work / asset_id)
        if cached:
            card = cached
        else:
            if cache.is_file():
                retire(cache)
            card = analyze(path, asset_id, work / asset_id, fast_llm or llm, asr=asr)
        _dump(cache, card.to_dict())
        cards.append(card)
        if card.error:
            issues.append({"file": str(path.relative_to(folder)), "asset": asset_id, "error": card.error})
            status = f"失败：{card.error}"
        else:
            completed += 1
            activity.step("materials", done=completed, total=len(files))
            status = "(缓存)" if cached else card.summary.get("one_line", "")
        log(f"  {asset_id} {path.name}  {status[:80]}")
    _dump(out / "ingest_issues.json", issues)
    if files and not completed:
        raise SystemExit(f"所有素材分析失败。请查看 {out / 'ingest_issues.json'}")
    timings["analyze_s"] = round(time.time() - t, 1)

    t = time.time()
    prior_path = out / "brief.locked.json"
    prior = Brief.model_validate_json(prior_path.read_text(encoding="utf-8")) if prior_path.exists() else Brief()
    notes = notes.strip() or prior.get("creative_note") or ""
    if draft:
        if legacy:
            original = clean_note(original)
            # A previous pass may already have removed the system line from
            # locked notes while retaining an identical line quoted by the user.
            saved = notes.replace("\r\n", "\n")
            if saved != original.strip() and not saved.startswith(original.strip() + "\n"):
                notes = clean_note(notes)
        notes = _draft_notes(original, notes)
        if not notes.strip():
            raise SystemExit("请先写下你想制作的内容。")
    if notes:
        from va.core.brief import BriefField

        prior.fields["creative_note"] = BriefField(value=notes, source="user", locked=True, confidence=1)
        _dump(prior_path, prior.model_dump())
    log("[1/3] 理解创作要求" if draft else "[2/4] 跨素材理解")
    activity.step("story")
    und = understand(llm, cards, notes=notes) if notes else understand(llm, cards)
    timings["understand_s"] = round(time.time() - t, 1)
    _dump(out / "understanding.json", und)

    log("[2/3] 整理创作要求和问题" if draft else "[3/4] 推断 Brief、起草问题")
    t = time.time()
    book = QuestionBook()
    from va.core.brief import Decision

    for d in json.loads((out / "decisions.json").read_text(encoding="utf-8")) if (out / "decisions.json").exists() else []:
        if d.get("question"):
            book.decisions.append(Decision(subject=d["subject"], value=d["value"], origin=f"question:{d['question']}",
                                           decided_by=d.get("decided_by", "user")))
    if single_sample:
        brief = infer_brief(llm, und, book, prior=prior)
    else:
        brief, disagreement = infer_brief_by_disagreement(intent_llm or llm, und, book, prior=prior, sample_llm=fast_llm)
        _dump(out / "brief.samples.json", disagreement)
    timings["intent_s"] = round(time.time() - t, 1)
    _dump(out / "brief.json", brief.model_dump())
    from va.core import genres

    playbook = genres.pick(_as_text(brief.get("genre")) or und.get("likely_genre"), _as_text(brief.get("purpose")),
                           key=_as_text(brief.get("genre_key")) or und.get("genre_key"))
    facts = [u for u in und.get("uncertain") or [] if u.get("kind") == "fact"] if playbook.rigor != "none" else []
    _dump(out / "facts_to_verify.json", facts)
    _dump(out / "questions.json", [q.model_dump() | {"ask_score": q.ask_score} for q in book.open()])

    dirs: dict = {}
    if not skip_directions:
        log("[3/3] 生成方向" if draft else "[4/4] 生成方向")
        activity.step("directions")
        t = time.time()
        dirs = directions(llm, und, brief, facts)
        timings["directions_s"] = round(time.time() - t, 1)
        _dump(out / "directions.json", dirs)

    _dump(out / "timings.json", timings)
    activity.step("report")
    report = write_report(out / "report.html", folder, cards + skipped, und, brief, book.open(), dirs, facts)
    log(f"完成：{report}")
    return {"cards": cards, "understanding": und, "brief": brief, "questions": book.open(),
            "directions": dirs, "timings": timings, "report": report}


def _dump(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _as_text(value) -> str | None:
    if value is None:
        return None
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
