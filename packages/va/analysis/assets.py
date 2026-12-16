"""Per-asset analysis: one file in, one AssetCard out.

Deterministic extraction (text, chunks, keyframes, ASR) runs first; a single
multimodal LLM call then summarizes the asset. The LLM never sees raw bytes
of long media, only extracted text and downscaled frame grids (contract C2).
"""

from __future__ import annotations

import hashlib
import html
import json
import math
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory

from va.agent.llm import LLM, chat_json, image_part
from va.media.ffmpeg import ffmpeg, ffprobe_json

DOC_EXT = {".pdf", ".html", ".htm", ".txt", ".md", ".docx"}
HEIF_EXT = {".heic", ".heif"}
CONVERT_EXT = HEIF_EXT | {".bmp", ".tif", ".tiff"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif"} | CONVERT_EXT
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}

MAX_DOC_CHARS = 24_000  # text sent to the model per document


@dataclass
class Chunk:
    id: str
    text: str
    loc: str  # "p3" for PDF pages, "§12" for paragraphs, "表1行2列3§12" for a Word cell


@dataclass
class AssetCard:
    id: str
    path: str
    name: str
    kind: str  # doc | image | video | audio | unsupported
    sha256: str
    meta: dict = field(default_factory=dict)
    chunks: list[Chunk] = field(default_factory=list)
    transcript: list[dict] = field(default_factory=list)
    shots: list[dict] = field(default_factory=list)   # start/end, sample_times and observed phases, in source seconds
    sound: list[dict] = field(default_factory=list)   # [{start,end,kind,loudness}]
    preview: str | None = None  # still image or shot sheet used for G0 and for the model
    summary: dict = field(default_factory=dict)
    error: str | None = None
    source_path: str | None = None  # original file if path points to a converted still

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "AssetCard":
        data = dict(data)
        data["chunks"] = [Chunk(**c) for c in data.get("chunks", [])]
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in data.items() if k in known})

    def brief(self) -> dict:
        """What the cross-asset step sees: summary plus a few locatable quotes."""
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "meta": self.meta,
            "summary": self.summary,
            "error": self.error,
        }


def kind_of(path: Path) -> str | None:
    ext = path.suffix.lower()
    if ext in DOC_EXT:
        return "doc"
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    if ext in AUDIO_EXT:
        return "audio"
    return None


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _decode_heif(path: Path, output: Path) -> None:
    """Use macOS ImageIO for HEIF (including tiled phone photos), then local FFmpeg."""
    if sips := shutil.which("sips"):
        try:
            subprocess.run([sips, "-s", "format", "png", str(path), "--out", str(output)],
                           capture_output=True, timeout=60, check=True)
            if output.is_file() and output.stat().st_size:
                return
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        ffmpeg(["-v", "error", "-protocol_whitelist", "file,pipe", "-i", str(path), "-frames:v", "1",
                "-an", str(output)], timeout=60)
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        raise ValueError("无法解码 HEIC/HEIF。请确认照片完整，或用照片应用导出为 JPEG/PNG 后重试。") from exc


def prepare_image(path: Path, workdir: Path) -> tuple[Path, dict]:
    """Use one upright still for previews, direction and rendering. Never modify the original."""
    from PIL import Image, ImageOps

    path = path.resolve()
    ext = path.suffix.lower()
    if ext not in IMAGE_EXT:
        raise ValueError(f"暂不支持图片格式 {ext}，请转为 JPEG 或 PNG。")
    try:
        workdir = workdir.resolve()
        workdir.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=workdir) as temp:
            source = path
            if ext in HEIF_EXT:
                source = Path(temp) / "decoded.png"
                _decode_heif(path, source)
            with Image.open(source) as img:
                # Loading TIFF applies its orientation in Pillow. Read EXIF afterwards
                # to avoid applying a quarter-turn twice.
                img.load()
                exif = img.getexif()
                meta = {"width": img.width, "height": img.height}
                if exif.get(306):
                    meta["taken_at"] = str(exif.get(306))
                if ext not in CONVERT_EXT and exif.get(274, 1) == 1:
                    return path, meta
                upright = ImageOps.exif_transpose(img) if exif.get(274, 1) != 1 else img
                if upright.mode.startswith("I;16"):
                    # Pillow's direct 16-bit grayscale -> RGB conversion clips above 255.
                    upright = upright.convert("I").point(lambda value: value / 257)
                mode = "RGBA" if "A" in upright.getbands() or "transparency" in upright.info else "RGB"
                temp_png = Path(temp) / "upright.png"
                if upright.mode != mode:
                    upright = upright.convert(mode)
                upright.save(temp_png)
                dest = workdir / f"upright-{sha256(path)[:16]}.png"
                if dest == path:
                    dest = workdir / f"copy-{dest.name}"
                temp_png.replace(dest)
                meta.update(width=upright.width, height=upright.height, source_format=ext[1:].upper())
                if ext in (".tif", ".tiff") and img.n_frames > 1:
                    meta["pages"] = img.n_frames
                    meta["note"] = "多页 TIFF 仅使用第一页。"
                return dest, meta
    except (OSError, Image.DecompressionBombError, SyntaxError) as exc:
        raise ValueError(f"无法读取或转换图片 {path.name}。请检查文件和项目目录，或导出为 JPEG/PNG。") from exc


# --------------------------------------------------------------------------
# text extraction
# --------------------------------------------------------------------------

_TAG_BLOCK = re.compile(r"<(script|style|noscript|svg|nav|footer|header|form)\b.*?</\1>", re.S | re.I)
_BREAK = re.compile(r"</?(p|div|br|h[1-6]|li|tr|blockquote|section|article)\b[^>]*>", re.I)
_TAG = re.compile(r"<[^>]+>")


def html_text(raw: str) -> tuple[str, list[str]]:
    """(title, paragraphs) from an HTML page, without external parsers."""
    title_match = re.search(r"<title[^>]*>(.*?)</title>", raw, re.S | re.I)
    title = html.unescape(title_match.group(1)).strip() if title_match else ""
    body = _TAG_BLOCK.sub(" ", raw)
    body = _BREAK.sub("\n", body)
    body = html.unescape(_TAG.sub(" ", body))
    paras = []
    for line in body.splitlines():
        line = re.sub(r"\s+", " ", line).strip()
        if len(line) >= 25:  # drop menu items, buttons, bylines
            paras.append(line)
    return title, paras


def doc_chunks(path: Path) -> tuple[dict, list[Chunk]]:
    ext = path.suffix.lower()
    if ext == ".docx":
        from va.analysis.docx import read_docx

        meta, parts = read_docx(path)
        return meta, [Chunk(id=f"s{i}", text=text, loc=loc) for i, (loc, text) in enumerate(parts, 1)]
    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        chunks = []
        for index, page in enumerate(reader.pages, start=1):
            text = re.sub(r"[ \t]+", " ", page.extract_text() or "").strip()
            if text:
                chunks.append(Chunk(id=f"p{index}", text=text, loc=f"p{index}"))
        title = (reader.metadata.title if reader.metadata else None) or ""
        return {"pages": len(reader.pages), "title": title}, chunks
    if ext not in DOC_EXT:
        raise ValueError(f"暂不支持文档格式 {ext}，请另存为 DOCX、PDF 或 UTF-8 文本。")
    raw = path.read_text(encoding="utf-8", errors="ignore")
    if ext in (".html", ".htm"):
        title, paras = html_text(raw)
    else:
        title, paras = "", [p.strip() for p in re.split(r"\n\s*\n|\n", raw) if p.strip()]
    chunks = [Chunk(id=f"s{i}", text=p, loc=f"§{i}") for i, p in enumerate(paras, start=1)]
    return {"title": title, "paragraphs": len(paras)}, chunks


def _numbered(chunks: list[Chunk], limit: int = MAX_DOC_CHARS) -> tuple[str, bool]:
    out, used = [], 0
    for c in chunks:
        line = f"[{c.loc}] {c.text}"
        remaining = limit - used - bool(out)
        if len(line) > remaining:
            if remaining > len(c.loc) + 3:
                out.append(line[:remaining])
            return "\n".join(out), True
        used += len(line) + bool(out)
        out.append(line)
    return "\n".join(out), False



# --------------------------------------------------------------------------
# analysis
# --------------------------------------------------------------------------

DESCRIBE_SYSTEM = """你是视频制片助理，负责给一份素材写"素材卡"。只描述素材里实际有的东西，不推测用户要做什么片子。
只输出一个 JSON 对象，不要 markdown，不要解释。"""

DOC_PROMPT = """素材文件名：{name}
文档信息：{meta}
下面是文档正文，每段前面的 [位置] 是原文定位{truncated}：

{text}

输出 JSON：
{{
  "one_line": "这份文档是什么（一句话，说明类型：新闻/报告/公告/信件/笔记/大纲…）",
  "date": "文档日期或所述事件日期，未知写 null",
  "source": "出处/作者/机构，未知写 null",
  "points": ["要点，最多 8 条"],
  "entities": [{{"name": "人物/机构/产品", "role": "在文中的角色"}}],
  "events": [{{"date": "YYYY-MM 或 YYYY", "event": "发生了什么", "loc": "原文位置，如 p3 或 §12"}}],
  "quotes": [{{"text": "可直接引用的原句（逐字取自同一段，不跨单元格拼接）", "loc": "照抄该段方括号内的位置", "who": "说话人或出处"}}],
  "looks_like_user_writing": "true/false：这段文字像不像用户自己写的大纲、文案或说明（而不是外部资料）",
  "language": "zh/en/..."
}}"""

IMAGE_PROMPT = """素材文件名：{name}
图片信息：{meta}
输出 JSON：
{{
  "one_line": "画面是什么（一句话）",
  "subjects": ["主要人物/物体"],
  "setting": "场景/地点",
  "text_in_image": ["画面里能读到的文字"],
  "style": "照片/截图/插画/图表/海报…",
  "quality": "good/ok/poor，及原因",
  "usable_as": ["可以在片子里当什么用：开场/证据/氛围/产品特写…"]
}}"""

VIDEO_PROMPT = """素材文件名：{name}
视频信息：{meta}
视频共 {shot_count} 个镜头{sampled}。下方按原片时间从左到右、从上到下展示抽帧。格子下的 # 是镜头编号，后面是这一帧在原片中的秒数。
相同编号的多格来自同一镜头的不同时刻。镜头范围和抽帧时刻如下（单位秒）：
{shot_map}
声音结构（每段是什么声音、响度 LUFS）：
{sound}
声音占比：{sound_share}
语音转写（带时间，单位秒）{transcript_note}：
{transcript}

每个展示的编号只写一条 shots。逐格对照开始、动作、结果，留意短暂出现又消失的细节、物体的位置和形态变化。
区分主体动作与镜头运动，利用背景判断是否推拉或横移。固定机位下主体也可能在动。仅一帧或看不清时写“不确定”，不能从一帧断言静止。
phases 只写能看见的状态，at 照抄这一镜的抽帧秒数。选有意义的变化，不逐格重复。抽帧之间的确切动作起止无法确认。
highlights 给出能看清动作前因和结果的连续原片区间，指出入点与出点的理由。没有足够依据时留空。
声音信息来自检测与转写，无法凭音量区分音乐和现场声，未转写不等于无人说话。

输出 JSON：
{{
  "one_line": "这段视频是什么（一句话）",
  "content": "发生了什么（2-4 句，按时间顺序）",
  "people": ["出现的人物或说话人"],
  "setting": "场景",
  "speech": "有人声时说明语言和内容。未转写或证据不足写'不确定'，无音轨写'无音轨'",
  "sound": "概述声音分布和可用区间。音乐与环境声无法区分时标注需要试听",
  "shots": [{{"index": 镜头编号（从 1 开始）, "what": "主要动作及结果", "motion": "主体变化和机位变化分别说明",
    "phases": [{{"at": 抽帧秒数, "what": "这个时刻可见的状态或动作"}}], "usable": "good/ok/poor"}}],
  "highlights": [{{"start": 秒, "end": 秒, "why": "为什么值得用"}}],
  "quality": "good/ok/poor，及原因",
  "looks_hand_trimmed": "true/false：文件名或时长是否像用户从长视频里手动截出来的片段",
  "looks_professional": "true/false：像不像机构或专业团队拍的（而不是用户自己用手机拍的）",
  "usable_as": ["可以在片子里当什么用"]
}}"""



def _ask(llm: LLM, prompt: str, images: list[Path] | None = None) -> dict:
    content: list[dict] | str = prompt
    if images:
        content = [{"type": "text", "text": prompt}, *[image_part(p) for p in images]]
    return chat_json(llm, DESCRIBE_SYSTEM, content)


def verify_quotes(summary: dict, chunks: list[Chunk]) -> None:
    """Verify the complete quote inside one page, paragraph or cell and attach its true location."""
    corpus = {c.loc: re.sub(r"\s+", "", c.text) for c in chunks}
    kept, dropped = [], 0
    for quote in summary.get("quotes") or []:
        text = re.sub(r"\s+", "", str(quote.get("text") or "")) if isinstance(quote, dict) else ""
        loc = str(quote.get("loc") or "") if isinstance(quote, dict) else ""
        if len(text) >= 6 and text not in corpus.get(loc, ""):
            loc = next((key for key, source in corpus.items() if text in source), "")
        if len(text) >= 6 and loc:
            kept.append({**quote, "loc": loc})
        else:
            dropped += 1
    summary["quotes"] = kept
    if dropped:
        summary["quotes_dropped"] = dropped


def analyze(path: Path, asset_id: str, workdir: Path, llm: LLM, asr=None) -> AssetCard:
    """asr: object with transcribe(media, workdir) (e.g. MiniMax); None skips speech."""
    kind = kind_of(path) or "unsupported"
    card = AssetCard(id=asset_id, path=str(path), name=path.name, kind=kind, sha256="")
    try:
        if kind == "unsupported":
            card.error = f"不支持此素材格式 {path.suffix or '（无扩展名）'}。"
            return card
        card.sha256 = sha256(path)
        workdir.mkdir(parents=True, exist_ok=True)
        if kind == "doc":
            card.meta, card.chunks = doc_chunks(path)
            text, truncated = _numbered(card.chunks)
            if not text.strip():
                card.error = "未提取到正文。扫描件或仅含图片的文档请先识别文字。"
                return card
            card.summary = _ask(llm, DOC_PROMPT.format(
                name=path.name, meta=json.dumps(card.meta, ensure_ascii=False), text=text,
                truncated="（正文过长，已截断）" if truncated else ""))
            verify_quotes(card.summary, card.chunks)
        elif kind == "image":
            image, card.meta = prepare_image(path, workdir)
            if image != path.resolve():
                card.source_path = str(path.resolve())
            card.path = card.preview = str(image)
            card.summary = _ask(llm, IMAGE_PROMPT.format(name=path.name, meta=json.dumps(card.meta)), [image])
        elif kind in ("video", "audio"):
            _analyze_av(card, path, asset_id, workdir, llm, asr)
    except Exception as exc:  # noqa: BLE001 - one bad file must not stop the project
        card.error = f"{type(exc).__name__}: {exc}"
    return card


MAX_TRANSCRIPT_CHARS = 8000


def _video_stream(info: dict) -> dict | None:
    return next((s for s in info.get("streams", []) if s.get("codec_type") == "video"
                 and not (s.get("disposition") or {}).get("attached_pic")), None)


def _video_samples(card: AssetCard, path: Path, workdir: Path, stream: dict, duration: float) -> list[Path]:
    from va.analysis import shots as S

    # The audio tail may extend past the last picture. Keep the edit window on video.
    try:
        length = float(stream.get("duration", 0))
    except (ValueError, TypeError):
        length = 0.
    if not math.isfinite(length) or length <= 0:
        length = duration
    shots = S.shots(path, length)
    images = S.shot_sheets(path, shots, workdir / f"{card.id}_shots" / S.FRAME_SAMPLING)
    card.preview = str(images[0]) if images else None
    card.meta.update(shots=len(shots), frame_sampling=S.FRAME_SAMPLING, duration_s=round(length, 3))
    card.shots = [shot.to_dict() for shot in shots]
    return images


def refresh_video_preview(card: AssetCard, workdir: Path) -> None:
    """Upgrade a verified legacy cache locally, preserving previous paid analysis and ASR."""
    from va.analysis import shots as S

    if card.kind != "video":
        return
    current = card.meta.get("frame_sampling") == S.FRAME_SAMPLING
    if current and card.preview and Path(card.preview).is_file():
        return
    path = Path(card.path)
    info = ffprobe_json(path)
    stream = _video_stream(info)
    if not stream:
        raise ValueError("素材没有可预览的视频轨。")
    before = {s["index"]: s for s in card.shots}
    _video_samples(card, path, workdir, stream, float(info.get("format", {}).get("duration") or 0))
    for shot in card.shots:
        prior = before.get(shot["index"], {})
        # Older cards used the container duration, including any audio padding.
        if prior and any(abs(prior[k] - shot[k]) > .12 for k in ("start", "end")):
            prior = {}
        shot.update({k: prior[k] for k in ("what", "motion", "usable") if k in prior})
        shot["phases"] = _phases(prior.get("phases"), shot["sample_times"]) if current else []
    if not current:
        card.meta["visual_summary_note"] = "旧描述仅据中间帧，动作与运镜请用新版多帧图重新核对。"


def _phases(raw, times: list[float]) -> list[dict]:
    """Accept only observed moments of this shot. Allow rounding of a displayed timestamp."""
    if not times or not isinstance(raw, list):
        return []
    observed = {}
    for point in raw:
        if not isinstance(point, dict) or isinstance(point.get("at"), bool):
            continue
        what = point.get("what")
        if not isinstance(what, str) or not what.strip():
            continue
        try:
            at = float(point.get("at"))
        except (TypeError, ValueError, OverflowError):
            continue
        nearest = min(times, key=lambda t: abs(t-at))
        if abs(at-nearest) <= .00501:
            observed.setdefault(nearest, what.strip())
    return [{"at": at, "what": observed[at]} for at in sorted(observed)]


def _analyze_av(card: AssetCard, path: Path, asset_id: str, workdir: Path, llm: LLM, asr) -> None:
    from va.analysis import shots as S

    info = ffprobe_json(path)
    duration = float(info.get("format", {}).get("duration") or 0)
    video = _video_stream(info)
    has_audio = any(s.get("codec_type") == "audio" for s in info.get("streams", []))
    card.meta = {"duration_s": round(duration, 2), "has_audio": has_audio}
    if video:
        card.meta.update({"width": video.get("width"), "height": video.get("height")})

    # speech: keep only segments that look like real dialogue
    if asr is not None and has_audio:
        transcript = asr.transcribe(path, workdir / "asr")
        kept = [s for s in transcript.segments if S.is_real_speech(s.text, s.start, s.end)]
        card.transcript = [{"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text, "speaker": s.speaker}
                           for s in kept]
        dropped = len(transcript.segments) - len(kept)
        if dropped:
            card.meta["asr_dropped_segments"] = dropped

    # sound structure
    if has_audio and duration > 0:
        spans = S.sound_map(path, duration, [(s["start"], s["end"]) for s in card.transcript])
        card.sound = [x.to_dict() for x in spans]
        card.meta["sound_share"] = S.sound_summary(spans, duration)

    # shots and keyframe sheets
    images: list[Path] = []
    if video and duration > 0:
        images = _video_samples(card, path, workdir, video, duration)
    shown = [s for s in card.shots if s["sample_times"]]
    shot_map = "\n".join(f"#{s['index'] + 1} [{s['start']:.3f}–{s['end']:.3f}]  " +
                         ", ".join(f"{t:.3f}" for t in s["sample_times"]) for s in shown)

    transcript_lines = [f"[{s['start']:.0f}-{s['end']:.0f}] {s['text']}" for s in card.transcript]
    note = ""
    if sum(len(x) for x in transcript_lines) > MAX_TRANSCRIPT_CHARS:
        # sample across the whole video instead of cutting off the end
        keep = max(1, int(len(transcript_lines) * MAX_TRANSCRIPT_CHARS / sum(len(x) for x in transcript_lines)))
        transcript_lines = S.sample(transcript_lines, keep)
        note = f"（太长，均匀抽取了 {len(transcript_lines)} 段，覆盖全片）"
    sound_text = "\n".join(f"[{x['start']:.0f}-{x['end']:.0f}] {x['kind']} {x['loudness']}" for x in card.sound[:60]) or "（无音轨）"
    if has_audio and asr is None:
        note = "（未进行语音识别）"
    summary = _ask(llm, VIDEO_PROMPT.format(
        name=path.name, meta=json.dumps(card.meta, ensure_ascii=False),
        shot_count=len(card.shots), sampled=f"，抽样展示 {len(shown)} 个" if len(shown) < len(card.shots) else "",
        shot_map=shot_map or "（无画面）",
        sound=sound_text, sound_share=json.dumps(card.meta.get("sound_share", {}), ensure_ascii=False),
        transcript_note=note, transcript="\n".join(transcript_lines) or "（无转写文本）"), images)

    # sheets label shots #1..#n; Shot.index is 0-based
    by_number = {}
    for x in summary.get("shots") or []:
        if isinstance(x, dict) and str(x.get("index", "")).lstrip("#").isdigit():
            by_number[int(str(x["index"]).lstrip("#"))] = x
    described = []
    for shot in card.shots:
        number = shot["index"] + 1
        answer = by_number.get(number) if shot["sample_times"] else None
        shot.update({k: (answer or {}).get(k) for k in ("what", "motion", "usable")})
        shot["phases"] = _phases((answer or {}).get("phases"), shot["sample_times"])
        if answer:
            described.append({**answer, "index": number, "phases": shot["phases"]})
    if "shots" in summary:
        summary["shots"] = described
    card.summary = summary
