"""Close the human loop.

    va answer <run_dir> answers.json      # the JSON the report's button produces

Answers become locked Brief fields and decisions; a chosen direction is recorded.
`va understand` reads brief.locked.json on the next run, so locked fields are kept
and their questions are not asked again; `va plan` refuses to run until a direction
was chosen (or the user explicitly delegated with "direction": "auto").

answers.json:
  {"q01": {"option_id": "o2", "free_text": null},
   "q05": {"option_id": null, "free_text": "做成 90 秒"},
   "q07": {"delegate": true},
   "q08": {"option_id": "__direction_duration__"},
   "direction": "d2" | "auto" | null}
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from va.core.brief import FIELD_COST, Brief, BriefField, Question
from va.creative import clean_note, is_creative

DECISIONS = "decisions.json"
LOCKED = "brief.locked.json"
CHOSEN = "direction.chosen.json"
DIRECTION_DURATION = "__direction_duration__"


def direction_seconds(value) -> int | float | None:
    """Read a direction's numeric seconds, including numbers returned as strings."""
    if type(value) not in (int, float, str):
        return None
    try:
        seconds = float(value)
    except (ValueError, OverflowError):
        return None
    if 0 < seconds < 1e8:
        return int(seconds) if seconds.is_integer() else seconds
    return None


def resolve_direction(dirs: dict, selection: str) -> dict | None:
    """Both the recommendation and a manual choice must identify one direction."""
    if not isinstance(dirs, dict) or not isinstance(dirs.get("directions"), list):
        return None
    pick = dirs.get("recommended") if selection == "auto" else selection
    if not isinstance(pick, str) or not pick.strip() or pick == "auto":
        return None
    matches = [d for d in dirs["directions"] if isinstance(d, dict) and d.get("id") == pick]
    return matches[0] if len(matches) == 1 else None


def follow_duration(q: Question, dirs: dict) -> bool:
    """Offer the extra choice only if every selectable direction has a usable duration."""
    if (q.subject not in ("brief.duration_s", "duration_s") or q.status != "open"
            or not q.allow_delegate or not q.default.strip()
            or any(o.id == DIRECTION_DURATION for o in q.options)):
        return False
    defaults = [o for o in q.options if o.id == q.default]
    if len(defaults) != 1 or not defaults[0].label.strip():
        return False
    rows = dirs.get("directions") if isinstance(dirs, dict) else None
    if not isinstance(rows, list) or not rows:
        return False
    seen = set()
    for row in rows:
        key = row.get("id") if isinstance(row, dict) else None
        if (not isinstance(key, str) or not key.strip() or key == "auto" or key in seen
                or direction_seconds(row.get("duration_s")) is None):
            return False
        seen.add(key)
    return True


def _load(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def legacy_draft(run: Path, *, archived_sha256: str | None = None) -> dict | None:
    """An old Studio text-only analysis stored its sole input as card a1.

    Reanalysis archives stale cards. Only consult those when the caller can
    verify the original document still has the very same contents.
    """
    run = run.resolve()
    folder = run / "cards"
    if folder.is_symlink() or folder.is_junction():
        return None
    paths = [folder / "a1.json"]
    if archived_sha256:
        paths.extend(folder.glob("previous-*/a1.json"))
    for path in paths:
        if path.parent.is_symlink() or path.parent.is_junction() or path.is_symlink() or not path.is_file():
            continue
        try:
            card = _load(path, None)
        except (OSError, ValueError):
            continue
        if (isinstance(card, dict) and card.get("kind") == "doc" and isinstance(card.get("path"), str)
                and is_creative(run, card["path"]) and (path.parent == folder or card.get("sha256") == archived_sha256)):
            return card
    return None


def draft_text(draft: dict) -> str:
    """Recover a missing old note from saved paragraphs, never from a path in metadata."""
    chunks = draft.get("chunks")
    if not isinstance(chunks, list):
        return ""
    paragraphs = (c["text"] for c in chunks if isinstance(c, dict) and isinstance(c.get("text"), str))
    return clean_note("\n\n".join(paragraphs))


def _dump(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def apply_answers(run: Path, answers: dict, user: str = "user") -> dict:
    """Record answers; returns a summary of what changed."""
    questions = [Question.model_validate(q) for q in _load(run / "questions.json", [])]
    by_id = {q.id: q for q in questions}
    brief = Brief.model_validate(_load(run / "brief.json", {}))
    locked = Brief.model_validate(_load(run / LOCKED, {"fields": {}}))
    decisions: list[dict] = _load(run / DECISIONS, [])
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    applied, unknown, notes = [], [], []
    direction = answers.get("direction")
    dirs, chosen, selected = {}, None, None
    if direction not in (None, ""):
        dirs = _load(run / "directions.json", {})
        selected = resolve_direction(dirs, direction)
        if selected is None:
            unknown.append("direction")
            notes.append(f"direction {direction!r} not found or ambiguous")
        else:
            by = "system(delegated)" if direction == "auto" else user
            chosen = {"id": selected["id"], "by": by, "at": now}

    for qid, ans in answers.items():
        if qid == "creative_note":
            text = str(ans or "").strip()
            if text:
                note = BriefField(value=text, confidence=1, source="user", locked=True)
                brief.fields[qid] = locked.fields[qid] = note
                decisions.append({"subject": qid, "value": text, "decided_by": user, "at": now})
            continue
        if qid == "direction":
            continue
        q = by_id.get(qid)
        if q is None:
            unknown.append(qid)
            continue
        ans = ans if isinstance(ans, dict) else {"option_id": ans}
        delegated = bool(ans.get("delegate"))
        requested = ans.get("option_id")
        text = (ans.get("free_text") or "").strip()
        option_id = None
        if text:
            value = text
        elif requested == DIRECTION_DURATION and not any(o.id == requested for o in q.options):
            # Only a new explicit marker follows the direction. A legacy delegate
            # still selects the stored default, even for a duration question.
            if selected is None or not follow_duration(q, dirs):
                unknown.append(qid)
                notes.append(f"{qid}: cannot follow direction duration, skipped")
                continue
            option_id = DIRECTION_DURATION
            value = direction_seconds(selected["duration_s"])
        else:
            option_id = q.default if delegated else requested
            value = next((o.label for o in q.options if o.id == option_id), None)
        if value is None:
            notes.append(f"{qid}: no option or text, skipped")
            continue
        decisions.append({"subject": q.subject, "question": q.id, "text": q.text, "value": value,
                          "option_id": option_id,
                          "decided_by": "system(delegated)" if delegated else user, "at": now})
        field = q.subject.removeprefix("brief.")
        if field in FIELD_COST:
            # the user's own words win over an option label; both lock the field (contract C4)
            locked.fields[field] = BriefField(value=value, confidence=1.0, evidence=[f"question:{q.id}"],
                                              source="user", locked=True)
            brief.fields[field] = locked.fields[field]
        applied.append(qid)

    if chosen:
        _dump(run / CHOSEN, chosen)
        decisions.append({"subject": "direction", "value": chosen["id"], "decided_by": chosen["by"], "at": now})

    locked.version += 1
    _dump(run / LOCKED, locked.model_dump())
    _dump(run / "brief.json", brief.model_dump())
    _dump(run / DECISIONS, decisions)
    remaining = [q.id for q in questions if q.id not in applied and q.id not in answered_ids(decisions)]
    return {"applied": applied, "unknown": unknown, "notes": notes, "direction": chosen,
            "locked_fields": sorted(k for k, f in locked.fields.items() if f.locked), "open_questions": remaining}


def answered_ids(decisions: list[dict]) -> set[str]:
    return {d["question"] for d in decisions if d.get("question")}


def chosen_direction(run: Path) -> dict | None:
    return _load(run / CHOSEN, None)


def brief_for_edit(run: Path) -> Brief:
    """Include decisions about intent and material, even when no predefined field fits."""
    brief = Brief.model_validate_json((run / "brief.json").read_text(encoding="utf-8"))
    note = brief.get("creative_note")
    if isinstance(note, str) and (cleaned := clean_note(note)) != note and legacy_draft(run):
        brief.fields["creative_note"].value = cleaned
    elif not note and (draft := legacy_draft(run)) and (text := draft_text(draft)):
        brief.fields["creative_note"] = BriefField(value=text, source="user", locked=True, confidence=1)
    latest = {}
    for item in _load(run / DECISIONS, []):
        subject = item.get("subject", "")
        if not item.get("question") or subject.removeprefix("brief.") in FIELD_COST:
            continue
        key = (subject, item.get("text") or item["question"])
        latest[key] = {"question": key[1], "answer": item["value"]}
    if latest:
        brief.fields["clarifications"] = BriefField(value=list(latest.values()), source="user",
                                                   confidence=1, locked=True)
    return brief
