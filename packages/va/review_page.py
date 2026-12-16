"""Generate a portable review workspace from an adopted timeline and its sidecars."""

from __future__ import annotations

import base64
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

from va.core.models import Timeline
from va.core.time import ticks_to_sec

_QC = {
    "QC001": "成片时长偏离时间线", "QC002": "黑场", "QC003": "画面冻结",
    "QC004": "响度异常", "QC005": "音频峰值过高", "QC006": "长时间静音",
    "QC007": "字幕过长", "QC009": "重复使用同一段画面",
}
_GENERATORS = {
    "text_card": "文字卡", "quote_card": "引语卡", "animation": "动画",
    "ai_image": "生成图片", "ai_video": "生成视频", "frame_still": "视频截图",
    "retrieve_image": "检索图片", "retrieve_video": "检索视频",
}
_KINDS = {"image": "照片", "video": "视频", "voice": "旁白", "music": "音乐", "sfx": "音效"}


def _load(path: Path, default):
    if not path.is_file():
        return default
    # A silent mix can produce -Infinity LUFS in the Python QC report.
    return json.loads(path.read_text(encoding="utf-8"), parse_constant=lambda _: None)


def _source(asset: dict, fallback: str) -> str:
    rights = asset.get("rights") or {}
    generator = asset.get("generator") or ""
    credit = rights.get("attribution") or asset.get("label") or _GENERATORS.get(generator)
    # A project may have been produced on a different OS from the review page.
    name = credit or Path(str(asset.get("path") or "").replace("\\", "/")).name or fallback
    return " · ".join(str(v) for v in (name, rights.get("page")) if v)


def _thumbnails(video: Path, shots: list[dict], fps: float) -> None:
    """One bounded decode. The review tools also work without a decoder or preview."""
    if not video.is_file() or not shots:
        return
    samples = []
    for shot in shots[:96]:
        # Pick a frame of the host, avoiding any brief picture inserts.
        a = shot["at"]
        spans = []
        for cut in shot["inserts"]:
            spans.append((a, cut["at"]))
            a = cut["end"]
        spans.append((a, shot["end"]))
        start, end = max(spans, key=lambda s: s[1] - s[0])
        samples.append(max(0, int((start + end) * .5 * fps)))
    indices = sorted(set(samples))
    select = "+".join(f"eq(n,{i})" for i in indices)
    vf = f"select='{select}',scale=192:108:force_original_aspect_ratio=increase,crop=192:108"
    try:
        stream = subprocess.run([
            "ffmpeg", "-nostdin", "-loglevel", "error", "-threads", "2", "-protocol_whitelist", "file,pipe",
            "-f", "mov", "-i", str(video), "-an", "-filter_threads", "1", "-vf", vf, "-fps_mode", "vfr",
            "-frames:v", str(len(indices)), "-c:v", "mjpeg", "-q:v", "4", "-f", "image2pipe", "pipe:1",
        ], capture_output=True, check=True, timeout=15).stdout
    except (OSError, subprocess.SubprocessError):
        return
    frames = stream.split(b"\xff\xd9")[:-1]
    if len(frames) != len(indices):
        return
    thumbs = {i: base64.b64encode(frame + b"\xff\xd9").decode("ascii") for i, frame in zip(indices, frames)}
    for shot, frame in zip(shots, samples):
        shot["thumb"] = thumbs[frame]


def _checks(m3: Path, plan: dict, qc: dict, starts: dict[str, float]) -> list[dict]:
    checks = []
    metrics = qc.get("metrics") or {}
    for item in qc.get("issues") or []:
        code = item.get("code")
        times = {"QC002": "black_starts", "QC003": "freeze_starts", "QC006": "silence_starts"}.get(code)
        checks.append({"label": _QC.get(code, "成片检查"), "text": item.get("message"),
                       "times": metrics.get(times) or ([item["at"]] if item.get("at") is not None else [])})

    def add(label, lid, text):
        checks.append({"label": f"{label} · {lid}" if lid else label, "text": text,
                       "times": [starts[lid]] if lid in starts else []})

    review = _load(m3 / "review.json", {})
    if review.get("status") and review["status"] != "done":
        add("自动审片尚未完成", None, review.get("summary") or "请核对最终预览，再提交反馈。")
    for gap in _load(m3 / "visual_gaps.json", []):
        detail = " · ".join(str(x) for x in (gap.get("viewer_task"), gap.get("reason")) if x)
        length = gap.get("needed_seconds")
        add("画面缺口", gap.get("id"), f"{detail}（需 {length} 秒）" if length else detail)
    for lid in plan.get("unvoiced") or []:
        add("旁白缺口", lid, "计划中的旁白未录入。")
    for message in _load(m3 / "sound_warnings.json", []):
        lid = str(message).partition(":")[0]
        add("声音提示", lid if lid in starts else None, str(message))
    for item in plan.get("issues") or []:
        add("分镜提示", item.get("line"), item.get("detail") or item.get("code"))
    return checks


def _data(run: Path) -> dict:
    m3 = run / "m3"
    project = _load(m3 / "animatic.json", {})
    plan = _load(m3 / "plan.json", {})
    qc = _load(m3 / "qc.json", {})
    tl = Timeline.model_validate(project["timeline"]) if project else Timeline()
    assets = project.get("assets") or {}
    lines = {row["id"]: row for row in plan.get("lines") or []}
    shots, sources = [], []
    for _, clip in sorted(tl.video_clips(), key=lambda row: row[1].tl_start):
        lid = clip.id.removeprefix("c_")
        line = lines.get(lid) or {}
        asset = assets.get(clip.asset_id) or {}
        source = _source(asset, clip.asset_id or lid)
        kind = _GENERATORS.get(asset.get("generator")) or _KINDS.get(clip.kind, "画面")
        heading = line.get("viewer_task") or line.get("caption") or line.get("narration") or source
        start = ticks_to_sec(clip.tl_start)
        inserts = [{"at": ticks_to_sec(clip.tl_start + c.offset),
                    "end": ticks_to_sec(clip.tl_start + c.offset + c.duration),
                    "source": c.source.removeprefix("c_"), "reason": c.reason}
                   for c in sorted(clip.cutaways, key=lambda c: c.offset)]
        shots.append({"id": lid, "at": start, "end": ticks_to_sec(clip.tl_start + clip.tl_dur),
                      "title": heading, "kind": kind, "inserts": inserts})
        sources.append({"label": f"{lid} · {kind}", "text": source, "at": start})
    for _, clip in tl.audio_clips():
        asset = assets.get(clip.asset_id) or {}
        sources.append({"label": _KINDS.get(clip.kind, "声音"), "text": _source(asset, clip.asset_id or clip.id),
                        "at": ticks_to_sec(clip.tl_start)})
    credits = m3 / "credits.txt"
    if not sources and credits.is_file():
        sources = [{"label": "署名", "text": s} for s in credits.read_text(encoding="utf-8").splitlines() if s]
    captions = [{"at": ticks_to_sec(c.start), "end": ticks_to_sec(c.end), "text": c.text}
                for c in sorted(tl.captions.cues, key=lambda c: c.start)] if tl.captions.enabled else []
    questions = []
    for q in _load(m3 / "review_questions.json", []):
        if q.get("status", "open") != "open":
            continue
        refs = [s[5:] for s in [q.get("subject", ""), *(q.get("affects") or [])] if s.startswith("line:")]
        options = [{k: opt.get(k) for k in ("id", "label", "detail")} for opt in q.get("options") or []]
        questions.append({"id": q["id"], "text": q["text"], "why": q.get("why"), "options": options,
                          "default": q.get("default"), "delegate": q.get("allow_delegate", True),
                          "lines": list(dict.fromkeys(refs))})
    metrics = qc.get("metrics") or {}
    fps = tl.format.fps.num / tl.format.fps.den
    video = m3 / "animatic.mp4"
    # Include the edit and its question set. Reopening a new revision must not submit old notes.
    signature = [str(run.resolve()), tl.model_dump(), questions, video.stat().st_mtime_ns if video.is_file() else 0]
    key = hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest()[:24]
    _thumbnails(video, shots, fps)
    return {"title": plan.get("title") or run.name, "key": key, "version": tl.version, "fps": fps,
            "duration": ticks_to_sec(tl.duration_ticks or tl.compute_duration()), "hasVideo": video.is_file(),
            "width": metrics.get("width") or tl.format.width, "height": metrics.get("height") or tl.format.height,
            "shots": shots, "captions": captions, "questions": questions, "sources": sources,
            "qc": qc.get("status"), "lufs": metrics.get("loudness_lufs"),
            "checks": _checks(m3, plan, qc, {s["id"]: s["at"] for s in shots})}


def build_review_page(run: Path) -> Path:
    """Write a self-contained page beside animatic.mp4. No JSON requests at playback."""
    run = Path(run).resolve()
    target = run / "m3" / "index.html"
    if not target.parent.is_dir():
        raise FileNotFoundError(target.parent)
    data = json.dumps(_data(run), ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    # HTML's script end-tag rules apply even to type=application/json.
    data = data.replace("&", r"\u0026").replace("<", r"\u003c").replace(">", r"\u003e")
    digest = base64.b64encode(hashlib.sha256(_SCRIPT.encode()).digest()).decode()
    html = _HTML.replace("__DIGEST__", digest).replace("__SCRIPT__", _SCRIPT).replace("__DATA__", data)
    with tempfile.NamedTemporaryFile("w", dir=target.parent, encoding="utf-8", delete=False) as fp:
        fp.write(html)
    Path(fp.name).replace(target)
    return target


_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="color-scheme" content="light">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none'; form-action 'none'; media-src 'self' file:; img-src data:; style-src 'unsafe-inline'; script-src 'sha256-__DIGEST__'">
<title>openDEO · 审片</title>
<style>
:root{color-scheme:light;--bg:#f5f5f7;--card:white;--line:#e8e8ed;--soft:#6e6e73;--text:#1d1d1f;--accent:#0071e3;--tint:#e8f3ff;--warn:#9b5514;--mono:ui-monospace,"SFMono-Regular",Consolas,monospace;--float:0 3px 16px #17193206,0 1px 3px #17193207}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.55 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;-webkit-font-smoothing:antialiased}
h1,h2,p{margin:0}button,textarea,input,select{font:inherit;color:inherit}
button{cursor:pointer;background:transparent;border:0;padding:0;transition:background .16s,color .16s}
button:disabled{opacity:.48;cursor:default}button:not(:disabled):hover{color:var(--accent)}:focus-visible{outline:3px solid #b6e2ff;outline-offset:2px}
textarea{resize:vertical;background:none;min-width:0;border:0;line-height:1.6;padding:8px}
textarea::placeholder{color:#7d7e8f}textarea:focus{outline:none}
[hidden]{display:none!important}svg{width:18px;height:18px;flex:none;vertical-align:middle;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round;fill:none}
.muted,small{color:var(--soft);font-size:13px}.mono,time{font-variant-numeric:tabular-nums;letter-spacing:.01em}
.row{display:flex;align-items:center;gap:12px}.grow{flex:1;min-width:0}.ellipsis{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
header{background:var(--card);border-bottom:1px solid var(--line)}
header>div,main{max-width:1560px;margin:auto;padding-inline:clamp(20px,4vw,60px)}
header>div{min-height:76px}.brand{gap:9px;font-size:21px;letter-spacing:-.85px;font-weight:720}
.slash{width:1px;height:19px;background:var(--line);margin:0 9px}
h1{font-size:16px;font-weight:570}.version{font-size:13px;color:var(--soft)}.review-label{color:var(--soft);font-weight:500}
.action{background:#f5f5f7;display:inline-flex;align-items:center;justify-content:center;gap:7px;min-height:39px;padding:0 16px;border-radius:12px;font-size:14px;font-weight:550;white-space:nowrap}
.primary,.primary:not(:disabled):hover{background:var(--accent);color:white}.primary:not(:disabled):hover{background:#0077ed}
main{display:grid;grid-template-columns:minmax(0,1fr) clamp(348px,29vw,450px);column-gap:clamp(18px,2vw,32px);align-items:start;padding-block:clamp(18px,2vw,32px) 44px}
.stage,.composer,aside{background:var(--card);box-shadow:var(--float);border:1px solid var(--line);border-radius:20px;overflow:hidden}
.screen{width:100%;display:grid;position:relative;place-items:center;isolation:isolate;overflow:hidden;background:#0d0e13;aspect-ratio:16/9;max-height:calc(100dvh - 338px);min-height:250px}
.screen.tall{height:clamp(350px,calc(100dvh - 338px),900px);aspect-ratio:auto}
.screen>*{position:absolute;inset:0;width:100%;height:100%}
#halo{background-size:cover;background-position:center;filter:blur(50px);opacity:.24;transform:scale(1.16);z-index:-1}
video{display:block;object-fit:contain}
#play{inset:0;margin:auto;width:clamp(48px,5vw,64px);height:clamp(48px,5vw,64px);border-radius:50%;background:#20202d80;color:white;display:grid;place-items:center;backdrop-filter:blur(14px);border:1px solid #ffffff70}
#play:hover{color:white;background:#0071e3dd}#play svg{width:44%;height:44%;margin-left:5%;fill:currentColor}
#missing{place-content:center;display:grid;padding:24px;text-align:center;color:#bcbdc7}
.transport{padding:16px 20px 10px}
#segments{position:relative;display:block;height:9px;background:#e8e8ed;border-radius:4px;margin-bottom:9px}
.segment{position:absolute;height:100%;top:0;background:#d2d2d7;border-inline:1px solid white;border-radius:4px}
.segment::before{content:"";position:absolute;inset:-6px 0}
.segment.played{background:#b6e2ff}.segment.active,.segment:hover{background:var(--accent)}
#cursor{z-index:1;position:absolute;top:-4px;height:17px;width:2px;background:#20202f;pointer-events:none;border-radius:2px}
.transport .mono{font-size:13px;font-weight:520;white-space:nowrap}.current{font-size:13px;color:var(--soft);margin-left:5px}
.icon{display:inline-grid;place-items:center;height:34px;width:34px;border-radius:50%;color:#4a4a5a;flex:none}.icon:hover{background:#f5f5f7}
#prev{margin-right:-8px}.transport select{border:0;background:none;padding:6px;cursor:pointer;font-size:13px}
.composer{margin-top:16px;padding:8px 16px 14px;transition:border-color .16s}
.composer:focus-within,.field:focus-within{border-color:#b6e2ff;box-shadow:0 0 0 3px #0071e310}
.scope{padding:3px;background:#f5f5f7;border-radius:11px;gap:0;flex:none}
.scope button,.chip{border-radius:8px;color:#6e6e73;font-size:13px;padding:5px 10px;font-weight:500}
.scope [aria-pressed=true]{background:#fff;box-shadow:0 1px 4px #16163c18;color:var(--accent)}
.chip{color:#0071e3;background:var(--tint)}.scope svg{width:15px;margin-right:6px}
#note{width:100%;display:block;padding:8px 2px 4px;font-size:15px;min-height:60px}
#add{min-height:35px;padding:0 13px;background:var(--tint);color:#0071e3}#add:not(:disabled):hover{background:#e8f3ff}
#history .entry{display:flex;gap:12px;padding:15px 4px;align-items:baseline;border-bottom:1px solid var(--line)}
.entry p,.detail,.prompt,.answer,.feedback{white-space:pre-wrap;overflow-wrap:anywhere}.entry p{flex:1}
.entry button{flex:none}.entry .remove{font-size:13px;color:var(--soft)}
#history h2{margin:22px 0 0;font-size:16px}
aside{grid-column:2;grid-row:1/span 2;min-width:0;position:sticky;top:16px}
.tabs{display:flex;justify-content:space-around;align-items:center;padding-inline:9px;border-bottom:1px solid var(--line)}
.tabs button{color:#6e6e73;height:57px;padding:0 5px;position:relative;font-size:14px;white-space:nowrap}
.tabs button[aria-pressed=true]{color:var(--accent);font-weight:600}
.tabs button[aria-pressed=true]::after{content:"";height:3px;background:var(--accent);position:absolute;bottom:-1px;left:5px;right:5px;border-radius:3px}
.tabs span{font-size:12px;margin-left:4px;font-variant-numeric:tabular-nums}.warn{color:var(--warn)}
#pending.warn{background:#ffeed7;color:#8d4904;display:inline-block;padding-inline:5px;border-radius:6px}
#panels{height:clamp(350px,calc(100dvh - 245px),870px);overflow-y:auto;scrollbar-width:thin;scrollbar-color:#d2d2d7 transparent}
.panel{padding:10px}.pick{width:100%;display:flex;align-items:center;gap:13px;text-align:left;border-radius:13px;padding:11px 10px;margin:2px 0}
.pick:hover{background:var(--bg)}.pick.active{background:var(--tint);color:#0071e3}
.thumb{width:90px;aspect-ratio:16/9;flex:none;position:relative;border-radius:8px;overflow:hidden;background:#e8e8ed;display:grid;place-items:center}
.thumb img{position:absolute;inset:0;object-fit:cover;width:100%;height:100%}.thumb small{position:absolute;bottom:3px;left:4px;font:10px var(--mono);background:#080909bc;color:white;padding:2px 4px;border-radius:4px}
.title{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden;overflow-wrap:anywhere;line-height:1.5;font-weight:510}
.pick .sub{display:flex;flex-wrap:wrap;align-items:center;gap:2px 10px;color:var(--soft);font-size:12px;margin-top:5px}.pick.active .sub,.active time{color:var(--accent)}
.cue{align-items:baseline;padding-block:14px}.cue time{font-size:12px;white-space:nowrap;color:var(--accent)}.cue .title{-webkit-line-clamp:unset}
.insert{padding:6px 10px 10px 24px;width:100%;text-align:left;color:var(--soft);font-size:12px;overflow-wrap:anywhere}
.foot{border-top:1px solid var(--line);display:flex;align-items:center;padding:13px 20px;gap:10px;justify-content:space-between;color:var(--soft);font-size:13px}
#qcFlag:before{content:"";display:inline-block;width:7px;height:7px;border-radius:50%;margin-right:7px;background:#e0994d}#qcFlag.ok:before{background:#29a477}
.empty{padding:65px 18px;text-align:center;color:var(--soft)}
.block{padding:16px 12px;border-bottom:1px solid var(--line)}.block:last-child{border:0}
.prompt{font-size:16px;margin:9px 0 5px;font-weight:580}.detail{color:var(--soft);font-size:13px;margin-top:5px}
.lineRef{display:flex;align-items:center;gap:6px;flex-wrap:wrap}.lineRef .chip{padding-block:5px;margin-top:9px}
.choice{border:1px solid var(--line);border-radius:12px;padding:11px 12px;display:flex;align-items:baseline;gap:10px;margin-top:10px;cursor:pointer}
.choice:hover{border-color:#b6e2ff}.choice:has(:checked){background:var(--tint);border-color:#b6e2ff}.choice input{margin:0;accent-color:var(--accent);flex:none}
.choice small{display:block;margin-top:3px}.field{width:100%;background:var(--bg);border:1px solid var(--line);border-radius:12px;padding:10px 12px;margin-top:10px}
.technical{padding:0 12px 10px}.check-title{padding:14px 12px 8px;font-size:15px;color:var(--text);font-weight:600}
#notice{position:fixed;bottom:28px;left:50%;transform:translateX(-50%);background:#1d1d1f;color:white;font-size:14px;padding:11px 19px;box-shadow:0 8px 32px #13153018;border-radius:14px;z-index:5;pointer-events:none;text-align:center;width:max-content;max-width:90vw}
@media(max-width:1040px){.hint,#status{display:none}main{grid-template-columns:minmax(0,1fr) 322px}.pick{gap:10px;padding-inline:9px}.thumb{width:78px}.current{display:none}}
@media(max-width:745px){
header>div,main,.embedded main,.embedded header>div{padding-inline:14px}header>div{min-height:62px;gap:8px!important}.brand{font-size:17px}.slash,.version,.review-label{display:none}h1{font-size:15px}
.action{padding:0 11px;font-size:13px;min-height:36px}.action svg{width:16px}
main{display:flex;flex-direction:column;gap:14px;padding-top:14px}main>*{width:100%}
.screen,.embedded .screen{min-height:0;max-height:48dvh}.screen.tall{height:min(48dvh,440px)}
.stage,.composer,aside{border-radius:16px}.transport{padding:13px 12px 7px}.transport .mono{font-size:12px}#segments{height:8px;margin-bottom:5px}
.transport .row{gap:7px}.composer{margin-top:12px;padding:6px 12px 10px}#note{font-size:16px;padding-top:8px;min-height:46px}
aside{position:static}#panels,.embedded #panels{height:clamp(285px,48dvh,540px)}
.tabs button{height:49px}.thumb{width:84px}#history:empty{display:none}.field{font-size:16px}
}
@media(max-width:410px){.action svg,.duration-label{display:none}.action{padding-inline:10px}.transport{padding-inline:10px}.tabs button{font-size:13px}.tabs span{margin-left:3px}.scope button{padding-inline:7px}#add{padding-inline:10px}.foot{padding-inline:14px}.composer .row{gap:4px}}
@media(max-width:350px){.panel{padding:6px}.tabs{padding:0}.tabs button{font-size:12px}.scope svg,.transport .muted{display:none}.pick .sub{gap:5px}}
@media(min-width:746px) and (max-width:860px){
main{grid-template-columns:minmax(0,1fr) 300px;column-gap:12px;padding-inline:12px}
.embedded main,.embedded header>div{padding-inline:12px}.transport{padding-inline:12px}
.tabs button{font-size:13px}.tabs{padding-inline:3px}
.screen{min-height:0}.screen.tall{height:clamp(300px,calc(100dvh - 338px),525px)}
}
.embedded body{background:white}
.embedded header,.embedded .foot,.embedded .current,.embedded .hint{display:none}
.embedded main{display:grid;grid-template-columns:minmax(0,1fr);gap:0;padding:0;width:100%;max-width:none}
.embedded :is(.stage,.composer,aside){border:0;box-shadow:none;border-radius:0}
.embedded #viewer{display:grid;grid-template-rows:minmax(0,1fr) auto;min-width:0;height:100dvh}
.embedded .screen{height:100%;max-height:none;min-height:0;aspect-ratio:auto}
.embedded .transport{padding:10px 6px 4px;position:sticky;top:0;background:white;z-index:2}
.embedded .transport .row{gap:5px}
.embedded .transport .mono{font-size:12px;color:#444446}
.embedded .transport .icon{height:30px}
.embedded #segments{height:6px;margin-bottom:6px}
.embedded #cursor{height:14px}
#workbar,.embedded .tabs{display:flex;align-items:center;gap:5px;border:0;flex-wrap:wrap;padding:0;justify-content:flex-start}
#workbar{padding:11px 16px;justify-content:space-between}
#workbar .tabs{flex:1 1 auto}
#workbar #write{margin-left:auto}
#workbar .tabs button{height:34px;padding:0 12px;border-radius:18px;color:#505053;font-size:14px;font-weight:500}
#workbar .tabs button:is(:hover,[aria-pressed=true]){color:var(--accent);background:var(--tint)}
#workbar .tabs button[aria-pressed=true]::after{content:none}
#workbar .tabs :is(span:empty){display:none}
#workbar .tabs #write.hasNote:after{content:"";display:inline-block;background:var(--accent);width:6px;height:6px;border-radius:50%;margin:0 0 2px 5px;position:static}
#workbar .action,#noteActions .action{min-height:34px;border-radius:18px;padding-inline:15px;font-size:13px}
#toolTitle{padding:12px 12px 6px 20px;font-size:16px}
.embedded aside{position:static;border-left:1px solid var(--line);padding:0}
.embedded #panels{height:calc(100dvh - 52px)}
.embedded .panel{padding:0 10px 14px}
.embedded .composer{margin:8px 4px 0;padding:0 6px;overflow:visible}
.embedded .composer:focus-within{box-shadow:none}
.embedded #note{padding:11px 12px;border-radius:12px;background:var(--bg);border:1px solid var(--line);font-size:14px;margin-bottom:12px;min-height:90px}
.embedded #note:focus-visible{border-color:#2784df;box-shadow:0 0 0 3px #007aff15}
.embedded .composer .row{gap:4px}.embedded .scope button{padding:5px 7px}
.embedded #add{padding:0 8px;font-size:13px}.embedded #add svg{display:none}
#noteActions{border-top:1px solid var(--line);padding-top:16px;margin-top:18px;justify-content:space-between}
#noteActions #status{display:inline;font-size:12px}
.embedded #history{padding:0 8px}.embedded #history .entry{flex-wrap:wrap;gap:6px 12px}
.embedded .entry p{flex:auto;width:100%;order:2}
.embedded .entry button:first-child,.embedded .entry span{margin-right:auto}
.embedded #history h2{font-size:14px}
.embedded .block{padding:12px 10px}.embedded .prompt{font-size:15px}
.embedded .thumb{width:84px}
.embedded .pick{padding:10px;gap:11px}
#checks details{margin:10px 11px;border-top:1px solid var(--line);padding:12px 0}
#checks summary{font-size:14px;font-weight:540;cursor:pointer}
#checks details .technical{padding:9px 0}
#checks .block details{margin:6px 0 0;padding:0;border:0}
#checks .block details summary{font-size:13px;color:var(--accent)}
@media(min-width:760px){
.embedded.expanded main{grid-template-columns:minmax(0,1fr) clamp(298px,31vw,352px)}
.embedded aside{grid-column:2;grid-row:1}
.embedded.expanded .tabs{gap:0}
.embedded.expanded #workbar .tabs button{font-size:13px;padding-inline:8px}
}
@media(max-width:759px){
.embedded aside{grid-column:1;grid-row:2;border-left:0;border-top:1px solid var(--line)}
.embedded #panels{height:auto;max-height:max(250px,60dvh)}
.embedded.expanded #viewer{height:auto}
.embedded.expanded .screen{height:min(52dvh,56.25vw)}
.embedded.expanded .screen.tall{height:44dvh}
.embedded #note{font-size:16px}
.embedded .tabs{gap:0}
#workbar {padding:11px 8px}
#workbar .tabs button{font-size:13px;padding:0 8px}
#workbar .action{margin-left:auto}
}
@media(max-width:350px){
#workbar .tabs button{font-size:12px;padding-inline:6px}
}
</style></head>
<body>
<header><div class="row">
<div class="brand">openDEO</div>
<span class="slash"></span><span class="review-label muted">审片</span>
<h1 id="film" class="grow ellipsis"></h1>
<small id="status" role="status">本机草稿</small>
<button id="export" class="action primary" disabled><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4"/></svg>导出反馈</button>
<button id="submit" class="action primary" disabled hidden>提交反馈</button>
</div></header>
<main>
<section id="viewer" aria-label="视频与批注">
<div class="stage">
<div class="screen" id="screen"><div id="halo"></div><video id="player" controls playsinline preload="metadata" aria-label="审片视频"></video>
<button id="play" aria-label="播放预览" hidden><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 4q0-2 2-1l14 8q2 1 0 2L7 21q-2 1-2-1z"/></svg></button>
<div id="missing" hidden>暂时无法播放，请检查同目录的 animatic.mp4</div></div>
<div class="transport">
<div id="segments" aria-label="镜头时间线"><span id="cursor"></span></div>
<div class="row">
<span class="mono"><span id="position">00:00.00</span><span class="muted"> / <span id="duration"></span></span></span>
<span id="current" class="current grow ellipsis"></span>
<span class="grow"></span>
<select id="rate" aria-label="播放速度"><option value=".5">0.5×</option><option selected value="1">1.0×</option><option value="1.25">1.25×</option><option value="1.5">1.5×</option><option value="2">2.0×</option></select>
<button id="prev" class="icon" title="上一镜" aria-label="上一镜"><svg viewBox="0 0 24 24"><path d="M5 5v14M19 5 9 12l10 7z"/></svg></button>
<button id="next" class="icon" title="下一镜" aria-label="下一镜"><svg viewBox="0 0 24 24"><path d="M19 5v14M5 5l10 7-10 7z"/></svg></button>
</div></div>
</div>
<div id="workbar" hidden></div>
<div class="composer" id="composer">
<textarea id="note" rows="2" aria-label="反馈内容" placeholder="想改哪里？输入时视频会暂停。"></textarea>
<div class="row"><div class="row scope">
<button id="timed" aria-pressed="true"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l4 2"/></svg><time id="stamp"></time></button>
<button id="general" aria-pressed="false">整片</button></div>
<small id="hint" class="hint grow">针对当前画面</small>
<span class="grow"></span><button id="add" class="action" disabled><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>添加反馈</button>
</div>
<div id="noteActions" class="row" hidden></div></div>
</section>
<aside id="tools" aria-label="审片工具">
<div id="toolTitle" class="row" hidden><strong class="grow" id="toolName"></strong>
<button class="icon" id="closePanel" aria-label="收起面板"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M6 18 18 6"/></svg></button></div>
<nav id="tabs" class="tabs" aria-label="审片面板">
<button aria-pressed="true" data-panel="shots">镜头<span id="shotCount"></span></button>
<button aria-pressed="false" data-panel="captions">字幕<span id="captionCount"></span></button>
<button aria-pressed="false" data-panel="questions">待确认<span id="pending"></span></button>
<button aria-pressed="false" data-panel="checks">检查<span id="checkCount"></span></button>
<button aria-pressed="false" data-panel="notes" id="write" hidden>写反馈</button>
</nav>
<div id="panels"><div id="shots" class="panel"></div><div id="captions" class="panel" hidden></div>
<div id="questions" class="panel" hidden></div><div id="checks" class="panel" hidden></div>
<div id="notes" class="panel" hidden></div></div>
<div class="foot"><button id="qcFlag"></button><span id="format" class="mono"></span></div>
</aside>
<section id="history" aria-label="已添加反馈"></section>
</main>
<div id="notice" role="status" hidden></div>
<script type="application/json" id="review-data">__DATA__</script>
<script>__SCRIPT__</script>
</body></html>"""


_SCRIPT = r"""
'use strict';
(() => {
const $ = id => document.getElementById(id);
const data = JSON.parse($('review-data').textContent);
const video = $('player'), note = $('note'), panel = $('panels');
const draftSuffix = ':review:' + data.key;
const key = 'opendeo' + draftSuffix;
const shots = data.shots, byLine = new Map(shots.map(s => [s.id, s]));
const fmt = n => String(n).padStart(2, '0');
function clock(seconds) {
  const t = Math.round(seconds * 100);
  return (t >= 360000 ? fmt(Math.floor(t/360000)) + ':' : '') +
    fmt(Math.floor(t/6000)%60) + ':' + fmt(Math.floor(t/100)%60) + '.' + fmt(t%100);
}
function make(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text != null) el.textContent = text;
  return el;
}
function button(text, action, css='chip') {
  const b = make('button', css, text);
  b.addEventListener('click', action);
  return b;
}
function tell(text) {
  $('notice').textContent = text;
  $('notice').hidden = false;
  clearTimeout(tell.timer);
  tell.timer = setTimeout(() => $('notice').hidden = true, 2800);
}
let embedded = false;
try { embedded = parent !== window && location.origin !== 'null' && parent.location.origin === location.origin; } catch {}
const canSubmit = embedded && new URLSearchParams(location.search).get('local') !== '1';
if (embedded) {
  document.documentElement.classList.add('embedded');
  $('workbar').hidden = $('write').hidden = $('noteActions').hidden = $('toolTitle').hidden = false;
  $('workbar').append($('tabs'),$('submit'));
  $('shots').prepend(document.querySelector('.transport'));
  $('noteActions').append($('status'), $('export'));
  $('notes').append($('composer'),$('history'));
  $('tools').hidden = true;
  if (canSubmit) $('export').classList.remove('primary');
  else {
    $('write').textContent = '做笔记';
    $('export').textContent = '导出笔记';
    $('add').textContent = '记下';
    note.setAttribute('aria-label','笔记');
    note.placeholder = '在这个画面记点什么…';
  }
  for (const b of document.querySelectorAll('[data-panel]')) b.setAttribute('aria-pressed','false');
  if (!data.questions.length) document.querySelector('[data-panel=questions]').hidden = true;
  if (!data.captions.length) document.querySelector('[data-panel=captions]').hidden = true;
}
document.title = data.title + ' · openDEO 审片';
$('film').textContent = data.title;
$('film').title = data.title;
$('duration').textContent = clock(data.duration);
if (!embedded) {
  $('shotCount').textContent = shots.length || '';
  $('captionCount').textContent = data.captions.length || '';
}
$('checkCount').textContent = data.checks.length || '';
if (data.checks.length) $('checkCount').className = 'warn';
if (data.height > data.width) $('screen').classList.add('tall');
if (shots[0]?.thumb) $('halo').style.backgroundImage = 'url(data:image/jpeg;base64,'+ shots[0].thumb + ')';
let position = 0, active = -1, cue = -1, marker = null, whole = !data.hasVideo, ready = false;
let answers = Object.create(null), comments = [];
const bars = [], rows = [], cues = [];
function showTab(id) {
  for (const b of document.querySelectorAll('[data-panel]')) {
    $(b.dataset.panel).hidden = b.dataset.panel !== id;
    b.setAttribute('aria-pressed', b.dataset.panel === id);
    if (b.dataset.panel === id) $('toolName').textContent = b.firstChild.textContent;
  }
  if (embedded) {
    $('tools').hidden = !id;
    document.documentElement.classList.toggle('expanded', !!id);
  }
  panel.scrollTop = 0;
  reveal(id === 'shots' ? rows[active] : id === 'captions' ? cues[cue] : null);
}
for (const b of document.querySelectorAll('[data-panel]')) b.onclick = event => {
  const collapse = embedded && event.isTrusted && b.getAttribute('aria-pressed') === 'true';
  showTab(collapse ? null : b.dataset.panel);
};
$('closePanel').onclick = () => {
  document.querySelector('[data-panel][aria-pressed=true]')?.focus();
  showTab(null);
};
document.addEventListener('keydown', event => {
  if (embedded && event.key === 'Escape' && !event.isComposing && !$('tools').hidden && !document.fullscreenElement)
    $('closePanel').click();
});
function reveal(el) {
  if (!el || el.closest('[hidden]')) return;
  const r = el.getBoundingClientRect(), p = panel.getBoundingClientRect();
  const top = p.top + (embedded && el.parentNode === $('shots') ? $('shots').firstElementChild.offsetHeight : 0);
  if (r.top < top || r.bottom > p.bottom) panel.scrollTop += r.top - top - (p.bottom-top) * .3;
}
function stamp() {
  $('stamp').textContent = clock(marker ?? position);
  $('timed').setAttribute('aria-pressed', !whole);
  $('general').setAttribute('aria-pressed', whole);
  $('hint').textContent = whole ? '针对整部片子' : marker == null ? '针对当前画面' : '点左边的时间可重新定位';
}
function sync(t) {
  position = t;
  $('position').textContent = clock(t);
  $('cursor').style.left = Math.min(100, 100*t/(data.duration || 1)) + '%';
  stamp();
  const index = shots.findIndex(s => s.at <= t && s.end > t);
  if (active !== index) {
    active = index;
    rows.forEach((row,i) => {
      row.classList.toggle('active', i === active);
      bars[i].classList.toggle('active', i === active);
      bars[i].classList.toggle('played', shots[i].end <= t);
    });
    $('current').textContent = index === -1 ? '' : '第 ' + (index+1) + ' 镜';
    reveal(rows[active]);
  }
  const c = data.captions.findIndex(s => s.at <= t && s.end > t);
  if (cue !== c) {
    cue = c;
    cues.forEach((row,i) => row.classList.toggle('active', i === c));
    reveal(cues[cue]);
  }
  $('prev').disabled = !shots.some(s => s.at < t - .01);
  $('next').disabled = !shots.some(s => s.at > t + .01);
}
function seek(t) {
  if (!Number.isFinite(t)) return;
  $('play').hidden = true;
  video.pause();
  if (ready) video.currentTime = t;
  sync(t);
  if (matchMedia('(max-width:745px)').matches && $('screen').getBoundingClientRect().top < -40)
    $('screen').scrollIntoView({block:'start'});
}
function seekButton(t,label) { return button(label || clock(t), () => seek(t), 'chip mono'); }
$('prev').onclick = () => seek(shots[active-1]?.at ?? shots.filter(s => s.at < position-.01).at(-1)?.at ?? 0);
$('next').onclick = () => seek(shots.find(s => s.at > position+.01)?.at);
$('rate').onchange = () => video.playbackRate = Number($('rate').value);
function displayName(text) {
  // Capture the prefix so this portable script also parses on older WebKit.
  return String(text || '').replace(/(^|[^a-zA-Z0-9_])(?:c_)?([al]\d+)(?![a-zA-Z0-9_]|\.[a-zA-Z0-9])/g, (_, prefix, id) => {
    if (id[0] === 'a') return prefix + '素材 ' + id.slice(1);
    const shot = byLine.get(id);
    return prefix + (shot ? '第 ' + (shots.indexOf(shot) + 1) + ' 镜' : '相关画面');
  });
}
function pick(parent, item, index) {
  const b = button('', () => seek(item.at), 'pick');
  b.title = clock(item.at) + '  ' + (displayName(item.title) || item.text);
  if (parent === $('shots')) {
    const thumb = make('span','thumb');
    if (item.thumb) {
      const img = make('img');
      img.alt = '';
      img.src = 'data:image/jpeg;base64,' + item.thumb;
      thumb.append(img);
    }
    thumb.append(make('small','',fmt(index+1)));
    const info = make('span','grow'), sub = make('span','sub');
    sub.append(make('time','',clock(item.at)), make('span','',item.kind));
    info.append(make('span','title',displayName(item.title)), sub);
    b.append(thumb, info);
  } else {
    b.classList.add('cue');
    b.append(make('time','',clock(item.at)), make('span','title',item.text));
  }
  parent.append(b);
  return b;
}
shots.forEach((s,i) => {
  const b = button('', () => seek(s.at), 'segment');
  b.title = clock(s.at) + '  ' + displayName(s.title);
  b.setAttribute('aria-label', '跳至镜头 ' + (i+1));
  b.style.left = 100*s.at/data.duration + '%';
  b.style.width = 100*(s.end-s.at)/data.duration + '%';
  $('segments').append(b);
  bars.push(b);
  rows.push(pick($('shots'), s, i));
  for (const cut of s.inserts) {
    const ref = byLine.get(cut.source);
    const label = '↳  ' + clock(cut.at) + '  插入' + (ref ? '第 ' + (shots.indexOf(ref)+1) + ' 镜' : '画面') +
      (cut.reason ? ' · ' + displayName(cut.reason) : '');
    $('shots').append(button(label, () => seek(cut.at), 'insert'));
  }
});
data.captions.forEach((c,i) => cues.push(pick($('captions'), c, i)));
if (!shots.length) $('shots').append(make('p','empty','还没有可定位的镜头'));
if (!cues.length) $('captions').append(make('p','empty','本版没有启用的字幕'));
video.onloadedmetadata = () => {
  ready = true;
  if (position) video.currentTime = position;
  if (Number.isFinite(video.duration)) $('duration').textContent = clock(video.duration);
};
video.ontimeupdate = () => { if (ready) sync(video.currentTime); };
video.onseeked = () => sync(video.currentTime);
video.onerror = () => { $('missing').hidden = false; video.hidden = true; $('play').hidden = true; };
$('play').onclick = () => video.play().catch(() => tell('无法播放，请检查预览文件'));
video.onplay = video.onseeking = () => { $('play').hidden = true; };
if (data.hasVideo) { $('play').hidden = false; video.src = 'animatic.mp4'; }
else video.onerror();

const status = data.qc === 'pass' ? '检查通过' : data.qc === 'warn' ? '有几处提醒' : data.qc === 'fail' ? '还需检查' : '尚未检查';
$('qcFlag').textContent = status;
$('qcFlag').className = data.qc === 'pass' ? 'ok' : 'warn';
$('qcFlag').onclick = () => showTab('checks');
function report(item, times, target=$('checks')) {
  const block = make('div','block'), links = make('div','lineRef');
  block.append(make('b','',displayName(item.label)));
  // Keep attribution, source URLs and original filenames intact.
  const detail = make('p','detail',target === $('checks') ? displayName(item.text) : item.text);
  if (String(item.text || '').length > 96 && target === $('checks')) {
    const more = make('details');
    more.append(make('summary','','查看说明'), detail);
    block.append(more);
  } else block.append(detail);
  for (const t of times) if (Number.isFinite(t)) links.append(seekButton(t));
  if (links.childElementCount) block.append(links);
  target.append(block);
}
$('checks').append(make('h2','check-title',status));
for (const item of data.checks) report(item, item.times);
const format = make('details');
format.append(make('summary','','视频规格'), make('p','detail technical',data.width + ' × ' + data.height +
  '  ·  ' + (+data.fps.toFixed(2)) + ' 帧/秒' + (Number.isFinite(data.lufs) ? '  ·  响度 ' + data.lufs + ' LUFS' : '')));
const sources = make('details');
sources.append(make('summary','','画面与声音来源'));
if (!data.sources.length) sources.append(make('p','empty','未提供来源记录'));
for (const s of data.sources) report(s, [s.at], sources);
$('checks').append(format,sources);

function restore() {
  try {
    let saved = localStorage.getItem(key);
    if (saved === null) {
      // Older viewers used a different prefix. Only accept an unambiguous draft
      // for this exact edit, media revision and question set.
      const previous = Object.keys(localStorage).filter(k => k.endsWith(draftSuffix));
      if (previous.length === 1) saved = localStorage.getItem(previous[0]);
    }
    const draft = JSON.parse(saved);
    if (!draft) return;
    if (Array.isArray(draft.comments)) comments = draft.comments.filter(c => c && typeof c.text === 'string' && c.text.trim());
    for (const q of data.questions) {
      const a = draft.answers?.[q.id];
      if (!a) continue;
      if (a.delegate && q.delegate) answers[q.id] = {delegate:true};
      else if (a.free_text && typeof a.free_text === 'string') answers[q.id] = {free_text:a.free_text};
      else if (q.options.some(o => o.id === a.option_id)) answers[q.id] = {option_id:a.option_id};
    }
    note.value = typeof draft.text === 'string' ? draft.text : '';
    marker = Number.isFinite(draft.marker) ? draft.marker : null;
    whole = draft.whole === true || !data.hasVideo;
    $('status').textContent = '已恢复本机草稿';
  } catch { $('status').textContent = '无法读取草稿'; }
}
function currentNote() {
  const text = note.value.trim();
  if (!text) return null;
  if (whole) return {text};
  const at = marker ?? position;
  const shot = shots.find(s => s.at <= at && s.end > at);
  return shot ? {at, line:shot.id, text} : {at, text};
}
function payload() {
  const draft = currentNote();
  return {answers, comments: draft ? comments.concat(draft) : comments};
}
function refresh(save=true) {
  const answered = Object.keys(answers).length;
  $('pending').textContent = data.questions.length - answered || '';
  $('pending').className = answered < data.questions.length ? 'warn' : '';
  $('format').textContent = data.questions.length ? '已回答 ' + answered + ' / ' + data.questions.length :
    (comments.length ? comments.length + ' 条反馈' : shots.length + ' 个镜头');
  $('add').disabled = !note.value.trim();
  $('export').disabled = $('submit').disabled = !answered && !comments.length && $('add').disabled;
  $('submit').hidden = !canSubmit || $('submit').disabled;
  $('write').classList.toggle('hasNote', !!comments.length || !$('add').disabled);
  stamp();
  if (!save) return;
  try {
    localStorage.setItem(key,JSON.stringify({comments,answers,text:note.value,marker,whole}));
    $('status').textContent = '草稿已存本机';
  } catch {
    $('status').textContent = '无法保存草稿';
    if (!refresh.warned) tell('浏览器未允许保存草稿，请及时导出');
    refresh.warned = true;
  }
}
function renderQuestions() {
  const list = $('questions');
  list.replaceChildren();
  if (!data.questions.length) list.append(make('p','empty','本版没有待确认的问题'));
  data.questions.forEach((q,i) => {
    const block = make('div','block'), head = make('div','row');
    const counter = make('small','grow mono', fmt(i+1) + ' / ' + fmt(data.questions.length));
    head.append(counter, button('清除回答', () => { delete answers[q.id]; renderQuestions(); refresh(); }, 'muted'));
    block.append(head, make('h2','prompt',displayName(q.text)));
    if (q.why) block.append(make('p','detail',displayName(q.why)));
    const refs = make('div','lineRef');
    for (const id of q.lines) if (byLine.has(id)) refs.append(seekButton(byLine.get(id).at,'看第 ' + (shots.indexOf(byLine.get(id))+1) + ' 镜 · ' + clock(byLine.get(id).at)));
    if (refs.childElementCount) block.append(refs);
    const custom = make('textarea','field');
    custom.setAttribute('aria-label', '问题 ' + (i+1) + ' 的自定义回答');
    custom.placeholder = '或写下自己的回答…';
    custom.rows = 2;
    custom.value = answers[q.id]?.free_text || '';
    function choice(label, detail, answer, checked) {
      const row = make('label','choice'), text = make('span','answer',displayName(label));
      const field = make('input');
      field.type = 'radio';
      field.name = 'answer-' + i;
      field.checked = !!checked;
      if (detail) text.append(make('small','',displayName(detail)));
      field.onchange = () => { answers[q.id] = answer; custom.value = ''; refresh(); };
      row.append(field, text);
      block.append(row);
    }
    for (const o of q.options) choice(o.label, o.detail, {option_id:o.id}, answers[q.id]?.option_id === o.id);
    const suggested = q.options.find(o => o.id === q.default);
    if (q.delegate && suggested) choice('由剪辑师决定', '采用建议项「'+suggested.label+'」', {delegate:true}, answers[q.id]?.delegate);
    custom.oninput = () => {
      for (const field of block.querySelectorAll('input')) field.checked = false;
      if (custom.value.trim()) answers[q.id] = {free_text:custom.value.trim()};
      else delete answers[q.id];
      refresh();
    };
    block.append(custom);
    list.append(block);
  });
}
function renderNotes() {
  const history = $('history');
  history.replaceChildren();
  if (comments.length) history.append(make('h2','', (embedded && !canSubmit ? '笔记 ' : '已添加反馈 ') + comments.length));
  comments.forEach((c,i) => {
    const row = make('div','entry');
    row.append(Number.isFinite(c.at) ? seekButton(c.at) : make('span','chip','整片'), make('p','feedback',c.text));
    row.append(button('修改', () => {
      if (note.value.trim()) { tell(embedded && !canSubmit ? '请先保存当前笔记' : '请先添加正在编辑的反馈'); return; }
      whole = !Number.isFinite(c.at);
      if (!whole) seek(c.at);
      marker = whole ? null : c.at;
      note.value = c.text;
      comments.splice(i,1);
      renderNotes(); refresh(); note.focus();
    }, 'remove'));
    row.append(button('删除', () => { comments.splice(i,1); renderNotes(); refresh(); }, 'remove'));
    history.append(row);
  });
}
function pin() {
  video.pause();
  marker = Math.round((ready ? video.currentTime : position) * 1000) / 1000;
  stamp();
}
note.onfocus = () => { video.pause(); if (!whole && marker == null) pin(); };
note.oninput = () => {
  if (!note.value) marker = null;
  else if (!whole && marker == null) pin();
  refresh();
};
note.onblur = () => { if (!note.value) { marker = null; stamp(); } };
$('timed').onclick = () => { whole = false; pin(); refresh(); note.focus(); };
$('general').onclick = () => { whole = true; marker = null; refresh(); note.focus(); };
$('add').onclick = () => {
  const c = currentNote();
  if (!c) return;
  comments.push(c);
  note.value = '';
  marker = null;
  whole = !data.hasVideo;
  renderNotes(); refresh();
  tell(embedded && !canSubmit ? '已记下' : '已添加反馈');
};
note.onkeydown = event => {
  if ((event.ctrlKey || event.metaKey) && event.key === 'Enter' && !event.isComposing) {
    event.preventDefault(); $('add').click();
  }
};
$('export').onclick = () => {
  const blob = new Blob([JSON.stringify(payload(), null, 2)], {type:'application/json'});
  const a = make('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'feedback.json';
  document.body.append(a);
  a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
  tell('已生成 feedback.json');
};
$('submit').onclick = () => {
  if (!canSubmit) return;
  const feedback = payload();
  window.parent.postMessage({type:'va-feedback',feedback:feedback}, location.origin);
  tell('已将反馈交给工作台');
};
restore(); renderQuestions(); renderNotes(); sync(0); refresh(false);
if (!embedded && data.questions.length > Object.keys(answers).length) showTab('questions');
else if (!data.hasVideo || (!shots.length && data.checks.length)) showTab('checks');
})();
"""
