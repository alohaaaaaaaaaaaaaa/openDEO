"""Chat Completions client for MiniMax and compatible endpoints.

Configuration is read from VA_LLM_* with a MiniMax fallback (see config.example.env).

Agents only see `chat(system, messages, tools, json_mode) -> ChatResponse`.
"""

from __future__ import annotations

import base64
import io
import http.client
import json
import ssl
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

from va import activity


MINIMAX_REGIONS = {"cn": "https://api.minimaxi.com", "global": "https://api.minimax.io"}
MINIMAX_MODEL = "MiniMax-M4"

# Only these Chat Completions endpoints document a separate, displayable
# reasoning_content stream. A model name or a compatible proxy is insufficient.
# https://api-docs.deepseek.com/guides/thinking_mode/
# https://platform.minimax.io/docs/api-reference/text-openai-api
_DISPLAY_PROVIDERS = {
    "https://api.deepseek.com": "deepseek",
    "https://api.deepseek.com/v1": "deepseek",
    **{base + "/v1": "minimax" for base in (*MINIMAX_REGIONS.values(), "https://api.minimax.cn")},
}


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0

    def add(self, other: "Usage") -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cost_usd += other.cost_usd


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict = field(default_factory=dict)


@dataclass
class ChatResponse:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)


class LLM(Protocol):
    def chat(
        self,
        system: str,
        messages: list[dict],
        tools: list[dict],
        json_mode: bool = False,
    ) -> ChatResponse: ...


class OpenAICompatLLM:
    def __init__(
        self,
        model: str,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout: int = 300,
        temperature: float = 0.2,
        max_tokens: int | None = None,
        retries: int = 4,
        reasoning_effort: str | None = None,
        deadline: int | None = None,
    ):
        self.model = model
        # Keep provider settings paired when only one service is configured.
        primary = api_key or os.environ.get("VA_LLM_API_KEY")
        endpoint = base_url or os.environ.get("VA_LLM_BASE_URL")
        media_base = (os.environ.get("MINIMAX_BASE_URL") or MINIMAX_REGIONS["cn"]).rstrip("/") + "/v1"
        if primary or endpoint and endpoint.rstrip("/") != media_base:
            self.api_key = primary or ""
            self.base_url = (endpoint or "https://api.openai.com/v1").rstrip("/")
        else:
            self.api_key = os.environ.get("MINIMAX_API_KEY", "")
            self.base_url = media_base
            if not self.model and self.api_key and media_base.removesuffix("/v1") in MINIMAX_REGIONS.values():
                self.model = MINIMAX_MODEL
        self.timeout = timeout
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.retries = retries
        self.reasoning_effort = reasoning_effort
        # wall-clock cap for one chat() across all retries: without it a server that keeps
        # timing out holds the run for (retries + 1) x timeout (seen: 5 x 600 s)
        self.deadline = deadline or 2 * timeout

    @classmethod
    def from_env(cls, fast: bool = False, **kwargs) -> "OpenAICompatLLM":
        """Build from VA_LLM_* variables (see config.example.env)."""
        model = os.environ.get("VA_LLM_FAST_MODEL" if fast else "VA_LLM_MODEL") or os.environ.get("VA_LLM_MODEL")
        effort = os.environ.get("VA_LLM_FAST_EFFORT" if fast else "VA_LLM_EFFORT")
        if effort:
            kwargs.setdefault("reasoning_effort", effort)
        client = cls(model=model or "", **kwargs)
        client._require_key()
        if not client.model:
            raise RuntimeError("请在高级设置中填写主模型名称，命令行使用 VA_LLM_MODEL。")
        return client

    def _require_key(self) -> None:
        # A local, self-hosted CLI endpoint may have its own access policy.
        if not self.api_key.strip() and urlsplit(self.base_url).hostname not in ("localhost", "127.0.0.1", "::1"):
            if self.base_url.removesuffix("/v1") in MINIMAX_REGIONS.values():
                raise RuntimeError("请先在设置中填写 MiniMax 密钥，命令行使用 MINIMAX_API_KEY。")
            raise RuntimeError("请填写接口平台的策划密钥，命令行使用 VA_LLM_API_KEY。")

    def chat(
        self,
        system: str,
        messages: list[dict],
        tools: list[dict],
        json_mode: bool = False,
    ) -> ChatResponse:
        payload: dict = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, *messages],
            "temperature": self.temperature,
        }
        if self.max_tokens:
            payload["max_tokens"] = self.max_tokens
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        data = self._post(payload)

        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        text = strip_reasoning(message.get("content") or "")
        if choice.get("finish_reason") == "length" and not text and not message.get("tool_calls"):
            raise RuntimeError(
                f"{self.model} used all {self.max_tokens} output tokens on reasoning and returned no answer; "
                "raise max_tokens or lower VA_LLM_EFFORT"
            )
        calls: list[ToolCall] = []
        for index, call in enumerate(message.get("tool_calls") or []):
            function = call.get("function") or {}
            try:
                arguments = json.loads(function.get("arguments") or "{}")
            except json.JSONDecodeError:
                arguments = {}
            calls.append(
                ToolCall(
                    id=call.get("id") or f"call_{index}",
                    name=function.get("name") or "",
                    arguments=arguments,
                )
            )
        usage_data = data.get("usage") or {}
        return ChatResponse(
            text=text,
            tool_calls=calls,
            usage=Usage(
                input_tokens=int(usage_data.get("prompt_tokens") or 0),
                output_tokens=int(usage_data.get("completion_tokens") or 0),
            ),
        )

    def _post(self, payload: dict) -> dict:
        self._require_key()
        observe = not payload.get("tools") and activity.wants_output()
        options = {"stream": True, "stream_options": {"include_usage": True}} if observe else {}
        json_mode = "response_format" in payload
        body = json.dumps({**payload, **options}).encode("utf-8")
        last: Exception | None = None
        started = time.time()
        timeouts = 0
        attempt = 0
        while True:
            left = self.deadline - (time.time() - started)
            if left <= 5:
                raise RuntimeError(f"LLM request gave up after {self.deadline}s: {last}")
            request = urllib.request.Request(
                f"{self.base_url}/chat/completions",
                data=body,
                headers={
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            if self.api_key:
                request.add_unredirected_header("Authorization", f"Bearer {self.api_key}")
            accepted = False
            try:
                with activity.waiting(), urllib.request.urlopen(request, timeout=min(self.timeout, left)) as response:
                    accepted = True
                    live = None
                    if observe:
                        direct = getattr(response, "url", request.full_url) == request.full_url
                        provider = _DISPLAY_PROVIDERS.get(self.base_url) if direct else None
                        live = _LiveOutput(provider or "summary", json_mode, self.api_key)
                    if options:
                        data = _read_stream(response, started + self.deadline, live)
                    else:
                        data = json.loads(response.read().decode("utf-8"))
                    # MiniMax reports some errors inside a 200 response.
                    _check_response(data)
                    if live:
                        first = (data.get("choices") or [{}])[0]
                        live.publish(first.get("message") or {}, final=True)
            except urllib.error.HTTPError as exc:
                text = exc.read().decode("utf-8", "ignore")
                text = (text.replace(self.api_key, "…") if self.api_key else text)[:1000]
                if options and exc.code in (400, 422) and _stream_rejected(text):
                    # Only an explicit rejection can downgrade this request.
                    if "stream_options" in options and "stream_options" in text.lower():
                        del options["stream_options"]
                    else:
                        options.clear()
                    body = json.dumps({**payload, **options}).encode("utf-8")
                    continue
                if exc.code in (429, 500, 502, 503, 504) and attempt < self.retries:
                    last = RuntimeError(f"LLM HTTP {exc.code}: {text}")
                    time.sleep(min(60, 5 * 2 ** attempt))
                    attempt += 1
                    continue
                raise RuntimeError(f"LLM HTTP {exc.code}: {text}") from exc
            except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException, ssl.SSLError) as exc:
                last = exc
                timeouts += isinstance(exc, TimeoutError) or "timed out" in str(exc)
                # Once a stream has started, replaying it could duplicate a paid call.
                if not (accepted and observe) and attempt < self.retries and timeouts <= 1:
                    time.sleep(min(60, 5 * 2 ** attempt))  # 5, 10, 20, 40 s
                    attempt += 1
                    continue
                raise RuntimeError(f"LLM request failed: {exc}") from exc
            return data


def _stream_rejected(text: str) -> bool:
    field = r"(?<![a-z])stream(?:ing|_options)?(?![a-z])|流式"
    reason = (r"unsupported|not support|not allowed|unknown|unrecognized|extra_forbidden|"
              r"must be false|不支持|不允许")
    return bool(re.search(field, text, re.I) and re.search(reason, text, re.I))


def _check_response(data: dict) -> None:
    base = data.get("base_resp") or {}
    if base.get("status_code") not in (None, 0):
        raise RuntimeError(f"LLM error {base.get('status_code')}: {base.get('status_msg')}")
    if data.get("error"):
        raise RuntimeError("LLM returned an error instead of a completion")


class _LiveOutput:
    """Keep the provider's public explanation out of the answer and chat history."""

    def __init__(self, kind: str, json_mode: bool, key: str):
        self.kind = kind
        self.field = "reasoning_summary" if kind == "summary" else "reasoning_content"
        self.json_mode = json_mode
        self.keys = {k for k in (key, os.getenv("VA_LLM_API_KEY"), os.getenv("MINIMAX_API_KEY")) if k}

    def _clean(self, value, final: bool) -> str:
        if not isinstance(value, str):
            return ""
        public = strip_reasoning(value)
        before, mark, tail = public.rpartition("<")
        if mark and ("think>".startswith(tail.lower()) or "/think>".startswith(tail.lower())
                     or re.match(r"/?think\b[^>]*$", tail, re.I)):
            public = before
        for key in self.keys:
            public = public.replace(key, "…")
            # A key echoed across SSE boundaries must never appear piece by piece.
            if not final:
                start = public.find(key[0], max(0, len(public) - len(key) + 1))
                while start != -1:
                    if key.startswith(public[start:]):
                        public = public[:start]
                        break
                    start = public.find(key[0], start + 1)
        return public

    def publish(self, message: dict, *, final: bool = False) -> None:
        note = self._clean(message.get(self.field), final)
        if note:
            activity.output(note, kind=self.kind)
        public = self._clean(message.get("content"), final)
        if self.json_mode:
            public = re.sub(r"^```(?:json)?\s*", "", public, flags=re.I)
            if not public.startswith("{"):
                return
        if public:
            activity.output(public)


def _read_stream(response, deadline: float, live: _LiveOutput) -> dict:
    """Read OpenAI-compatible SSE, including the optional usage-only last event."""
    if not hasattr(response, "__iter__"):
        return json.loads(response.read())
    parts = {"content": [], live.field: []}
    usage = {}
    finish = None
    next_update = 0.0
    done = False
    for raw in response:
        if time.time() >= deadline:
            raise TimeoutError("LLM stream timed out")
        line = raw.decode("utf-8-sig").strip()
        if line.startswith("{") and not any(parts.values()):
            # Some compatible endpoints ignore stream=true and return ordinary JSON.
            return json.loads(line + response.read().decode("utf-8"))
        if not line.startswith("data:"):
            continue  # SSE comments, heartbeats and event names.
        event = line[5:].strip()
        if event == "[DONE]":
            done = True
            break
        if not event:
            continue
        chunk = json.loads(event)
        _check_response(chunk)
        usage.update(chunk.get("usage") or {})
        for choice in chunk.get("choices") or []:
            if choice.get("index", 0) != 0:
                continue
            finish = choice.get("finish_reason") or finish
            delta = choice.get("delta") or {}
            changed = False
            for name, values in parts.items():
                piece = delta.get(name)
                if isinstance(piece, str) and piece:
                    values.append(piece)
                    changed = True
            if changed and (now := time.monotonic()) >= next_update:
                live.publish({k: "".join(v) for k, v in parts.items()})
                next_update = now + .12
    if not finish and not (done and parts["content"]):
        raise RuntimeError("LLM stream ended before completion")
    choice = {"message": {k: "".join(v) for k, v in parts.items()}, "finish_reason": finish}
    return {"choices": [choice], "usage": usage}


_THINK = re.compile(r"<think\b[^>]*>.*?(?:</think\s*>|\Z)", re.S | re.I)


def strip_reasoning(text: str) -> str:
    """Some providers (MiniMax) inline chain-of-thought as <think>...</think>."""
    text = _THINK.sub("", text)
    text = re.split(r"</think\s*>", text, flags=re.I)[-1]
    return text.strip()


def image_part(path: str | Path, max_side: int = 1280) -> dict:
    """An OpenAI-style image content part (base64 JPEG), downscaled to save tokens."""
    from PIL import Image

    with Image.open(path) as img:
        return frame_part(img, max_side)


def frame_part(img, max_side: int = 1280) -> dict:
    """Share the same fitted image with the artist and compositor, without a file path."""
    img = img.convert("RGB")
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80)
    data = base64.b64encode(buf.getvalue()).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}}


def load_env(path: str | Path) -> None:
    """Minimal .env loader: KEY=VALUE lines; never overrides existing variables."""
    path = Path(path)
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.split(" #", 1)[0].strip()
        os.environ.setdefault(key.strip(), value)


def assistant_message(response: ChatResponse) -> dict:
    """OpenAI-format assistant turn, so real providers can continue the loop."""
    message: dict = {"role": "assistant", "content": response.text or ""}
    if response.tool_calls:
        message["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {
                    "name": call.name,
                    "arguments": json.dumps(call.arguments, ensure_ascii=False),
                },
            }
            for call in response.tool_calls
        ]
    return message


def parse_json(text: str) -> dict:
    """First {...} object in a model reply (tolerates ```json fences and prose around it)."""
    text = (text or "").strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if fenced:
        text = fenced.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("model did not return JSON")
    return json.loads(text[start : end + 1])


def chat_json(llm: "LLM", system: str, content, retries: int = 1) -> dict:
    """One JSON-mode call; on malformed JSON, show the model its reply and ask once more."""
    messages = [{"role": "user", "content": content}]
    response = llm.chat(system, messages, [], json_mode=True)
    for attempt in range(retries + 1):
        try:
            return parse_json(response.text)
        except ValueError:  # includes json.JSONDecodeError
            if attempt == retries:
                raise
            messages = messages + [
                {"role": "assistant", "content": response.text[:4000]},
                {"role": "user", "content": "上面的 JSON 格式有错，请只输出完整、合法的 JSON 对象。"},
            ]
            response = llm.chat(system, messages, [], json_mode=True)
    raise AssertionError("unreachable")
