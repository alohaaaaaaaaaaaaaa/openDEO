"""Bounded, best-effort progress for one Studio job and its CLI child."""
from __future__ import annotations

import json
import os
import threading
import time
from contextlib import contextmanager, suppress
from pathlib import Path
from tempfile import TemporaryDirectory

_ENV = "OPENDEO_ACTIVITY"
_LIMIT = 12
_OUTPUT_STEPS = {"story", "perspectives", "compare", "directions", "script", "shots"}
_OUTPUT_LIMIT = 16384
_MAX_STREAMS = 3
_EXPLANATIONS = ("deepseek", "minimax", "summary")
_CODES = frozenset({
    "materials", "story", "perspectives", "compare", "directions", "report", "script",
    "shots", "illustrate", "narration", "visuals", "assemble", "sound", "review", "export", "quality",
})


def _valid(code, done, total):
    return (type(code) is str and code in _CODES and type(done) is int and type(total) is int
            and 0 <= done <= 2**31 - 1 and 0 <= total <= 2**31 - 1 and (not total or done <= total))


def _record(steps, code, done, total):
    if steps and steps[-1]["code"] == code:
        steps[-1].update(done=done, total=total)
    else:
        steps.append(dict(code=code, at=time.monotonic_ns(), done=done, total=total))
        del steps[:-_LIMIT]


# A single CLI process owns the snapshot. Its analysis threads share the
# lock and waiter count. Standalone CLI runs have no progress file.
_target = os.environ.get(_ENV)
_lock = threading.Lock()
_steps = []
_waiters = 0
_outputs: dict[int, dict] = {}
_question = ""


def question(text: str) -> None:
    """Expose only the question explicitly addressed to the user, never a tool trace."""
    global _question
    if _target and isinstance(text, str) and text.strip():
        with _lock:
            if not _question:
                _question = text.strip()[:320]
                _publish()


def wants_output() -> bool:
    return bool(_target and _steps and _steps[-1]["code"] in _OUTPUT_STEPS)


def output(text: str, *, kind: str = "") -> None:
    """Keep independent replies separate when the three readings run concurrently."""
    if not wants_output() or not text or (kind and kind not in _EXPLANATIONS):
        return
    with _lock:
        source = threading.get_ident()
        if source not in _outputs and len(_outputs) >= _MAX_STREAMS:
            del _outputs[next(iter(_outputs))]
        reply = _outputs.setdefault(source, {})
        text = text[-_OUTPUT_LIMIT:]
        if kind:
            note = dict(kind=kind, text=text)
            if reply.get("explanation") == note:
                return
            reply["explanation"] = note
        else:
            if reply.get("answer") == text:
                return
            reply["answer"] = text
        _publish()


def _publish():
    try:
        path = Path(_target)
        temp = path.with_suffix(".tmp")
        state = dict(steps=_steps, waiting=_waiters > 0, outputs=list(_outputs.values()))
        if _question:
            state["question"] = _question
        temp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        temp.replace(path)
    except (OSError, ValueError):
        pass  # A missing or read-only temp directory must never interrupt production.


def step(code: str, *, done: int = 0, total: int = 0) -> None:
    """Start a stage or update its counters without changing its start time."""
    if _target and _valid(code, done, total):
        with _lock:
            if not _steps or _steps[-1]["code"] != code:
                _outputs.clear()
            _record(_steps, code, done, total)
            _publish()


@contextmanager
def waiting():
    """Count overlapping provider calls, including calls that fail or time out."""
    global _waiters
    if not _target:
        yield
        return
    with _lock:
        _waiters += 1
        # A retry or a subsequent request on this thread starts a new reply.
        previous = _outputs.pop(threading.get_ident(), None)
        if _waiters == 1 or previous:
            _publish()
    try:
        yield
    finally:
        with _lock:
            _waiters -= 1
            if not _waiters:
                _publish()


class Job:
    """Parent-side state. The workspace lock protects this job's lifetime."""

    def __init__(self):
        self.idea_budget_cny: float | str | None = None
        self._start = time.monotonic_ns()
        self._folder = None
        self._steps = []

    def step(self, code: str):
        if _valid(code, 0, 0):
            _record(self._steps, code, 0, 0)

    def connect(self, env):
        """Only the child gets a path. Nothing is written to the project."""
        env.pop(_ENV, None)
        self.close()
        with suppress(OSError):
            self._folder = TemporaryDirectory(prefix="opendeo-job-", ignore_cleanup_errors=True)
            env[_ENV] = str(Path(self._folder.name) / "activity.json")

    def close(self):
        if self._folder:
            with suppress(OSError):
                self._folder.cleanup()
            self._folder = None

    def snapshot(self, *, running: bool):
        data = {}
        if self._folder:
            with suppress(OSError, ValueError, RecursionError):
                with (Path(self._folder.name) / "activity.json").open("rb") as stream:
                    # Two bounded strings per reply, at most six bytes per JSON escape.
                    raw = json.loads(stream.read(2 * _MAX_STREAMS * _OUTPUT_LIMIT * 6 + 8192))
                if isinstance(raw, dict) and isinstance(raw.get("steps"), list):
                    data = raw
        # monotonic_ns uses the same clock in both processes.
        now = time.monotonic_ns()
        steps = []
        last = self._start
        for item in (self._steps + data.get("steps", []))[-_LIMIT:]:
            if not isinstance(item, dict):
                continue
            code, at, done, total = (item.get(k) for k in ("code", "at", "done", "total"))
            if _valid(code, done, total) and type(at) is int and last <= at <= now:
                steps.append(dict(code=code, at=round((at - self._start) / 1e9, 3), done=done, total=total))
                last = at
        result = dict(elapsed=round((now - self._start) / 1e9, 3),
                      waiting=running and data.get("waiting") is True, steps=steps)
        outputs = data.get("outputs")
        if (running and any(step["code"] == "review" for step in steps)
                and isinstance(data.get("question"), str) and 0 < len(data["question"]) <= 320):
            result["question"] = data["question"]
        if running and steps and steps[-1]["code"] in _OUTPUT_STEPS and isinstance(outputs, list):
            replies, explanations = [], []
            for row in outputs[:_MAX_STREAMS]:
                if isinstance(row, str):
                    row = {"answer": row}
                if not isinstance(row, dict):
                    continue
                answer = row.get("answer")
                if not isinstance(answer, str) or len(answer) > _OUTPUT_LIMIT:
                    answer = ""
                note = row.get("explanation")
                explanation = None
                if isinstance(note, dict) and note.get("kind") in _EXPLANATIONS:
                    text = note.get("text")
                    if isinstance(text, str) and 0 < len(text) <= _OUTPUT_LIMIT:
                        explanation = dict(kind=note["kind"], text=text)
                if answer or explanation:
                    replies.append(answer)
                    explanations.append(explanation)
            if replies:
                result["outputs"] = replies
            if any(explanations):
                result["explanations"] = explanations
        return result
