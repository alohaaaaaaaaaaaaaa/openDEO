"""Tools exposed to the Editor loop.

Contracts (learned from PentAGI/ARTEX):
  * typed JSON schema, no free-form shell
  * recoverable failures come back as Content (the model can fix them)
  * errors are reserved for "the call could not produce a result"
  * ask_user / finish are barriers: calling them ends the loop
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from va.core.digest import timeline_digest
from va.core.models import AssetMeta, Timeline
from va.core.ops import ApplyResult
from va.core.validate import Issue
from va.core.time import sec_to_ticks, ticks_to_sec
from va.media.render import RenderPlan
from va.qc.runner import run_qc
from va.agent.store import TimelineStore


@dataclass
class ToolResult:
    ok: bool
    content: str = ""
    error: str | None = None
    meta: dict = field(default_factory=dict)

    def message(self, call_id: str) -> dict:
        return {
            "role": "tool",
            "tool_call_id": call_id,
            "content": self.error if self.error else self.content,
        }


@dataclass
class ToolContext:
    store: TimelineStore
    project_id: str
    workdir: Path
    renderer: Any | None = None
    qc_fn: Callable[[Path, Timeline], Any] = run_qc
    last_render: dict | None = None
    events: list[dict] = field(default_factory=list)

    @property
    def timeline(self) -> Timeline:
        return self.store.timeline

    @property
    def assets(self) -> dict[str, AssetMeta]:
        return self.store.assets

    def log(self, name: str, args: dict, result: ToolResult) -> None:
        self.events.append(
            {
                "ts": round(time.time(), 3),
                "tool": name,
                "args": args,
                "ok": result.ok,
                "error": result.error,
                "version": self.timeline.version,
            }
        )



class BaseTool:
    name = ""
    description = ""
    parameters: dict = {"type": "object", "properties": {}}
    barrier = False

    def schema(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    def run(self, ctx: ToolContext, args: dict) -> ToolResult:  # pragma: no cover
        raise NotImplementedError


class GetTimelineTool(BaseTool):
    name = "get_timeline"
    description = "Return the current timeline digest (tracks, clips, captions, duration)."
    parameters = {"type": "object", "properties": {}}

    def run(self, ctx: ToolContext, args: dict) -> ToolResult:
        return ToolResult(True, timeline_digest(ctx.timeline))


class GetAssetsTool(BaseTool):
    name = "get_assets"
    description = "List available assets with id, kind, duration and a short label."
    parameters = {"type": "object", "properties": {}}

    def run(self, ctx: ToolContext, args: dict) -> ToolResult:
        rows = []
        for asset in ctx.assets.values():
            rows.append(
                {
                    "id": asset.id,
                    "kind": asset.kind,
                    "duration_s": round(ticks_to_sec(asset.duration_ticks), 2),
                    "label": Path(asset.path).stem,
                }
            )
        return ToolResult(True, json.dumps(rows, ensure_ascii=False))


def _fade_ticks(op: dict) -> dict:
    """Accept seconds at the model boundary. Legacy callers use explicit tick counts."""
    if op.get("op") != "set_fade":
        return op
    out = op.copy()
    fields = ("fade_in", "fade_out")
    for key in fields:
        seconds = key + "_s"
        if seconds in op:
            if key in op:
                raise ValueError(f"Use only {seconds} (seconds), not both units")
            out[key] = sec_to_ticks(float(out.pop(seconds)))
        elif key in op:
            value = float(op[key])
            if not value.is_integer() or 0 < value < sec_to_ticks(.001):
                raise ValueError(f"{key} is in ticks. For seconds use {seconds}, e.g. {seconds}=2")
            out[key] = int(value)
    if not any(key in out for key in fields):
        raise ValueError("set_fade requires fade_in_s or fade_out_s in seconds")
    return out


class ApplyOpsTool(BaseTool):
    name = "apply_ops"
    description = (
        "Apply a batch of edit operations atomically. If any op fails, nothing changes. "
        "Returns {ok, version, issues, changed}. Ops schema: see system prompt."
    )
    parameters = {
        "type": "object",
        "properties": {
            "ops": {"type": "array", "items": {"type": "object"}},
            "note": {"type": "string", "description": "why this change"},
        },
        "required": ["ops"],
    }

    def __init__(self, check: Callable[[Timeline, Timeline], str | None] | None = None):
        self.check = check

    def run(self, ctx: ToolContext, args: dict) -> ToolResult:
        ops = args.get("ops") or []
        if not isinstance(ops, list) or any(not isinstance(op, dict) for op in ops):
            return ToolResult(False, error="ops must be an array of objects")
        try:
            ops = [_fade_ticks(op) for op in ops]
        except (ValueError, TypeError, OverflowError) as exc:
            return ToolResult(False, error=str(exc))
        before = ctx.timeline
        # Review needs the actual resulting times, including generated IDs,
        # track-wide changes and defaults. Keep the candidate out of undo
        # history until the entire batch passes the scope check.
        store = TimelineStore(before, ctx.assets) if self.check else ctx.store
        result = store.apply(ops)
        if self.check and result.ok:
            reason = self.check(before, store.timeline)
            if reason:
                issue = Issue("REVIEW_SCOPE", "error", reason)
                result = ApplyResult(False, None, [issue], [], before.version)
            elif store.timeline.version != before.version:
                ctx.store.timeline = store.timeline
                ctx.store.versions.append(store.timeline)
        if result.ok and result.version != before.version:
            ctx.last_render = None
        payload = result.to_dict()
        payload["duration_s"] = round(ticks_to_sec(ctx.timeline.duration_ticks), 2)
        return ToolResult(True, json.dumps(payload, ensure_ascii=False), meta=payload)


class RenderProxyTool(BaseTool):
    name = "render_proxy"
    description = (
        "Render a 540p proxy of the current timeline and run QC. "
        "Returns duration, QC status/issues and a contact-sheet path."
    )
    parameters = {
        "type": "object",
        "properties": {
            "reason": {"type": "string"},
            "contact_sheet": {"type": "boolean", "default": True},
        },
    }

    def run(self, ctx: ToolContext, args: dict) -> ToolResult:
        if ctx.renderer is None:
            return ToolResult(False, error="renderer is not configured")
        version = ctx.timeline.version
        out = ctx.workdir / f"proxy_v{version}.mp4"
        try:
            result = ctx.renderer.render(
                ctx.timeline, ctx.assets, out, RenderPlan(proxy=True, motion=True)
            )
        except Exception as exc:  # noqa: BLE001 - surface ffmpeg errors to the model
            return ToolResult(False, error=f"render failed: {exc}")
        report = ctx.qc_fn(Path(result.path), ctx.timeline)
        sheet = None
        if args.get("contact_sheet", True):
            from va.media.contact import contact_sheet

            try:
                sheet = str(contact_sheet(result.path, ctx.workdir / f"contact_v{version}.jpg", count=9, cols=3))
            except Exception:  # noqa: BLE001 - contact sheet is best-effort
                sheet = None
        payload = {
            "version": version,
            "out": str(result.path),
            "duration_s": round(ticks_to_sec(result.duration_ticks), 2),
            "qc": report.to_dict(),
            "contact_sheet": sheet,
        }
        ctx.last_render = payload
        return ToolResult(True, json.dumps(payload, ensure_ascii=False), meta=payload)


class GetQcTool(BaseTool):
    name = "get_qc"
    description = "Return the QC report of the last proxy render."
    parameters = {"type": "object", "properties": {}}

    def run(self, ctx: ToolContext, args: dict) -> ToolResult:
        if not ctx.last_render:
            return ToolResult(False, error="no render yet; call render_proxy first")
        return ToolResult(True, json.dumps(ctx.last_render["qc"], ensure_ascii=False))


class AskUserTool(BaseTool):
    name = "ask_user"
    description = "Ask the human a decision question with concrete options. Ends the loop."
    parameters = {
        "type": "object",
        "properties": {
            "question": {"type": "string"},
            "options": {"type": "array", "items": {"type": "string"}},
            "default": {"type": "string"},
        },
        "required": ["question"],
    }
    barrier = True

    def run(self, ctx: ToolContext, args: dict) -> ToolResult:
        return ToolResult(
            True,
            json.dumps({"question": args.get("question"), "options": args.get("options", [])}, ensure_ascii=False),
            meta={"kind": "ask", **args},
        )


class FinishTool(BaseTool):
    name = "finish"
    description = "End the edit loop with a summary. status=done or needs_review."
    parameters = {
        "type": "object",
        "properties": {
            "summary": {"type": "string"},
            "status": {"type": "string", "enum": ["done", "needs_review"], "default": "done"},
        },
        "required": ["summary"],
    }
    barrier = True

    def run(self, ctx: ToolContext, args: dict) -> ToolResult:
        return ToolResult(
            True,
            args.get("summary", ""),
            meta={"kind": "finish", "status": args.get("status", "done"), "summary": args.get("summary", "")},
        )


class ToolRegistry:
    def __init__(self, tools: list[BaseTool] | None = None):
        self.tools: dict[str, BaseTool] = {}
        for tool in tools or [
            GetTimelineTool(),
            GetAssetsTool(),
            ApplyOpsTool(),
            RenderProxyTool(),
            GetQcTool(),
            AskUserTool(),
            FinishTool(),
        ]:
            self.register(tool)

    def register(self, tool: BaseTool) -> None:
        self.tools[tool.name] = tool

    def schemas(self) -> list[dict]:
        return [tool.schema() for tool in self.tools.values()]

    def get(self, name: str) -> BaseTool | None:
        return self.tools.get(name)

    def run(self, name: str, args: dict, ctx: ToolContext) -> ToolResult:
        tool = self.get(name)
        if tool is None:
            return ToolResult(False, error=f"unknown tool: {name}")
        try:
            result = tool.run(ctx, args or {})
        except TypeError as exc:
            return ToolResult(False, error=f"bad arguments for {name}: {exc}")
        except Exception as exc:  # noqa: BLE001 - tool failures are data for the model
            return ToolResult(False, error=f"{name} failed: {exc}")
        ctx.log(name, args or {}, result)
        return result
