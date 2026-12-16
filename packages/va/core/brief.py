"""Brief, questions and decisions.

Pure domain code: no IO, no LLM. The Brief is the single source of truth for
creative intent; every field carries value, confidence, evidence, source and
a lock. Questions are scored by (1 - confidence) * rework_cost and asked
whenever the score passes a deliberately low threshold.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

Source = Literal["inferred", "user", "default", "preference"]
Cost = Literal["high", "medium", "low"]

REWORK_WEIGHT: dict[str, float] = {"high": 1.0, "medium": 0.6, "low": 0.25}
ASK_THRESHOLD = 0.15

# Field -> how expensive a wrong guess is.
FIELD_COST: dict[str, Cost] = {
    "purpose": "high",
    "platform": "high",
    "duration_s": "high",
    "genre": "high",
    "genre_key": "high",
    "thesis": "high",
    "audience": "medium",
    "tone": "medium",
    "structure": "medium",
    "visual": "high",
    "voiceover": "medium",
    "music": "medium",
    "must_use": "medium",
    "avoid": "medium",
}
FIELD_LABEL: dict[str, str] = {
    "purpose": "用途",
    "platform": "发布平台",
    "duration_s": "时长（秒）",
    "genre": "片子类型",
    "genre_key": "类型代号",
    "thesis": "核心观点",
    "audience": "受众",
    "tone": "调性",
    "structure": "结构",
    "visual": "画面做法",
    "voiceover": "旁白",
    "music": "音乐",
    "must_use": "必须用的素材",
    "avoid": "禁区",
}


class BriefField(BaseModel):
    value: Any = None
    confidence: float = 0.0
    evidence: list[str] = Field(default_factory=list)
    source: Source = "default"
    locked: bool = False


class Brief(BaseModel):
    version: int = 0
    fields: dict[str, BriefField] = Field(default_factory=dict)

    def get(self, name: str) -> Any:
        f = self.fields.get(name)
        return f.value if f else None


class BriefFieldLocked(Exception):
    pass


def patch_brief(brief: Brief, changes: dict[str, BriefField], actor: str) -> Brief:
    """Apply changes. Non-user actors may not touch locked fields (contract C4)."""
    out = brief.model_copy(deep=True)
    for name, new in changes.items():
        old = out.fields.get(name)
        if old and old.locked and actor != "user":
            raise BriefFieldLocked(name)
        out.fields[name] = new
    out.version += 1
    return out


class Option(BaseModel):
    id: str
    label: str
    detail: str = ""
    preview: str | None = None  # asset id or image path


class Question(BaseModel):
    id: str
    subject: str  # brief.duration_s / understanding / line:l_12 ...
    stage: str
    asked_by: str
    text: str
    why: str
    options: list[Option]
    default: str
    affects: list[str] = Field(default_factory=list)
    rework_cost: Cost = "medium"
    confidence: float = 0.5
    allow_delegate: bool = True
    status: Literal["open", "answered", "delegated", "superseded"] = "open"
    answer: dict | None = None

    @property
    def ask_score(self) -> float:
        return round((1.0 - self.confidence) * REWORK_WEIGHT[self.rework_cost], 3)


class Decision(BaseModel):
    subject: str
    value: Any
    origin: str  # question:q_07 | gate:g1 | delegated
    decided_by: str


class QuestionBook:
    """In-memory question service."""

    def __init__(self, threshold: float = ASK_THRESHOLD):
        self.threshold = threshold
        self.questions: list[Question] = []
        self.decisions: list[Decision] = []

    def ask(self, q: Question, force: bool = False) -> Question | None:
        """Register a question. Returns None if it is below threshold or already settled.

        force=True skips the threshold (for decisions that are always confirmed)."""
        if any(d.subject == q.subject for d in self.decisions):
            return None
        for existing in self.questions:
            if existing.subject == q.subject and existing.status == "open":
                return existing
        if q.ask_score < self.threshold and not force:
            return None
        if not any(o.id == q.default for o in q.options):
            raise ValueError(f"question {q.id}: default {q.default!r} is not an option")
        self.questions.append(q)
        return q

    def open(self) -> list[Question]:
        return sorted(
            (q for q in self.questions if q.status == "open"),
            key=lambda q: q.ask_score,
            reverse=True,
        )

    def answer(self, question_id: str, option_id: str | None = None,
               free_text: str | None = None, delegate: bool = False, user: str = "user") -> Decision:
        q = next(q for q in self.questions if q.id == question_id)
        if q.status != "open":
            raise ValueError(f"question {question_id} is {q.status}")
        if delegate:
            option_id = q.default
        option = next((o for o in q.options if o.id == option_id), None)
        value: Any = free_text if free_text else (option.label if option else None)
        q.status = "delegated" if delegate else "answered"
        q.answer = {"option_id": option_id, "free_text": free_text, "delegated": delegate}
        decision = Decision(
            subject=q.subject,
            value=value,
            origin=f"question:{q.id}",
            decided_by="system(delegated)" if delegate else user,
        )
        self.decisions.append(decision)
        return decision
