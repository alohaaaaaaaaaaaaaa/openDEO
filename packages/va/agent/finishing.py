"""Compile director choices into deterministic picture and sound cues."""
from __future__ import annotations

import math
import re
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from va.core.brief import Brief
from va.core.models import AssetMeta, Clip, Duck, Timeline, Track
from va.core.time import TICKS, sec_to_ticks, ticks_to_sec
from va.media.ffmpeg import which
from va.media.foley import KINDS, action_sound
from va.media.score import nature_ambience, normalize_arrangement, score_bed


SYNTH_AMBIENCE = (*KINDS, "wind", "water")
_LANDSCAPE, _PORTRAIT, _SQUARE = (1920, 1080), (1080, 1920), (1080, 1080)
_ASPECTS = {
    _LANDSCAPE: ("16:9", "横屏", "横版", "landscape"),
    _PORTRAIT: ("9:16", "竖屏", "竖版", "portrait"),
    _SQUARE: ("1:1", "方形", "方屏", "square"),
}
_ASPECT_TOKEN = re.compile(
    r"(?<!\d)(?<!\d:)(?:16:9|9:16|1:1)(?!\d|:\d)|[横竖][屏版]|(?<!长)方[形屏]|\b(?:landscape|portrait|square)\b")
_ASPECT_NO = re.compile(
    r"不(?:要|用|需要|做|能|是|想|许|接受|采用|支持|允许|可|选)|避免|禁止|禁用|拒绝|(?<!特)别|勿|非(?!常)|\b(?:no|not|avoid)\b")


def frame_size(brief: Brief, direction: dict) -> tuple[int, int]:
    """Locked format choices and exclusions precede any inferred defaults."""
    excluded = set()
    for choice in (_locked(brief, "platform"), _locked(brief, "creative_note"),
                   brief.get("platform"), direction.get("aspect_ratio"), direction.get("platform")):
        text = re.sub(r"\s*[:：]\s*", ":", str(choice or "").lower())
        wanted = []
        for clause in re.split(r"[,，;；。！？\n]|而是|instead", text):
            for token in _ASPECT_TOKEN.finditer(clause):
                size = next(size for size, words in _ASPECTS.items() if token.group() in words)
                before, after = clause[:token.start()], clause[token.end():]
                if _ASPECT_TOKEN.search(before) and re.search(r"(?:改成|改用|改为|换成|只要)\s*$", before):
                    before = ""
                if (_ASPECT_NO.search(before)
                        or re.fullmatch(r"\s*(?:不要|不行|不用|不合适|不可用)\s*", after)):
                    excluded.add(size)
                elif re.search(r"(?:素材|原片|原视频)(?:都|全)?(?:是|为|的)?\s*$", before):
                    continue
                else:
                    wanted.append(size)
        for size in wanted:
            if size not in excluded:
                return size
    return next((size for size in _ASPECTS if size not in excluded), _LANDSCAPE)


def _locked(brief: Brief, key: str) -> str:
    f = brief.fields.get(key)
    if not f or not f.locked or f.value is None:
        return ""
    if isinstance(f.value, dict) and f.value.get("enabled") is False:
        return "off"
    return str(f.value).lower().strip()


_SOURCE = r"(?:现场(?:原|动作|环境|录制的?)?声|同期声|原声|原音|实录声)"
_ONLY_SOURCE = re.compile(
    rf"(?<!不)(?<!不要)(?:只|仅|只能|仅能|必须|限)(?:使用|采用|用|留|保留|要)?"
    rf"(?:真实的?|素材的?|原片的?|视频的?)?{_SOURCE}"
    r"|(?:original|source|location) audio only")
_FOLEY = r"(?:合成拟音|拟音|合成音效|模拟音效|合成声音|合成动作声)"
_NO_FOLEY = re.compile(rf"(?:不(?:允许|要|用|加|能|可|接受|需要)?|严禁|禁止|禁用|避免|拒绝|无需|取消)"
                       rf"(?:使用|添加|做|用|加)?(?:任何|额外的?)?(?:{_FOLEY}|音效)")
_MUTE = re.compile(r"(?:全片|整片|全程|整条片子|成片)(?:保持|完全|都)?(?:静音|无声|不要声音|不加声音)"
                   r"|^(?:静音|完全静音|无声|mute|silent)$", re.M)
_LOCAL_SOUND = re.compile(r"开头|开场|片头|片尾|结尾|中间|[前后]半|这一?[镜段]|[第前后头].{1,5}[镜段秒分]")
_VOICE = r"(?:解说|旁白|配音|口播)"
_NO_VOICE = re.compile(rf"(?:无|不(?:要|用|需要|能)?|别|去掉|没有|禁止|取消|关闭)"
                       rf"(?:添加|加|用|配)?(?:任何|额外的?)?{_VOICE}|no (?:voice|narration)")
_ADD_VOICE = re.compile(rf"(?:加|要|用|配|保留|改为|改成|全程|全片)(?:有|上|一段|一点|少量)?(?:[男女轻]声)?{_VOICE}"
                        rf"|(?:少量|轻){_VOICE}|(?:逐字|按原稿|照稿)(?:朗读|读|念)")


def _voice_option(brief: Brief) -> str:
    field = brief.fields.get("voiceover")
    if not field or not field.locked or field.value is None:
        return ""
    # A sample line is dialogue. Only the switch in a structured option is a decision.
    value = field.value.get("enabled", "") if isinstance(field.value, dict) else field.value
    option = str(value).strip().lower() if value is not None else ""
    if option in ("false", "none", "off", "no", "否", "无", "不要", "关闭"):
        return "无旁白"
    if option in ("true", "on", "yes", "是", "要", "开启", "旁白", "解说", "口播", "配音"):
        return "加旁白"
    return option


def _sound_clauses(value: str) -> list[str]:
    # Strip quoted material before splitting so punctuation inside a line of
    # script cannot turn the next few words into a soundtrack instruction.
    value = re.sub(r'“[^”]*”|「[^」]*」|『[^』]*』|‘[^’]*’|"[^"]*"', "", value)
    value = re.sub(r"((?:原文|原稿|台词|文案|字幕|旁白稿|[读念]出?)\s*[:：])\s*[^，,。；;\s][^\n]*", r"\1", value)
    return [s.strip() for s in re.split(r"[，,。；;\n]", value) if s.strip()]


def _narration_choice(clauses: list[str]) -> str:
    # A request for a spoken passage matters even if other scenes are silent.
    for clause in reversed(clauses):
        if re.search(r"要不要|是否|可有可无|可选|可以加|视情况|[？?]", clause):
            continue
        # Existing recorded speech belongs to the source track. Preserving
        # it never commissions a second reading of the same words.
        clause = re.sub(rf"(?:保留|沿用|用|留下)(?:原有的?|现有的?|录好的?|原片的?|已有的?)?"
                        rf"{_VOICE}(?:的?(?:原声|录音|同期声|音轨|片段))", "", clause)
        if _NO_VOICE.search(clause):
            if not _LOCAL_SOUND.search(clause):
                return "off"
        elif _ADD_VOICE.search(clause):
            return "on"
    return "auto"


@dataclass(frozen=True)
class _SoundIntent:
    mute: bool
    no_music: bool
    narration: str
    original_only: bool
    keep_source: bool
    no_source: bool
    no_ambience: bool
    no_foley: bool
    want_foley: bool

    @property
    def no_voice(self) -> bool:
        return self.narration == "off"


def _sound_intent(brief: Brief) -> _SoundIntent:
    """Read explicit, locked choices. Leave shot-specific notes to the director."""
    mix = _locked(brief, "music")
    # The dedicated choice supersedes the draft. Later answers may revise it.
    choices = [_locked(brief, "creative_note"), mix, _voice_option(brief)]
    replies = brief.fields.get("clarifications")
    if replies and replies.locked and isinstance(replies.value, list):
        choices.extend(row["answer"].lower() for row in replies.value
                       if isinstance(row, dict) and isinstance(row.get("answer"), str))
    clauses = [part for value in choices for part in _sound_clauses(value)]
    text = "\n".join(s for s in clauses if not _LOCAL_SOUND.search(s))
    mute = bool(_MUTE.search(text))
    no_foley = bool(_NO_FOLEY.search(text))
    no_ambience = mute or bool(re.search(r"纯音乐|只要音乐|不要环境声|无环境声", mix))
    want_foley = not (no_foley or no_ambience) and bool(re.search(_FOLEY, text))
    only = bool(_ONLY_SOURCE.search(text))
    fallback = want_foley and bool(re.search(
        rf"(?:允许|可以|可用|可|接受|同意|改用|改成|用|按动作)(?:使用|添加)?{_FOLEY}", text))
    no_source = bool(re.search(rf"(?:不要|不用|去掉|不保留){_SOURCE}", text))
    keep_source = not no_source and (only or bool(re.search(rf"(?:保留|使用|只留|只用){_SOURCE}", mix)))
    no_score_or_voice = mute or only or bool(re.search(rf"(?:只|仅)(?:用|留|保留|要)?{_FOLEY}", text))
    narration = "off" if no_score_or_voice else _narration_choice(clauses)
    no_music = no_score_or_voice or mix in ("false", "none", "off", "否") or bool(re.search(
        r"(?:无|不加|不要|不用|不配|去掉|没有|不需要)(?:任何|背景)?(?:音乐(?!天赋|基础|经验|知识)|配乐|bgm)|不配乐|no music", text))
    return _SoundIntent(mute, no_music, narration, only and not (mute or fallback),
                        keep_source, no_source, no_ambience, no_foley, want_foley)


def narration_mode(brief: Brief) -> str:
    """Return 'on' for requested speech, 'off' for a ban, 'auto' when left to the director."""
    return _sound_intent(brief).narration


def requires_source_audio(brief: Brief) -> bool:
    """A locked recording-only request must never be satisfied with generated sound."""
    return _sound_intent(brief).original_only


def requires_foley(brief: Brief) -> bool:
    """Action sound is the requested soundtrack, not just an optional layer."""
    intent = _sound_intent(brief)
    return intent.want_foley and intent.no_music and intent.no_voice and not intent.original_only


def sound_decisions(plan: dict, brief: Brief) -> None:
    """A clear no takes precedence over the model. Leave ambiguous decisions visible."""
    intent = _sound_intent(brief)
    score = plan.get("music")
    no_music = intent.no_music or (not _locked(brief, "music") and isinstance(score, dict)
                                   and score.get("enabled") is False)
    for line in plan["lines"]:
        sound = line["sound"] = dict(line.get("sound") or {})
        if intent.no_voice:
            line["narration"] = ""
        if no_music:
            sound["music"] = "none"
        amb = sound.get("ambience")
        if intent.no_ambience or (intent.no_source and amb == "source"):
            sound["ambience"] = "none"
        elif intent.keep_source and (intent.original_only or not intent.want_foley or amb not in SYNTH_AMBIENCE):
            if line["visual"].get("type") == "user":
                sound["ambience"] = "source"
            elif amb in SYNTH_AMBIENCE:
                sound["ambience"] = "none"
        elif intent.no_foley and amb in SYNTH_AMBIENCE:
            sound["ambience"] = "none"
        if sound.get("ambience") not in KINDS:
            sound.pop("at_s", None)
    if intent.mute:
        plan["intentional_silence"] = True
    elif intent.original_only or intent.want_foley or intent.keep_source:
        plan["intentional_silence"] = False
    elif no_music and intent.no_voice:
        plan["intentional_silence"] = all(
            line["sound"].get("ambience", "none") == "none" for line in plan["lines"])


@lru_cache(maxsize=256)
def _tts_edges(path: str, duration: int, mtime_ns: int, size: int) -> tuple[int, int] | None:
    """First and last active 10 ms blocks, before the edit adds safety handles."""
    import numpy as np

    pcm = subprocess.run([which("ffmpeg"), "-v", "error", "-i", path, "-vn", "-ac", "1",
                          "-ar", "8000", "-f", "s16le", "-"],
                         check=True, capture_output=True, timeout=30).stdout
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
    if len(samples) < 1600:
        return None
    power = np.mean(samples[:len(samples) // 80 * 80].reshape(-1, 80) ** 2, axis=1)
    # Low thresholds protect softer consonants. Reject ambiguous/silent
    # measurements instead of treating an isolated click as the whole take.
    active = np.flatnonzero(power > max(16., np.percentile(power, 95) * .00025))
    if len(active) < 10:
        return None
    step = TICKS // 100
    start = int(active[0]) * step
    end = min(duration, (int(active[-1]) + 1) * step)
    return (start, end) if start < end else None


def _voice_activity(take: AssetMeta | None) -> tuple[int, int] | None:
    if take and take.generator == "tts":
        try:
            info = Path(take.path).stat()
            return _tts_edges(take.path, take.duration_ticks, info.st_mtime_ns, info.st_size)
        except (OSError, RuntimeError, subprocess.SubprocessError):
            pass
    return None


def voice_range(take: AssetMeta) -> tuple[int, int]:
    """Keep 70/120 ms for breaths and soft consonants. Never trim an uploaded recording."""
    if active := _voice_activity(take):
        return max(0, active[0] - sec_to_ticks(.07)), min(take.duration_ticks, active[1] + sec_to_ticks(.12))
    return 0, take.duration_ticks


def _voice_slot(take: AssetMeta) -> float:
    start, end = voice_range(take)
    return ticks_to_sec(end - start) + .2


def align_live_ranges(plan: dict, cards: list, voice: dict[str, AssetMeta], fps: int = 25) -> None:
    """Keep source sound in sync for non-integral frame ranges, without cutting speech."""
    by_id = {c.id: c for c in cards}
    real_time = bool(plan.get("real_time"))
    for row in plan["lines"]:
        row.pop("source_limit_s", None)
        row.pop("voice_delay_s", None)
        row.pop("voice_tail_s", None)
        visual = row.get("visual") or {}
        if visual.get("type") != "user" or (not real_time and (row.get("sound") or {}).get("ambience") != "source"):
            continue
        card = by_id.get(visual.get("asset"))
        if not card or card.kind != "video" or not (real_time or card.meta.get("has_audio")):
            continue
        start = float(visual.get("in") or 0)
        end = float(visual.get("out") or card.meta["duration_s"])
        window = min(end, float(card.meta["duration_s"])) - start
        frames = math.floor(window * fps + 1e-6)
        if frames < 1:
            continue
        if real_time:
            row["source_limit_s"] = frames / fps
        length = float(row["est_sec"])
        take = voice.get(row["id"])
        needed = _voice_slot(take) if take else 0
        if length <= window + 1 / fps + 1e-6 and needed <= frames / fps + 1e-6:
            row["est_sec"] = min(length, frames / fps)


def _spoken_count(value, phrase: str) -> bool:
    """Match an exact integer in the range supported by the object drawings."""
    try:
        n = int(float(value))
    except (TypeError, ValueError, OverflowError):
        return False
    if not 0 <= n <= 60:
        return False
    digits = "零一二三四五六七八九"
    tens, units = divmod(n, 10)
    cn = (digits[tens] if tens > 1 else "") + ("十" if tens else "") + (digits[units] if units or not n else "")
    return bool(re.search(rf"(?<![\d.]){n}(?![\d.%％])|(?<![零一二三四五六七八九十百千万点])"
                          rf"(?:{cn}{'|两' if n == 2 else ''})(?![零一二三四五六七八九十百千万点])", phrase))


def _animation_timing(line: dict, take: AssetMeta | None, portrait: bool) -> None:
    """Derive optional animation cues from the current recording, without changing the director's spec."""
    line.pop("animation_timing", None)
    visual = line.get("visual") or {}
    template = visual.get("template")
    text = str(line.get("narration") or "").strip()
    if not take or not text or visual.get("type") != "animation" or template not in ("timeline", "pictogram"):
        return
    params = visual.get("params")
    if not isinstance(params, dict):
        return
    if template == "timeline":
        events = params.get("events")
        if isinstance(events, list) and events and isinstance(events[-1], dict):
            # A spoken result at the very start should not wait behind an
            # animated recap. Keep the history visible as the context.
            final = str(events[-1].get("what") or "").strip()
            if len(final) >= 3 and text.startswith(final[:3]):
                line["animation_timing"] = {"answer_first": True}
        return
    if "reveal_at" in params:
        return
    # Only infer a reveal if the recording actually says the total first
    # and the part after a break. A result-first opening must stay intact.
    before, sep, after = re.match(r"^([^，,。！？；!?;]*)([，,。！？；!?;]?)(.*)$", text, re.S).groups()
    if (not sep or not _spoken_count(params.get("total"), before)
            or not _spoken_count(params.get("highlight"), after) or _spoken_count(params.get("highlight"), before)):
        return
    from va.core.models import CaptionStyle
    from va.media.captions import cues_for_line, _weight

    start, end = voice_range(take)
    if end <= start:
        return
    lead = .1 + line.get("voice_delay_s", 0.)
    style = CaptionStyle(max_chars_per_line=15 if portrait else 22)
    cues = cues_for_line(line["id"], text, 0, end - start, style, take, source_in=start)
    boundary = len(before) + 1
    if len(cues) > 1 and len(cues[0].text) == boundary:
        at = ticks_to_sec(cues[1].start)
    else:
        at = ticks_to_sec(end - start) * _weight(before + sep) / _weight(text)
    # The template's 15 s input limit applies to manually authored times.
    # A delayed voice may reach the reveal later even on a valid long take.
    line["animation_timing"] = {"reveal_at": round(lead + at, 3)}


def _reserve_pauses(plan: dict, voice: dict[str, AssetMeta]) -> None:
    """Spend only slack in the next recorded line. Picture edits and purchases stay fixed."""
    if plan.get("issues"):
        plan["issues"] = [i for i in plan["issues"] if i.get("code") not in ("PAUSE_SHORT", "PAUSE_UNVERIFIED")]

    def active_span(row: dict) -> tuple[int, int] | None:
        take = voice.get(row["id"])
        active = _voice_activity(take)
        if not active:
            return None
        # Match assemble() including L-cuts and the safety handles on both takes.
        offset = (sec_to_ticks(row["start_s"]) + sec_to_ticks(row.get("voice_delay_s", 0.))
                  + sec_to_ticks(.1) - voice_range(take)[0])
        return offset + active[0], offset + active[1]

    # Do not jump over a missing recording. A deliberately unvoiced cutaway,
    # on the other hand, already contributes its full duration to this pause.
    spoken = [row for row in plan["lines"] if row.get("narration") or row["id"] in voice]
    for index, row in enumerate(spoken):
        sound = row.get("sound")
        target = sound.get("pause_after_s") if isinstance(sound, dict) else None
        if type(target) not in (int, float) or not 0 < target <= 15:
            continue
        nxt = spoken[index + 1] if index + 1 < len(spoken) else None
        left = active_span(row)
        right = active_span(nxt) if nxt else None
        if not left or (nxt and not right):
            plan.setdefault("issues", []).append({"line": row["id"], "code": "PAUSE_UNVERIFIED",
                "detail": "旁白缺失、使用上传的录音或未能测出字音边界。保留原时序，请回听这处停顿。"})
            continue
        gap = (right[0] if right else sec_to_ticks(plan["total_s"])) - left[1]
        minimum = sec_to_ticks(target)
        if nxt and gap < minimum:
            delay = sec_to_ticks(nxt.get("voice_delay_s", 0.))
            spare = sec_to_ticks(nxt["est_sec"]) - sec_to_ticks(_voice_slot(voice[nxt["id"]])) - delay
            if spare > 0:
                shift = min(spare, minimum - gap)
                nxt["voice_delay_s"] = ticks_to_sec(delay + shift)
                gap += shift
        row["pause_timing"] = {"target_s": target, "actual_s": ticks_to_sec(gap),
                               "next_line": nxt["id"] if nxt else None}
        if gap < minimum:
            plan.setdefault("issues", []).append({"line": row["id"], "code": "PAUSE_SHORT",
                "detail": f"计划停顿 {target:g} 秒，原镜头内只能留出 {ticks_to_sec(gap):.2f} 秒。"
                          "请检查句尾和接镜，优先利用已有动作或反应镜头。"})


def time_shots(plan: dict, voice: dict[str, AssetMeta], fps: int = 25) -> None:
    """Lock cue lengths to the recording BEFORE drawing animation or ordering footage."""
    cursor = 0
    lines = plan["lines"]
    width, height = plan.get("frame_size") or _LANDSCAPE
    for line in lines:
        line.pop("voice_delay_s", None)
        line.pop("voice_tail_s", None)
        line.pop("pause_timing", None)
    for idx, line in enumerate(lines):
        take = voice.get(line["id"])
        length = float(line["est_sec"])
        if not math.isfinite(length) or length <= 0:
            raise ValueError(f"{line['id']}: invalid shot duration")
        if take:
            length = max(length, _voice_slot(take) + line.get("voice_delay_s", 0.))
        frames = max(1, math.ceil(length * fps - 1e-6))
        # A short L-cut can let a sentence resolve over the next shot. Only
        # bridge generated speech into an existing pause on user footage.
        available = round(float(line.get("source_limit_s") or 0) * fps)
        if (plan.get("real_time") and available > 0 and 0 < frames - available <= 1.25 * fps
                and take and take.generator == "tts" and idx + 1 < len(lines)
                and _voice_slot(take) > available / fps and not line.get("voice_delay_s")):
            nxt = lines[idx + 1]
            upcoming = voice.get(nxt["id"])
            spare = float(nxt["est_sec"]) - (_voice_slot(upcoming) if upcoming else 0.)
            tail = (frames - available) / fps
            if (nxt["visual"].get("type") == "user" and spare >= tail
                    and (nxt.get("sound") or {}).get("ambience") != "source"
                    and ((upcoming and upcoming.generator == "tts")
                         or (not upcoming and not nxt.get("caption") and not nxt.get("narration")))):
                line["voice_tail_s"] = tail
                nxt["voice_delay_s"] = tail
                frames = available
        planned = float(line["est_sec"])
        line["est_sec"] = frames / fps
        if take and take.generator == "tts" and line["est_sec"]-planned >= 1/fps:
            from va.sourcing.art_timing import fit_recording

            fit_recording(line, planned)
        line["start_s"] = cursor / fps
        cursor += frames
    plan["total_s"] = cursor / fps
    _reserve_pauses(plan, voice)
    mix: dict[str, float] = {}
    for line in plan["lines"]:
        _animation_timing(line, voice.get(line["id"]), width <= height)
        kind = line["visual"]["type"]
        mix[kind] = mix.get(kind, 0.) + line["est_sec"]
    plan["visual_mix"] = {key: round(seconds / plan["total_s"], 2) for key, seconds in mix.items()}
    target = float(plan.get("target_s") or 0)
    if target:
        issues = [i for i in plan.get("issues", []) if i.get("code") != "DURATION_OFF"]
        if abs(plan["total_s"] - target) / target > .15:
            issues.append({"code": "DURATION_OFF", "line": None, "detail": f"{plan['total_s']:g}s vs target {target:g}s"})
        plan["issues"] = issues


def _envelope(path: Path, spans: list[tuple[int, int, str]], *, gain: float = 1., release: float = 0.) -> None:
    """Smoothly move between levels without restarting a phrase on every cut."""
    import wave
    import numpy as np

    path_tmp = path.with_suffix(".staged.wav")
    with wave.open(str(path), "rb") as src, wave.open(str(path_tmp), "wb") as dst:
        dst.setparams(src.getparams())
        rate = src.getframerate()
        tail = min(round(release * rate), src.getnframes() // 3)
        prior = 0.
        for start, end, mode in spans:
            count = round(rate * end / TICKS) - round(rate * start / TICKS)
            block = np.frombuffer(src.readframes(count), dtype="<i2").reshape(-1, 2)
            if not len(block):
                break
            level = {"full": 1., "soft": .49, "none": 0., "out": 0.}[mode]
            ramp = len(block) if mode == "out" else min(len(block), round(.34 * rate))
            gains = np.full(len(block), level)
            gains[:ramp] = level + (prior - level) * .5 * (1 + np.cos(np.linspace(0, math.pi, ramp)))
            if tail and src.tell() > src.getnframes() - tail:
                remaining = src.getnframes() - src.tell() + np.arange(len(block) - 1, -1, -1)
                gains *= np.sin(np.minimum(remaining / tail, 1.) * math.pi / 2) ** 2
            dst.writeframesraw(np.rint(block * (gain * gains[:, None])).astype("<i2").tobytes())
            prior = level
    path_tmp.replace(path)


def _sound_path(path: Path, files: dict[str, str | Path]) -> Path:
    """Keep all uploaded recordings intact even inside the output folder."""
    if not files:
        return path
    inputs = {Path(p).resolve() for p in files.values() if p}
    candidate = path
    i = 0
    while candidate.resolve() in inputs or candidate.with_suffix(".staged.wav").resolve() in inputs:
        i += 1
        candidate = path.with_stem(f"{path.stem}_{i}")
    return candidate


def _user_score(data: dict, files: dict[str, str | Path], spans: list[tuple[int, int, str]],
                folder: Path, warnings: list[str]) -> AssetMeta | None:
    """Prepare a local excerpt. The director can only refer to an analysed audio ID."""
    import subprocess
    import tempfile
    import wave
    import numpy as np
    from va.media.ffmpeg import ffmpeg
    from va.media.score import RATE

    aid = data["asset"]
    if not isinstance(aid, str) or not files.get(aid):
        warnings.append(f"指定配乐 {aid} 不在已分析的用户音频中，未添加配乐。")
        return None
    try:
        offset = float(data.get("in", 0))
        if not math.isfinite(offset) or offset < 0 or isinstance(data.get("in"), bool):
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        warnings.append(f"指定配乐 {aid} 的起始秒数无效，未添加配乐。")
        return None

    source = Path(files[aid])
    duration = ticks_to_sec(spans[-1][1])
    try:
        if not source.is_file():
            raise FileNotFoundError
        folder.mkdir(parents=True, exist_ok=True)
        # Decode to a private working file, even if the supplied recording
        # itself happens to live in the sound output directory.
        out = _sound_path(folder / "music_user.wav", files)
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            decoded = Path(tmp) / "take.wav"
            ffmpeg(["-xerror", "-ss", f"{offset:.6f}", "-i", str(source.resolve()), "-map", "0:a:0",
                    "-t", f"{duration:.6f}", "-ar", str(RATE), "-ac", "2", "-c:a", "pcm_s16le",
                    "-map_metadata", "-1", str(decoded)])
            # Match the RMS of the instrumental bed with a single gain so
            # the recording keeps its dynamics. Leave room for transients.
            energy = peak = 0.
            with wave.open(str(decoded), "rb") as src:
                frames = src.getnframes()
                while chunk := src.readframes(RATE):
                    x = np.frombuffer(chunk, dtype="<i2").astype(float) / 32768
                    energy += np.sum(x * x)
                    peak = max(peak, np.max(np.abs(x)))
            if not frames or peak < .0001:
                warnings.append(f"指定配乐 {aid} 从 {offset:g} 秒起没有可用的声音，未添加配乐。")
                return None
            gain = min(.072 / math.sqrt(energy / (2 * frames)), .85 / peak, 16.)
            short = frames < round(duration * RATE) - 1
            if short:
                warnings.append(f"指定配乐 {aid} 从 {offset:g} 秒起只剩 {frames/RATE:.3f} 秒，"
                                f"短于需要的 {duration:g} 秒，已提前淡出，余下留空。")
            _envelope(decoded, spans, gain=gain, release=.8 if short or spans[-1][2] != "out" else 0.)
            decoded.replace(out)
    except (OSError, RuntimeError, EOFError, wave.Error, subprocess.SubprocessError):
        warnings.append(f"指定配乐 {aid} 无法读取或解码，未添加配乐。")
        return None
    return AssetMeta(id="music_user", path=str(out.resolve()), kind="audio", has_audio=True,
                     duration_ticks=round(frames * TICKS / RATE), label=f"用户配乐 {aid}（从 {offset:g} 秒起）")


def _foley_offset(line: dict, duration: int, frame: int) -> int:
    """Time from the picture cut. Discard malformed or stale out-of-shot cues."""
    sound = line["sound"]
    at = sound.get("at_s")
    try:
        if not isinstance(at, bool) and 0 <= float(at) < ticks_to_sec(duration):
            offset = sec_to_ticks(float(at))
            if duration - offset >= sec_to_ticks(.012):
                return offset
    except (ValueError, TypeError, OverflowError):
        pass
    visual = line.get("visual") or {}
    if visual.get("template") == "mechanism" and sound["ambience"] in ("click", "knock", "clink"):
        from va.sourcing.mechanism import CONTACT

        action = (visual.get("params") or {}).get("action")
        if action in CONTACT:
            return round(CONTACT[action] * max(0, duration - frame))
    if sound["ambience"] == "click" and visual.get("template") == "dialogue":
        return round(.061 * max(0, duration - frame))
    if sound["ambience"] == "click" and visual.get("template") == "walkthrough":
        # walkthrough draws normalized progress between the first and last
        # *visible* frame. Match the button depression or selection highlight.
        params = visual.get("params") or {}
        press = .455 if params.get("items") else .345
        if params.get("scene") == "inspect":
            press = .40
        return round(press * max(0, duration - frame))
    # Long gestures need room to develop. Short impacts land after the cut.
    if sound["ambience"] in ("steps", "brush", "pour"):
        return min(sec_to_ticks(.18), round(.1 * duration))
    return min(sec_to_ticks(.65), round(.32 * duration))


def _score_arrangement(value: object, shots: dict[str, Clip], end: int, voices: list[Clip],
                       assets: dict[str, AssetMeta]) -> dict | None:
    """Resolve musical hits against the assembled cut, after narration and frame rounding."""
    if not isinstance(value, dict):
        return None
    cues = value.get("cues")
    resolved = []
    for cue in cues[:64] if isinstance(cues, list) else ():
        if not isinstance(cue, dict):
            continue
        at = cue.get("at_s")
        after_voice = cue.get("anchor") == "voice_end"
        if "line" in cue or after_voice:
            # Never move a deleted shot's cue to its neighbour via a stale at_s.
            line = cue.get("line")
            shot = shots.get(line) if isinstance(line, str) else None
            offset = cue.get("offset_s", 0)
            if not shot:
                continue
            limit = end if after_voice else shot.tl_dur
            if type(offset) not in (int, float) or not 0 <= offset < ticks_to_sec(limit):
                continue
            delta = sec_to_ticks(offset)
            if delta >= limit:
                continue
            origin = shot.tl_start
            if after_voice:
                # Use the assembled clip, including an L-cut or a reserved lead-in.
                # Never guess the end from the script or fire under the next line.
                clip = next((c for c in voices if c.id == f"vo_{line}"), None)
                if not clip or clip.speed != 1 or not (active := _voice_activity(assets.get(clip.asset_id))):
                    continue
                if not clip.src_in < active[1] <= (clip.src_out or 0):
                    continue
                origin = clip.tl_start + active[1] - clip.src_in
                if any(clip.tl_start < other.tl_start <= origin + delta for other in voices):
                    continue
            at = ticks_to_sec(origin + delta)
        if type(at) in (int, float) and 0 <= at < ticks_to_sec(end):
            resolved.append({**cue, "at_s": at})
    return normalize_arrangement({**value, "cues": resolved})


def score_timeline(tl: Timeline, assets: dict[str, AssetMeta], plan: dict, folder: Path,
                   user_music: dict[str, str | Path] | None = None) -> list[str]:
    """Called while constructing v0. No implicit audio from library/AI footage."""
    if tl.intentional_silence or plan.get("intentional_silence") is True:
        return []
    shots = {c.id.removeprefix("c_"): c for _, c in tl.video_clips()}
    windows = []
    beds: dict[str, list[list[int]]] = {}
    originals = Track(id="original", type="sfx")
    gestures = Track(id="foley", type="sfx")
    warnings: list[str] = []
    voices = [c for t, c in tl.audio_clips() if t.type == "voice" and not t.muted and not c.muted]
    spoken = bool(voices)
    for i, line in enumerate(plan["lines"]):
        lid = line["id"]
        clip = shots.get(lid)
        if not clip:
            continue
        sound = line.get("sound") or {}
        start, end = clip.tl_start, clip.tl_start + clip.tl_dur
        mode = sound.get("music") or "full"
        windows.append((start, end, mode if mode in ("full", "soft", "none", "out") else "soft"))
        amb = sound.get("ambience")
        if amb in KINDS:
            fps = tl.format.fps
            onset = start + _foley_offset(line, clip.tl_dur, round(TICKS * fps.den / fps.num))
            aid = f"foley_{i:04d}"
            path = _sound_path(folder / f"{aid}.wav", user_music or {})
            meta = action_sound(amb, path, aid, ticks_to_sec(end - onset), shot=lid)
            assets[aid] = meta
            length = min(meta.duration_ticks, end - onset)
            under_voice = any(c.tl_start < onset + length and onset < c.tl_start + c.tl_dur for c in voices)
            gestures.clips.append(Clip(id=f"gesture_{lid}", kind="sfx", asset_id=aid,
                                       src_out=length, tl_start=onset, gain_db=-16 if under_voice else -4))
        elif amb in ("water", "wind"):
            regions = beds.setdefault(amb, [])
            if regions and regions[-1][1] == start:
                regions[-1][1] = end
            else:
                regions.append([start, end])
        elif amb == "source":
            source = assets[clip.asset_id]
            if not (line["visual"].get("type") == "user" and source.has_audio and clip.speed == 1):
                warnings.append(f"{lid}: no usable synchronous source audio")
                continue
            aid = f"sound_{source.id}"
            assets[aid] = source.model_copy(update={"id": aid, "kind": "audio", "label": "原声"})
            fade = min(clip.tl_dur//4, sec_to_ticks(.035))
            originals.clips.append(Clip(id=f"live_{lid}", kind="sfx", asset_id=aid, src_in=clip.src_in,
                src_out=clip.src_out, tl_start=start, gain_db=-16 if spoken else -2, fade_in=fade, fade_out=fade))
    if gestures.clips:
        tl.tracks.append(gestures)
    if originals.clips:
        ordered = sorted(originals.clips, key=lambda c: c.tl_start)
        for left, right in zip(ordered, ordered[1:]):
            # Preserve the waveform across a continuous take. Two independent
            # edge fades at this edit would create a short audible dropout.
            if (left.tl_start + left.tl_dur == right.tl_start and left.src_out == right.src_in
                    and assets[left.asset_id].path == assets[right.asset_id].path):
                left.fade_out = right.fade_in = 0
        tl.tracks.append(originals)
    total = tl.duration_ticks
    if not total:
        return warnings
    data = plan.get("music")
    disabled = data is False or (isinstance(data, dict) and data.get("enabled") is False)
    if not disabled and any(mode in ("full", "soft") for _, _, mode in windows):
        windows.sort()
        end = max(b for a,b,m in windows if m != "none")
        # Fill from the previous boundary, including any sub-frame rounding gaps.
        spans = [(a, min(end, windows[i+1][0]) if i+1<len(windows) else b, m)
                 for i,(a,b,m) in enumerate(windows) if a < end]
        first = 0
        if isinstance(data, dict) and data.get("asset") not in (None, ""):
            # Start the selected excerpt on the first music cue. Keep the
            # recording continuous through internal dips and silent shots.
            first = next(a for a,_,m in spans if m in ("full", "soft"))
            local = [(a-first, b-first, m) for a,b,m in spans if a >= first]
            meta = _user_score(data, user_music or {}, local, folder, warnings)
        else:
            mood = data.get("mood") if isinstance(data, dict) else data
            arrangement = data.get("arrangement") if isinstance(data, dict) else None
            meta = score_bed(ticks_to_sec(end), _sound_path(folder / "score.wav", user_music or {}), str(mood or ""),
                             beats=[ticks_to_sec(a) for a,_,_ in windows],
                             arrangement=_score_arrangement(arrangement, shots, end, voices, assets))
            _envelope(Path(meta.path), spans)
            meta.label = "程序配乐"
        if meta:
            assets[meta.id] = meta
            tl.tracks.append(Track(id="a2", type="music", clips=[Clip(id="m1", kind="music", asset_id=meta.id,
                tl_start=first, src_in=0, src_out=min(end-first,meta.duration_ticks), gain_db=-10 if spoken else -4,
                duck=Duck(under="a1", db=-12) if spoken else None)]))
    for kind, regions in beds.items():
        path = _sound_path(folder / f"synth_{kind}.wav", user_music or {})
        meta = nature_ambience(ticks_to_sec(total), path, kind)
        meta.label = "合成拟音"
        assets[meta.id] = meta
        track = Track(id=meta.id, type="sfx")
        for i,(start,end) in enumerate(regions):
            # Introduce the next environment just before the picture changes.
            prev_end = track.clips[-1].src_out if track.clips else 0
            a = max(prev_end, start - sec_to_ticks(.48))
            b = min(meta.duration_ticks, total, end + sec_to_ticks(.42))
            fade = min((b-a)//3, sec_to_ticks(.8))
            track.clips.append(Clip(id=f"fx_{kind}_{i}", kind="sfx", asset_id=meta.id, src_in=a, src_out=b,
                tl_start=a, gain_db=(-18 if spoken else -3) - (5 if kind=="wind" else 0), fade_in=fade, fade_out=fade))
        tl.tracks.append(track)
    tl.compute_duration()
    return warnings


def credit_lines(tl: Timeline, assets: dict[str, AssetMeta]) -> list[str]:
    """Rebuild from the *adopted* takes, including replacements and undo."""
    lines = []
    for _,clip in tl.all_clips():
        asset = assets.get(clip.asset_id)
        if not asset:
            continue
        rights = asset.rights
        label = asset.label or asset.generator
        if rights:
            label = f"{rights.get('attribution', '')} — {rights.get('page', '')}"
        if label:
            lines.append(f"{clip.id.removeprefix('c_')}: {label}")
    return lines
