"""MiniMax speech and video APIs (ASR, TTS, video generation).

Text/vision chat goes through the generic OpenAICompatLLM; this module covers
the non-chat endpoints on api.minimaxi.com.

  ASR    POST /v1/speech_to_text      multipart, model=asr-1.0, <= ~500 s per request
  TTS    POST /v1/t2a_v2              JSON, model=speech-2.8-*, audio returned as hex
  Image  POST /v1/images/generations  JSON, model=MiniMax-H3-Image, size WxH (multiples of 32), b64_json
  Video  POST /v2/video_generation    async, model=MiniMax-H3*, content parts + resolution + ratio + 4-15 s
"""

from __future__ import annotations

import http.client
import json
import ssl
import os
import time
import urllib.error
import urllib.request
import urllib.parse
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from va.media.ffmpeg import ffmpeg, ffprobe_json

ASR_CHUNK_SEC = 480.0  # stay under the per-request audio limit
ASR_PARALLEL = 4       # chunks transcribed at once


class MiniMaxError(RuntimeError):
    pass


@dataclass
class Segment:
    start: float
    end: float
    text: str
    speaker: str | None = None


@dataclass
class Transcript:
    text: str
    duration: float
    segments: list[Segment] = field(default_factory=list)


class MiniMax:
    def __init__(self, api_key: str | None = None, base_url: str | None = None, timeout: int = 300):
        self.api_key = api_key or os.environ.get("MINIMAX_API_KEY", "")
        self.base_url = (base_url or os.environ.get("MINIMAX_BASE_URL") or "https://api.minimaxi.com").rstrip("/")
        self.timeout = timeout
        if not self.api_key:
            raise MiniMaxError("MINIMAX_API_KEY is not set")

    # ------------------------------------------------------------------ http

    def _request(self, method: str, path: str, data: bytes | None = None, ctype: str | None = None,
                 timeout: int | None = None) -> bytes:
        headers = {}
        if ctype:
            headers["Content-Type"] = ctype
        last: Exception | None = None
        # A lost response can still be a billable generation. Do not submit
        # another job without a provider-supported idempotency key.
        generation = method == "POST" and path in ("/v1/images/generations", "/v2/video_generation")
        attempts = 1 if generation else 5
        for attempt in range(attempts):
            req = urllib.request.Request(self.base_url + path, data=data, method=method, headers=headers)
            req.add_unredirected_header("Authorization", f"Bearer {self.api_key}")
            try:
                with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                    return resp.read()
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", "ignore").replace(self.api_key, "…")[:500]
                if exc.code in (429, 500, 502, 503, 504) and attempt + 1 < attempts:
                    last = MiniMaxError(f"HTTP {exc.code}: {body}")
                    time.sleep(min(60, 5 * 2 ** attempt))
                    continue
                raise MiniMaxError(f"HTTP {exc.code} {path}: {body}") from exc
            except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException, ssl.SSLError) as exc:
                last = exc
                if attempt + 1 < attempts:
                    time.sleep(min(60, 5 * 2 ** attempt))
                    continue
        if generation:
            raise MiniMaxError(f"{path}: submission uncertain, check provider tasks before retrying") from last
        raise MiniMaxError(f"request failed {path}: {last}")

    def _json(self, method: str, path: str, body: dict | None = None, timeout: int | None = None) -> dict:
        raw = self._request(
            method,
            path,
            json.dumps(body).encode("utf-8") if body is not None else None,
            "application/json" if body is not None else None,
            timeout=timeout,
        )
        data = json.loads(raw.decode("utf-8"))
        base = data.get("base_resp") or {}
        if base.get("status_code") not in (None, 0):
            raise MiniMaxError(f"{path}: {base.get('status_code')} {base.get('status_msg')}")
        return data

    # ------------------------------------------------------------------- ASR

    def transcribe(self, media: str | Path, workdir: str | Path, language: str | None = None) -> Transcript:
        """Transcribe any audio/video file. Long inputs are split into chunks."""
        media, workdir = Path(media), Path(workdir)
        workdir.mkdir(parents=True, exist_ok=True)
        duration = float(ffprobe_json(media).get("format", {}).get("duration") or 0)
        if duration <= 0:
            raise MiniMaxError(f"cannot read duration of {media}")

        # Cut all chunks locally first (fast), then transcribe them in parallel.
        chunks: list[tuple[float, Path]] = []
        offset = 0.0
        while offset < duration - 0.05:
            length = min(ASR_CHUNK_SEC, duration - offset)
            chunk = workdir / f"{media.stem}.asr{len(chunks):03d}.mp3"
            ffmpeg(["-ss", f"{offset:.3f}", "-t", f"{length:.3f}", "-i", str(media),
                    "-vn", "-ac", "1", "-ar", "16000", "-b:a", "64k", str(chunk)])
            chunks.append((offset, chunk))
            offset += length

        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=min(ASR_PARALLEL, len(chunks))) as pool:
            parts = list(pool.map(lambda c: self._transcribe_chunk(c[1], language), chunks))

        segments: list[Segment] = []
        for (start, _), part in zip(chunks, parts):
            for seg in part.segments:
                segments.append(Segment(seg.start + start, seg.end + start, seg.text, seg.speaker))
        text = " ".join(p.text for p in parts if p.text).strip()
        return Transcript(text=text, duration=duration, segments=segments)

    def _transcribe_chunk(self, chunk: Path, language: str | None) -> Transcript:
        fields = {"model": "asr-1.0", "response_format": "verbose_json"}
        if language:
            fields["language"] = language
        boundary = uuid.uuid4().hex
        body = b""
        for key, value in fields.items():
            body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode()
        body += (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{chunk.name}\"\r\n"
            "Content-Type: audio/mpeg\r\n\r\n"
        ).encode() + chunk.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        raw = self._request("POST", "/v1/speech_to_text", body, f"multipart/form-data; boundary={boundary}")
        data = json.loads(raw.decode("utf-8"))
        if "error" in data:
            raise MiniMaxError(f"ASR: {data['error']}")
        return Transcript(
            text=data.get("text", ""),
            duration=float(data.get("duration") or 0),
            segments=[
                Segment(float(s["start"]), float(s["end"]), s.get("text", ""), s.get("speaker"))
                for s in data.get("segments") or []
            ],
        )

    # ------------------------------------------------------------------- TTS

    def tts(
        self,
        text: str,
        out: str | Path,
        voice_id: str = "male-qn-jingying",
        model: str = "speech-2.8-turbo",
        speed: float = 1.0,
        emotion: str | None = None,
    ) -> tuple[Path, int]:
        """Synthesize speech to an mp3. Returns (path, duration_ms)."""
        # A TTS reply for one line takes 1-5 s; a request still open after 60 s is a
        # stalled connection, not slow work. Cap it so the caller's retry can run.
        voice: dict = {"voice_id": voice_id, "speed": speed, "vol": 1.0, "pitch": 0}
        if emotion:
            voice["emotion"] = emotion
        body = {
            "model": model,
            "text": text,
            "stream": False,
            "voice_setting": voice,
            "audio_setting": {"sample_rate": 32000, "bitrate": 128000, "format": "mp3", "channel": 1},
        }
        # Selecting a Cantonese timbre alone can still yield Mandarin pronunciation.
        if voice_id.startswith("Cantonese_"):
            body["language_boost"] = "Chinese,Yue"
        data = self._json("POST", "/v1/t2a_v2", timeout=60, body=body)
        audio = (data.get("data") or {}).get("audio")
        if not audio:
            raise MiniMaxError("TTS returned no audio")
        out = Path(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(bytes.fromhex(audio))
        return out, int((data.get("extra_info") or {}).get("audio_length") or 0)

    def system_voices(self) -> list[dict]:
        data = self._json("POST", "/v1/get_voice", {"voice_type": "system"})
        return data.get("system_voice") or []

    # ----------------------------------------------------------------- image

    def image(self, prompt: str, out: str | Path, size: str = "1920x1088",
              model: str = "MiniMax-H3-Image") -> Path:
        """One generated image (H3-Image is token-billed in mainland China).
        Not idempotent: a retry after a timeout generates and bills again."""
        import base64

        data = self._json("POST", "/v1/images/generations", {
            "model": model, "prompt": prompt, "size": size, "n": 1,
            "response_format": "b64_json", "output_format": "jpeg"})
        item = (data.get("data") or [{}])[0]
        if "error" in item or not item.get("b64_json"):
            raise MiniMaxError(f"image failed: {item.get('error') or 'no image returned'}")
        out = Path(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(base64.b64decode(item["b64_json"]))
        return out

    # ----------------------------------------------------------------- video

    def video_submit(self, prompt: str, model: str = "MiniMax-H3-Lite", duration: int = 6,
                     resolution: str = "768P", ratio: str = "16:9", first_frame_image: str | None = None) -> str:
        """Start a generation task (billed per output second). Returns task_id.

        v2 API: content is a list of parts; text-only requests must
        give an explicit ratio; H3-Lite takes 4-15 s at 480P/768P."""
        content: list[dict] = [{"type": "text", "text": prompt}]
        if first_frame_image:
            content.insert(0, {"type": "image_url", "image_url": {"url": first_frame_image}, "role": "first_frame"})
        body = {"model": model, "content": content, "resolution": resolution,
                "duration": int(min(15, max(4, duration)))}
        if not first_frame_image:
            body["ratio"] = ratio
        return self._json("POST", "/v2/video_generation", body)["task_id"]

    def video_status(self, task_id: str) -> dict:
        # v2 can return a page of recent jobs, most recent first, even when
        # task_id is supplied. Never adopt another job's video or failure.
        if task_id is None or not str(task_id).strip():
            raise MiniMaxError("missing video task id")
        query = urllib.parse.urlencode({"task_id": task_id})
        data = self._json("GET", f"/v2/query/video_generation?{query}")
        for item in data.get("items") or []:
            if isinstance(item, dict) and str(item.get("task_id") or item.get("id") or "") == str(task_id):
                return item
        return {}

    def video_wait(self, task_id: str, out: str | Path, poll_sec: float = 10, timeout_sec: float = 1200) -> Path:
        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            try:
                item = self.video_status(task_id)
            except MiniMaxError:  # a dropped poll is not a failed task
                time.sleep(poll_sec)
                continue
            state = str(item.get("status", "")).lower()
            if state in ("succeeded", "success"):
                url = (item.get("content") or {}).get("url")
                if not url:
                    raise MiniMaxError(f"video task {task_id} succeeded without a url")
                out = Path(out)
                out.parent.mkdir(parents=True, exist_ok=True)
                from va.sourcing.search import fetch

                out.write_bytes(fetch(url, timeout=self.timeout))
                return out
            if state in ("failed", "fail", "cancelled", "canceled"):
                raise MiniMaxError(f"video task {task_id} {state}: {item}")
            time.sleep(poll_sec)
        raise MiniMaxError(f"video task {task_id} timed out")
