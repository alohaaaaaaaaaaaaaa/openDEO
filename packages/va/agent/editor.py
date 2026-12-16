"""Editor: the only long agent loop.

Each turn: read (digest/QC) -> decide -> apply_ops -> (optionally) render -> repeat.
The loop is bounded by turns, ops and cost, and always ends with an explicit
terminal state (finish / ask_user / needs_review / budget_exhausted).
"""

from __future__ import annotations

import json
from pathlib import Path
from dataclasses import dataclass, field

from va.agent.llm import LLM, Usage, assistant_message
from va.agent.prompts import EDITOR_SYSTEM, editor_prompt
from va.agent.store import TimelineStore
from va.agent.tools import ToolContext, ToolRegistry
from va.core.digest import timeline_digest
from va.core.models import Timeline


@dataclass
class EditorResult:
    status: str
    timeline: Timeline
    turns: int
    ops_calls: int
    summary: str = ""
    usage: Usage = field(default_factory=Usage)
    events: list[dict] = field(default_factory=list)
    messages: list[dict] = field(default_factory=list)
    error: str | None = None


class Editor:
    def __init__(
        self,
        llm: LLM,
        store: TimelineStore,
        ctx: ToolContext,
        registry: ToolRegistry | None = None,
        max_turns: int = 8,
        max_ops: int = 40,
        max_usd: float = 0.5,
        system: str = EDITOR_SYSTEM,
    ):
        self.llm = llm
        self.store = store
        self.ctx = ctx
        self.registry = registry or ToolRegistry()
        self.max_turns = max_turns
        self.max_ops = max_ops
        self.max_usd = max_usd
        self.system = system

    def run(self) -> EditorResult:
        ctx = self.ctx
        messages = self.initial_messages()
        usage = Usage()
        ops_calls = 0
        turns = 0

        for turn in range(1, self.max_turns + 1):
            turns = turn
            if turn == self.max_turns and turn > 1:
                # without this the loop ends on "out of turns" and nobody learns what was changed
                messages.append({"role": "user", "content": "这是最后一轮：现在调用 finish，"
                                 "summary 写清楚改了什么、还剩什么问题没解决。"})
            try:
                response = self.llm.chat(self.system, self.view(messages), self.registry.schemas())
            except Exception as exc:  # noqa: BLE001 - keep the edits made so far; the caller decides
                return self._result("llm_error", turns, ops_calls, usage, ctx, messages,
                                    summary=f"模型调用失败，保留已做的修改：{exc}"[:300])
            usage.add(response.usage)
            if not response.tool_calls:
                return self._result(
                    "needs_review",
                    turns,
                    ops_calls,
                    usage,
                    ctx,
                    messages,
                    summary=response.text or "模型没有给出工具调用",
                )
            messages.append(assistant_message(response))
            extra: list[dict] = []
            for call in response.tool_calls:
                result = self.registry.run(call.name, call.arguments, ctx)
                messages.append(result.message(call.id))
                extra.extend(self.after_tool(call.name, result))
                if call.name == "apply_ops":
                    ops_calls += 1
                if call.name == "finish":
                    return self._result(
                        result.meta.get("status", "done"),
                        turns,
                        ops_calls,
                        usage,
                        ctx,
                        messages,
                        summary=result.meta.get("summary", ""),
                    )
                if call.name == "ask_user" and getattr(self.registry.get("ask_user"), "barrier", True):
                    return self._result(
                        "waiting_user",
                        turns,
                        ops_calls,
                        usage,
                        ctx,
                        messages,
                        summary=str(result.content),
                    )
            # tool results must directly follow the assistant turn; images etc. come after them
            messages.extend(extra)
            if ops_calls > self.max_ops:
                return self._result(
                    "budget_exhausted", turns, ops_calls, usage, ctx, messages, summary="ops 超限"
                )
            if usage.cost_usd > self.max_usd:
                return self._result(
                    "budget_exhausted", turns, ops_calls, usage, ctx, messages, summary="成本超限"
                )

        return self._result(
            "budget_exhausted", turns, ops_calls, usage, ctx, messages, summary="轮次超限。" + self._event_summary()
        )

    def _event_summary(self) -> str:
        """What was changed, from the tool log, for when the model never wrote a summary."""
        done = [e for e in self.ctx.events if e.get("ok") and e.get("tool") in ("apply_ops", "resource_line")]
        lines = sorted({e["line"] for e in self.ctx.events if e.get("tool") == "resource_line" and e.get("line")})
        ops = sum(len((e.get("args") or {}).get("ops") or []) for e in done if e.get("tool") == "apply_ops")
        parts = [f"换了画面的行：{', '.join(lines)}" if lines else "", f"做了 {ops} 个时间线修改" if ops else ""]
        return "；".join(p for p in parts if p) or "没有做任何修改"

    def initial_messages(self) -> list[dict]:
        ctx = self.ctx
        assets = [{"id": a.id, "kind": a.kind, "duration_s": round(a.duration_ticks / 90_000, 2),
                   "label": Path(a.path).stem} for a in ctx.assets.values()]
        return [{"role": "user", "content": editor_prompt(timeline_digest(ctx.timeline),
                                                          json.dumps(assets, ensure_ascii=False, indent=2))}]

    def view(self, messages: list[dict]) -> list[dict]:
        """What the model is sent this turn (the full history is kept for the trace)."""
        return messages

    def after_tool(self, name: str, result) -> list[dict]:
        """Messages to add after a turn's tool results (e.g. the frames a render produced)."""
        return []

    def _result(
        self,
        status: str,
        turns: int,
        ops_calls: int,
        usage: Usage,
        ctx: ToolContext,
        messages: list[dict],
        summary: str = "",
    ) -> EditorResult:
        return EditorResult(
            status=status,
            timeline=ctx.timeline.model_copy(deep=True),
            turns=turns,
            ops_calls=ops_calls,
            summary=summary,
            usage=usage,
            events=list(ctx.events),
            messages=messages,
        )
