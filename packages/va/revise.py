"""User feedback on the animatic -> targeted edits (G3).

    va revise <run_dir> feedback.json

feedback.json:
  {"answers":  {"r01": {"option_id": "o1"}, "r02": {"free_text": "用真实画面"}},
   "comments": [{"line": "l4", "text": "这张图和这句话对不上"},
                {"at": 42.5, "text": "字幕太长"},
                {"text": "整体音乐小一点"}]}

Answers come from m3/review_questions.json (the questions the self-review raised).
Timecoded comments are mapped to the line playing at that time. Everything becomes one
task for the Editor, which may only re-source the lines the feedback names; edits
nobody asked for are not made. Each round is kept as m3/revisions/rNN/ (task, trace,
timeline before and after, previous and newly raised questions), so a revision
can be inspected or undone. Question IDs stay unique across rounds.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

from va.core.brief import Question
from va.core.models import Timeline
from va.core.time import TICKS


def _line_at(tl: Timeline, seconds: float) -> str | None:
    if not math.isfinite(seconds) or seconds < 0:
        return None
    t = round(seconds * TICKS)
    clips = [c for _, c in tl.video_clips()]
    # A paused player at EOF shows the last frame. A marker in a real
    # timeline gap or beyond EOF must never grant whole-film access.
    end = max((c.tl_start + c.tl_dur for c in clips), default=0)
    if t == end and end >= tl.duration_ticks:
        t -= 1
    for clip in clips:
        if clip.tl_start <= t < clip.tl_start + clip.tl_dur and clip.id.startswith("c_"):
            return clip.id.removeprefix("c_")
    return None


def _answered(feedback: dict, questions: list[Question]) -> Iterator[tuple[Question, str]]:
    """Only retire answers that actually make it into the Editor's task."""
    by_id = {q.id: q for q in questions}
    for qid, ans in (feedback.get("answers") or {}).items():
        q = by_id.get(qid)
        if q is None:
            raise ValueError(f"unknown review question {qid!r}; see m3/review_questions.json")
        ans = ans if isinstance(ans, dict) else {"option_id": ans}
        option = next((o for o in q.options if o.id == (q.default if ans.get("delegate") else ans.get("option_id"))), None)
        value = (ans.get("free_text") or "").strip() or (option.label if option else "")
        if value:
            yield q, value


def build_task(feedback: dict, questions: list[Question], tl: Timeline) -> tuple[str, set[str] | None, list[dict]]:
    """-> (task text for the Editor, lines it may edit or None for any, decisions)."""
    rows, lines, decisions, whole_film = [], set(), [], False
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for q, value in _answered(feedback, questions):
        rows.append(f"- 你问：「{q.text}」用户答：「{value}」")
        decisions.append({"subject": q.subject, "question": q.id, "value": value, "decided_by": "user", "at": now})
        named = [a.removeprefix("line:") for a in [q.subject, *q.affects] if a.startswith("line:")]
        if named:
            lines.update(named)
        else:
            whole_film = True
    for c in feedback.get("comments") or []:
        text = str(c.get("text") or "").strip()
        if not text:
            continue
        line = str(c["line"]) if c.get("line") is not None else None
        if line is not None and not any(clip.id == f"c_{line}" for _, clip in tl.video_clips()):
            raise ValueError(f"unknown review line {line!r}")
        if c.get("at") is not None:
            try:
                at = _line_at(tl, float(c["at"]))
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError("invalid review time") from exc
            if at is None or (line is not None and str(line) != at):
                raise ValueError(f"review time {c['at']!r} does not match a shot on this timeline")
            line = at
        where = f"{line}（{c['at']}s）" if line and c.get("at") is not None else (line or "整条片子")
        rows.append(f"- 用户对 {where} 说：「{text}」")
        if line:
            lines.add(str(line))
        else:
            whole_film = True
    if not rows:
        raise ValueError("feedback has no answers or comments")
    # an answer or comment about the whole film may touch any line
    return "\n".join(rows), (None if whole_film else lines), decisions


def with_decisions(task: str, history: list[dict]) -> str:
    """Carry confirmed choices across reviews, without granting fresh edit scope."""
    choices = [(d.get("subject", ""), str(d["value"])[:400]) for d in history
               if isinstance(d, dict) and d.get("value")]
    if not choices:
        return task
    return ("以下是同一版本此前已确认的选择，仅用于理解，不扩大本轮可编辑范围。"
            "除非发现新的具体问题，不要重复询问。若本轮另有要求，以本轮为准。\n"
            + json.dumps(choices[-20:], ensure_ascii=False) + "\n本轮反馈\n" + task)


def next_round(m3: Path) -> Path:
    root = m3 / "revisions"
    root.mkdir(exist_ok=True)
    n = 1 + max((int(p.name[1:]) for p in root.glob("r[0-9]*") if p.name[1:].isdecimal()), default=0)
    out = root / f"r{n:02d}"
    out.mkdir()
    return out


def _last_question_number(m3: Path, questions: list[Question]) -> int:
    # Earlier runs only recorded new questions inside a round. An answered
    # question can also survive solely in the decision log or a snapshot.
    ids = {q.id for q in questions}
    decisions = m3 / "decisions.json"
    if decisions.exists():
        ids.update(d["question"] for d in json.loads(decisions.read_text(encoding="utf-8")) if d.get("question"))
    for name in ("questions.json", "questions_before.json"):
        for path in (m3 / "revisions").glob(f"r[0-9]*/{name}"):
            ids.update(q["id"] for q in json.loads(path.read_text(encoding="utf-8")))
    return max((int(i[1:]) for i in ids if i.startswith("r") and i[1:].isdecimal()), default=0)


def _write_questions(path: Path, questions: list[Question]) -> None:
    data = [q.model_dump() | {"ask_score": q.ask_score} for q in questions]
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def update_questions(m3: Path, rnd: Path, questions: list[Question], feedback: dict,
                     new_questions: list[Question]) -> list[Question]:
    """Publish the remaining queue and return this round's questions with durable IDs."""
    answered = {q.id for q, _ in _answered(feedback, questions)}
    remaining = [q for q in questions if q.status == "open" and q.id not in answered]
    last = _last_question_number(m3, questions) if new_questions else 0
    added = [q.model_copy(update={"id": f"r{i:02d}"}) for i, q in enumerate(new_questions, last + 1)]

    current = m3 / "review_questions.json"
    backup = rnd / "questions_before.json"
    if current.exists():
        backup.write_bytes(current.read_bytes())
    else:
        _write_questions(backup, questions)
    _write_questions(rnd / "questions.json", added)
    _write_questions(current, remaining + added)
    return added
