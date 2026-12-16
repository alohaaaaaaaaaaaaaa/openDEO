"""Deterministic renderer: timeline -> mp4.

Three stages (ADR-003):
  A. normalize every visual clip to an intermediate segment (same codec/params)
  B. assemble the base video track (concat demuxer + black gap fillers)
  C. finish: overlays (titles/captions as PNG), audio mix, two-pass loudnorm

Keeping the stages separate is what makes segment caching, incremental
re-rendering and debugging practical.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import wave
from dataclasses import dataclass, field
from pathlib import Path, PurePath
from tempfile import TemporaryDirectory

import numpy as np

from va.core.models import AssetMeta, Clip, TextStyle, Timeline
from va.core.time import TICKS, ticks_to_sec, ticks_to_frames
from va.media import text as textrender
from va.media.ffmpeg import FFmpegError, capture_text, ffmpeg, which

OVERLAY_EXT = ".png"
# File, active interval in ticks, pixel origin. Keep only the ink in each looped stream.
Overlay = tuple[Path, tuple[int, int], tuple[int, int]]


def _concat_entry(segment: PurePath, folder: PurePath) -> str:
    """The concat demuxer resolves paths relative to its list, using FFmpeg quoting."""
    try:
        name = segment.relative_to(folder, walk_up=True).as_posix()
    except ValueError:  # Different Windows volumes cannot share a relative path.
        name = "file:" + segment.as_posix()
    return "file '" + name.replace("'", r"'\''") + "'\n"


@dataclass
class RenderPlan:
    proxy: bool = False
    crf: int = 18
    preset: str = "medium"
    motion: bool = True
    workdir: Path | None = None
    keep_work: bool = True


@dataclass
class RenderResult:
    path: Path
    width: int
    height: int
    duration_ticks: int
    manifest: dict = field(default_factory=dict)


def _segment_key(clip: Clip, asset: AssetMeta, plan: RenderPlan) -> str:
    """Cache key for a normalized segment: everything that changes its pixels.

    Keyed by clip id alone, a clip whose picture was replaced (replace_asset) reused the
    old segment, so the edit never showed up in the render."""
    file = Path(asset.path)
    content = _sha256(file) if file.is_file() else None
    parts = [asset.path, content, asset.kind, clip.src_in, clip.src_out, clip.tl_dur, clip.speed,
             clip.camera, asset.label, asset.rights, plan.motion]
    if clip.fade_in or clip.fade_out:
        parts.extend((clip.fade_in, clip.fade_out))
    return hashlib.sha1(json.dumps(parts, default=str).encode()).hexdigest()[:10]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _span_frames(start: int, duration: int, num: int, den: int) -> int:
    """Round absolute cut points once so fractional errors cannot accumulate."""
    return ticks_to_frames(start + duration, num, den) - ticks_to_frames(start, num, den)


def _visual_fades(clip: Clip, num: int, den: int) -> str:
    """Fade on the timeline's frame clock, including the last displayed frame."""
    frames = _span_frames(clip.tl_start, clip.tl_dur, num, den)
    if frames < 2:
        return ""
    filters = []
    if clip.fade_in:
        length = min(frames - 1, max(1, ticks_to_frames(clip.fade_in, num, den)))
        filters.append(f"fade=t=in:s=0:n={length}")
    if clip.fade_out:
        length = min(frames - 1, max(1, ticks_to_frames(clip.fade_out, num, den)))
        filters.append(f"fade=t=out:s={frames-1-length}:n={length}")
    return ",".join(filters)


def _even(value: float) -> int:
    return max(2, int(round(value / 2) * 2))


def _speech_activity(side: Path) -> np.ndarray:
    """A 100 Hz control curve from a rendered voice track, including its edits and gain."""
    power = []
    with wave.open(str(side), "rb") as src:
        rate = src.getframerate()
        stride = rate // 100 * src.getnchannels()
        while data := src.readframes(rate):
            block = np.frombuffer(data, dtype="<i2").astype(np.float32)
            frames = block[:len(block) // stride * stride].reshape(-1, stride)
            power.append(np.mean(frames * frames, axis=1))
    levels = np.concatenate(power) if power else np.empty(0)
    curve = np.zeros(len(levels), dtype=np.float32)
    if not len(levels):
        return curve
    # Catch soft speech as well as loud speech. Ignore isolated 10 ms spikes.
    active = levels > max(64. ** 2, np.percentile(levels, 95) * .001)
    edges = np.diff(np.r_[False, active, False].astype(np.int8))
    # Reach the requested reduction at the first word, hold across syllables
    # and let the bed return gradually during a longer pause.
    attack = np.sin(np.linspace(0, math.pi / 2, 9)[:-1]) ** 2
    release = np.cos(np.linspace(0, math.pi / 2, 33)) ** 2
    for a, b in zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)):
        if b - a < 2:
            continue
        lead = curve[max(0, a - len(attack)):a]
        np.maximum(lead, attack[len(attack) - len(lead):], out=lead)
        stop = b + 16
        curve[a:stop] = 1
        tail = curve[stop:stop + len(release)]
        np.maximum(tail, release[:len(tail)], out=tail)
    return curve


def _duck_music(path: Path, activity: np.ndarray, db: float) -> None:
    """Apply the exact dB reduction to a private PCM stem, interpolated per sample."""
    if not activity.any():
        return
    staged = path.with_suffix(".duck.wav")
    with wave.open(str(path), "rb") as src, wave.open(str(staged), "wb") as dst:
        dst.setparams(src.getparams())
        rate = src.getframerate()
        positions = np.arange(rate) * (100 / rate)
        cursor = 0
        while data := src.readframes(rate):
            samples = np.frombuffer(data, dtype="<i2").reshape(-1, src.getnchannels())
            points = activity[cursor:cursor + 101]
            if len(points):
                depth = np.interp(positions[:len(samples)], np.arange(len(points)), points)
                gain = np.power(10., db * depth / 20)
                data = np.rint(samples * gain[:, None]).astype("<i2").tobytes()
            dst.writeframesraw(data)
            cursor += 100
    staged.replace(path)


class Renderer:
    def __init__(self, work_root: Path | str = "out/work", ffmpeg_bin: str | None = None):
        self.work_root = Path(work_root)
        self.ffmpeg_bin = ffmpeg_bin or which("ffmpeg")

    # ------------------------------------------------------------------
    # public
    # ------------------------------------------------------------------
    def render(
        self,
        tl: Timeline,
        assets: dict[str, AssetMeta],
        out_path: Path | str,
        plan: RenderPlan | None = None,
    ) -> RenderResult:
        plan = plan or RenderPlan()
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        total = tl.compute_duration()
        if total <= 0:
            raise ValueError("timeline has no duration")
        missing = [c.asset_id for _t, c in tl.all_clips() if c.asset_id and c.asset_id not in assets]
        if missing:
            raise KeyError(f"missing assets: {sorted(set(missing))}")

        width, height = self._output_size(tl, plan)
        fps_num, fps_den = tl.format.fps.num, tl.format.fps.den
        work = (plan.workdir or self.work_root / f"v{tl.version}") / (
            "proxy" if plan.proxy else "final"
        )
        work.mkdir(parents=True, exist_ok=True)

        from va.core.validate import validate_cutaways
        invalid = validate_cutaways(tl, assets)
        if invalid:
            raise ValueError(invalid[0].message)
        base_track = self._base_video_track(tl)
        segments = self._build_base(
            tl, assets, base_track, work, width, height, fps_num, fps_den, plan, total
        )
        base_video = self._concat(segments, work / "base.mp4")

        overlays = self._render_overlays(tl, work, width, height)
        audio = self._mix_audio(tl, assets, work, total)
        measured = self._loudness_pass1(audio, tl)

        with TemporaryDirectory(dir=work) as tmp:
            master = Path(tmp) / "master.m4a"
            checks = self._encode_audio(audio, master, tl, total, measured)
            self._finish(
                base_video=base_video,
                overlays=overlays,
                audio=master,
                out_path=out_path,
                total=total,
                tl=tl,
                plan=plan,
            )

        manifest = {
            "version": tl.version,
            "proxy": plan.proxy,
            "width": width,
            "height": height,
            "fps": f"{fps_num}/{fps_den}",
            "duration_ticks": total,
            "segments": [str(p) for p in segments],
            "overlays": [str(p) for p, _, _ in overlays],
            "audio": str(audio),
            "loudness": measured,
            "aac_checks": checks,
            "ffmpeg": self._ffmpeg_version(),
            "out_sha256": _sha256(out_path) if out_path.exists() else None,
        }
        (work / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        if not plan.keep_work:
            for path in segments:
                path.unlink(missing_ok=True)
        return RenderResult(out_path, width, height, total, manifest)

    # ------------------------------------------------------------------
    # sizing / structure
    # ------------------------------------------------------------------
    def _output_size(self, tl: Timeline, plan: RenderPlan) -> tuple[int, int]:
        if not plan.proxy:
            return _even(tl.format.width), _even(tl.format.height)
        factor = 540 / min(tl.format.width, tl.format.height)
        return _even(tl.format.width * factor), _even(tl.format.height * factor)

    def _base_video_track(self, tl: Timeline):
        tracks = [t for t in tl.tracks if t.type == "video" and t.clips]
        if not tracks:
            raise ValueError("timeline has no video clips")
        if len(tracks) > 1:
            raise NotImplementedError("v1 supports a single base video track")
        return tracks[0]

    # ------------------------------------------------------------------
    # stage A: normalize
    # ------------------------------------------------------------------
    def _build_base(
        self,
        tl: Timeline,
        assets: dict[str, AssetMeta],
        track,
        work: Path,
        width: int,
        height: int,
        fps_num: int,
        fps_den: int,
        plan: RenderPlan,
        total: int,
    ) -> list[Path]:
        work = work / f"{width}x{height}_{fps_num}-{fps_den}_tv"
        work.mkdir(parents=True, exist_ok=True)
        segments: list[Path] = []
        fades: dict[int, int] = {}
        originals: dict[str, Path] = {}
        excerpt_sources = {cut.source for clip in track.clips for cut in clip.cutaways}
        cursor = 0
        previous = None
        for clip in sorted(track.clips, key=lambda c: c.tl_start):
            if clip.tl_start > cursor:
                gap = _span_frames(cursor, clip.tl_start - cursor, fps_num, fps_den)
                if gap:
                    segments.append(self._black_gap(work / f"black_{gap}.mp4", gap, width, height, fps_num, fps_den))
            frames = _span_frames(clip.tl_start, clip.tl_dur, fps_num, fps_den)
            if frames > 0:
                if previous and clip.transition == "dissolve" and clip.tl_start == cursor:
                    half = ticks_to_frames(min(round(.22*TICKS), previous.tl_dur//4, clip.tl_dur//4), fps_num, fps_den)
                    if half:
                        fades[len(segments)] = half
                asset = assets[clip.asset_id]
                # Keep excerpts free of their donor's edge fades. Apply the
                # host fade to the combined picture, before any dissolve.
                compose = bool(clip.cutaways) or clip.id in excerpt_sources
                source = clip.model_copy(update={"fade_in": 0, "fade_out": 0}) if compose else clip
                key = _segment_key(source, asset, plan)
                segment = self._normalize(source, asset, work / f"seg_{key}_{frames}.mp4",
                                          width, height, fps_num, fps_den, plan)
                originals[clip.id] = segment
                segments.append(self._cutaways(clip, originals, fps_num, fps_den) if compose else segment)
                previous = clip
            cursor = clip.tl_start + clip.tl_dur
        if total > cursor:
            gap = _span_frames(cursor, total - cursor, fps_num, fps_den)
            if gap:
                segments.append(self._black_gap(work / f"black_{gap}.mp4", gap, width, height, fps_num, fps_den))
        if not segments:
            raise ValueError("timeline shorter than one frame")
        # Only re-encode the contiguous groups that actually need a dissolve.
        for first in sorted((i - 1 for i in fades if i - 1 not in fades), reverse=True):
            end = first + 1
            while end in fades:
                end += 1
            paths = segments[first:end]
            handles = [fades[i] for i in range(first + 1, end)]
            segments[first:end] = [self._dissolve(paths, handles, fps_num, fps_den)]
        return segments

    def _cutaways(self, host: Clip, originals: dict[str, Path], num: int, den: int) -> Path:
        """Temporarily replace only the picture. Both sound and the main shot run continuously."""
        base = originals[host.id]
        fades = _visual_fades(host, num, den)
        if not host.cutaways and not fades:
            return base
        inputs = ["-i", str(base)]
        filters = [f"[0:v]settb={den}/{num},setpts=N[base0]"]
        for index, cut in enumerate(host.cutaways, 1):
            inputs.extend(["-i", str(originals[cut.source])])
            start = _span_frames(host.tl_start, cut.offset, num, den)
            length = _span_frames(host.tl_start + cut.offset, cut.duration, num, den)
            source = ticks_to_frames(cut.src_in, num, den)
            filters.append(f"[{index}:v]trim=start_frame={source}:end_frame={source+length},"
                           f"settb={den}/{num},setpts=N+{start}[excerpt{index}]")
            filters.append(f"[base{index-1}][excerpt{index}]overlay=eof_action=pass:"
                           f"enable='between(n,{start},{start+length-1})'[base{index}]")
        output = f"[base{len(host.cutaways)}]"
        if fades:
            filters.append(f"{output}{fades}[faded]")
            output = "[faded]"
        key = hashlib.sha256(repr((inputs, filters)).encode()).hexdigest()[:16]
        out = base.parent / f"excerpt_{key}.mp4"
        if out.is_file():
            return out
        temp = out.with_suffix(".part.mp4")
        ffmpeg([*inputs, "-filter_complex_threads", "2", "-filter_complex", ";".join(filters),
                "-map", output, *self._encode_args(num, den), str(temp)], self.ffmpeg_bin)
        return temp.replace(out)

    def _dissolve(self, paths: list[Path], handles: list[int], num: int, den: int) -> Path:
        """Center each overlap on the edit. Padding here preserves all audio/cue times."""
        from va.media.ffmpeg import ffprobe_json

        key = hashlib.sha256(repr((paths, handles)).encode()).hexdigest()[:16]
        out = paths[0].parent / f"blend_{key}.mp4"
        if out.is_file():
            return out
        args, filters, elapsed = [], [], 0
        for i, path in enumerate(paths):
            args.extend(["-i", str(path)])
            frames = int(ffprobe_json(path)["streams"][0]["nb_frames"])
            start = handles[i-1] if i else 0
            stop = handles[i] if i < len(handles) else 0
            filters.append(f"[{i}:v]fps={num}/{den},setsar=1,tpad=start_mode=clone:start={start}:"
                           f"stop_mode=clone:stop={stop},settb={den}/{num},setpts=N[s{i}]")
            if i:
                filters.append(f"[{last}][s{i}]xfade=transition=fade:duration={2*start*den/num:.8f}:"
                               f"offset={(elapsed-start)*den/num:.8f}[b{i}]")
            last = f"b{i}" if i else "s0"
            elapsed += frames
        temp = out.with_suffix(".part.mp4")
        ffmpeg([*args, "-filter_complex_threads", "2", "-filter_complex", ";".join(filters),
                "-map", f"[{last}]", "-frames:v", str(elapsed), *self._encode_args(num, den), str(temp)],
               self.ffmpeg_bin)
        temp.replace(out)
        return out

    def _encode_args(self, fps_num: int, fps_den: int) -> list[str]:
        return [
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "17",
            "-g",
            str(max(2, round(fps_num / fps_den * 2))),
            "-keyint_min",
            str(max(1, round(fps_num / fps_den))),
            "-sc_threshold",
            "0",
            "-pix_fmt",
            "yuv420p",
            "-color_range", "tv",
            "-an",
        ]

    def _normalize(
        self,
        clip: Clip,
        asset: AssetMeta,
        out: Path,
        width: int,
        height: int,
        fps_num: int,
        fps_den: int,
        plan: RenderPlan,
    ) -> Path:
        if out.exists():
            return out
        fps = f"{fps_num}/{fps_den}"
        frames = _span_frames(clip.tl_start, clip.tl_dur, fps_num, fps_den)
        fades = _visual_fades(clip, fps_num, fps_den)
        tail = f",{fades}" if fades else ""
        focus = clip.camera.focus if clip.camera and not (asset.label or asset.rights) else (.5, .5)
        fx, fy = (min(1, max(0, v)) for v in focus)
        scale = (f"scale={width}:{height}:force_original_aspect_ratio=increase:out_range=tv,"
                 f"crop={width}:{height}:x='clip(iw*{fx}-ow/2,0,iw-ow)':"
                 f"y='clip(ih*{fy}-oh/2,0,ih-oh)',setsar=1")
        final = out
        out = out.with_suffix(".part.mp4")
        if asset.kind == "image":
            move = plan.motion and not (asset.label or asset.rights)
            if move and clip.camera and (clip.camera.motion != "hold" or clip.camera.zoom > 1):
                from va.media.camera import move_still
                encoder = self._encode_args(fps_num, fps_den)
                if fades:
                    encoder = ["-vf", f"format=yuv420p{tail}", *encoder]
                move_still(asset.path, clip.camera, (width, height), fps, frames,
                           encoder, self.ffmpeg_bin, out)
                return out.replace(final)
            if move and clip.camera is None:
                vf = (
                    f"scale={width * 2}:{height * 2}:force_original_aspect_ratio=increase:out_range=tv,"
                    f"crop={width * 2}:{height * 2},"
                    f"zoompan=z='min(1+0.0012*on,1.15)'"
                    f":x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2'"
                    f":d=1:s={width}x{height}:fps={fps},format=yuv420p"
                )
            else:
                vf = f"{scale},fps={fps},format=yuv420p"
            args = [
                "-loop",
                "1",
                "-framerate",
                fps,
                "-i",
                asset.path,
                "-vf",
                vf + tail,
                "-frames:v",
                str(frames),
                *self._encode_args(fps_num, fps_den),
                str(out),
            ]
        else:
            src_dur = ticks_to_sec(clip.src_dur)
            vf = (f"setpts=(PTS-STARTPTS)/{clip.speed},{scale},fps={fps},"
                  "tpad=stop_mode=clone:stop=2,format=yuv420p")
            args = [
                "-ss",
                f"{ticks_to_sec(clip.src_in):.6f}",
                "-t",
                f"{src_dur:.6f}",
                "-i",
                asset.path,
                "-vf",
                vf + tail,
                "-frames:v",
                str(frames),
                *self._encode_args(fps_num, fps_den),
                str(out),
            ]
        ffmpeg(args, self.ffmpeg_bin)
        return out.replace(final)

    def _black_gap(
        self,
        out: Path,
        frames: int,
        width: int,
        height: int,
        fps_num: int,
        fps_den: int,
    ) -> Path:
        if out.exists():
            return out
        fps = f"{fps_num}/{fps_den}"
        ffmpeg(
            [
                "-f",
                "lavfi",
                "-i",
                f"color=c=black:s={width}x{height}:r={fps}",
                "-frames:v",
                str(frames),
                *self._encode_args(fps_num, fps_den),
                str(out),
            ],
            self.ffmpeg_bin,
        )
        return out

    def _concat(self, segments: list[Path], out: Path) -> Path:
        listing = out.with_suffix(".txt")
        folder = listing.parent.absolute()
        listing.write_text("".join(_concat_entry(p.absolute(), folder) for p in segments),
                           encoding="utf-8", newline="\n")
        ffmpeg(
            ["-f", "concat", "-safe", "0", "-i", listing.as_posix(), "-c", "copy", str(out)],
            self.ffmpeg_bin,
        )
        return out

    # ------------------------------------------------------------------
    # stage C: overlays
    # ------------------------------------------------------------------
    def _render_overlays(
        self, tl: Timeline, work: Path, width: int, height: int
    ) -> list[Overlay]:
        items: list[Overlay] = []
        def add(image, path, start, end):
            box = image.getbbox()
            if box is None:
                return
            x, y, right, bottom = box
            x, y = x & ~1, y & ~1  # even chroma grid for YUV420
            textrender.save_png(image.crop((x, y, right + (right % 2), bottom + (bottom % 2))), path)
            items.append((path, (start, end), (x, y)))

        for _track, clip in tl.overlay_clips():
            if clip.kind != "title" or not clip.text:
                continue
            style = clip.style or TextStyle()
            image = textrender.render_title(clip.text, style, width, height)
            path = work / f"ov_{clip.id}{OVERLAY_EXT}"
            add(image, path, clip.tl_start, clip.tl_start + clip.tl_dur)

        if tl.captions.enabled and tl.captions.burn_in:
            for cue in tl.captions.cues:
                image = textrender.render_caption(cue.text, tl.captions.style, width, height)
                path = work / f"cue_{cue.id}{OVERLAY_EXT}"
                add(image, path, cue.start, cue.end)
        items.sort(key=lambda item: item[1][0])
        return items

    # ------------------------------------------------------------------
    # audio
    # ------------------------------------------------------------------
    def _mix_audio(self, tl: Timeline, assets: dict[str, AssetMeta], work: Path, total: int) -> Path:
        out = work / "mix.wav"
        total_s = ticks_to_sec(total)
        foreground: list[Clip] = []
        voices: dict[str, list[Clip]] = {}
        music: list[Clip] = []
        for track, clip in tl.audio_clips():
            if track.muted or clip.muted:
                continue
            if clip.kind == "music":
                music.append(clip)
            else:
                foreground.append(clip)
                if track.type == "voice" and clip.kind == "voice":
                    voices.setdefault(track.id, []).append(clip)
        if not music:
            return self._mix_clips(foreground, assets, out, total)

        # Only clips with the same sidechain and requested attenuation can
        # share a stem. Leave dry music and missing/muted sidechains untouched.
        groups: dict[tuple[str, float], list[Clip]] = {}
        for clip in music:
            duck = clip.duck
            key = ("", 0.)
            if duck and duck.under in voices and math.isfinite(duck.db) and duck.db < 0:
                key = (duck.under, duck.db)
            groups.setdefault(key, []).append(clip)

        stems = []
        activity: dict[str, np.ndarray] = {}
        if foreground:
            stems.append(self._mix_clips(foreground, assets, work / "voice.wav", total))
        for i, ((under, db), group) in enumerate(groups.items()):
            path = work / ("music.wav" if len(groups) == 1 else f"music_{i}.wav")
            self._mix_clips(group, assets, path, total)
            if db < 0:
                if under not in activity:
                    spoken = voices[under]
                    side = stems[0] if len(spoken) == len(foreground) else self._mix_clips(
                        spoken, assets, work / f"sidechain_{i}.wav", total)
                    activity[under] = _speech_activity(side)
                _duck_music(path, activity[under], db)
            stems.append(path)

        args = [arg for path in stems for arg in ("-i", str(path))]
        inputs = "".join(f"[{i}:a]" for i in range(len(stems)))
        mix = f"{inputs}amix=inputs={len(stems)}:duration=longest:normalize=0[a]"
        ffmpeg([*args, "-filter_complex", mix, "-map", "[a]", "-t", f"{total_s:.6f}",
                "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(out)], self.ffmpeg_bin)
        return out

    def _mix_clips(
        self,
        clips: list[Clip],
        assets: dict[str, AssetMeta],
        out: Path,
        total: int,
    ) -> Path:
        total_s = ticks_to_sec(total)
        args: list[str] = ["-f", "lavfi", "-t", f"{total_s:.6f}", "-i", "anullsrc=r=48000:cl=stereo"]
        filters = ["[0:a]anull[base]"]
        labels = ["[base]"]
        for index, clip in enumerate(clips, start=1):
            asset = assets[clip.asset_id]  # type: ignore[index]
            args += [
                "-ss",
                f"{ticks_to_sec(clip.src_in):.6f}",
                "-t",
                f"{ticks_to_sec(clip.src_dur):.6f}",
                "-i",
                asset.path,
            ]
            delay_ms = round(ticks_to_sec(clip.tl_start) * 1000)
            chain = [
                f"atrim=0:{ticks_to_sec(clip.tl_dur):.6f}",
                "asetpts=PTS-STARTPTS",
                f"volume={clip.gain_db}dB",
            ]
            if clip.fade_in:
                chain.append(f"afade=t=in:st=0:d={ticks_to_sec(clip.fade_in):.6f}")
            if clip.fade_out:
                start = ticks_to_sec(clip.tl_dur - clip.fade_out)
                chain.append(f"afade=t=out:st={start:.6f}:d={ticks_to_sec(clip.fade_out):.6f}")
            chain.append(f"adelay={delay_ms}|{delay_ms}")
            label = f"[a{index}]"
            filters.append(f"[{index}:a]" + ",".join(chain) + label)
            labels.append(label)

        mixed_inputs = "".join(labels)
        amix = f"amix=inputs={len(labels)}:duration=first:normalize=0"
        filters.append(f"{mixed_inputs}{amix},apad[aout]")
        ffmpeg(
            args
            + [
                "-filter_complex",
                ";".join(filters),
                "-map",
                "[aout]",
                "-t",
                f"{total_s:.6f}",
                "-ar",
                "48000",
                "-ac",
                "2",
                "-c:a",
                "pcm_s16le",
                str(out),
            ],
            self.ffmpeg_bin,
        )
        return out

    # ------------------------------------------------------------------
    # loudness
    # ------------------------------------------------------------------
    def _loudness_pass1(self, audio: Path, tl: Timeline) -> dict:
        target = tl.loudness
        try:
            proc = capture_text(
                [
                    self.ffmpeg_bin,
                    "-hide_banner",
                    "-i",
                    str(audio),
                    "-af",
                    f"loudnorm=I={target.target_lufs}:TP={target.true_peak_db - 0.5}:LRA={target.lra}:print_format=json",
                    "-f",
                    "null",
                    "-",
                ],
            )
        except OSError:
            return {}
        matches = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", proc.stderr, re.S)
        if not matches:
            return {}
        try:
            data = json.loads(matches[-1])
        except json.JSONDecodeError:
            return {}
        measured = {
            "input_i": data.get("input_i"),
            "input_tp": data.get("input_tp"),
            "input_lra": data.get("input_lra"),
            "input_thresh": data.get("input_thresh"),
            "target_offset": data.get("target_offset"),
        }
        try:
            if not math.isfinite(float(measured["input_i"])) or float(measured["input_i"]) < -70:
                return {}
        except (TypeError, ValueError):
            return {}
        return measured

    def _encode_audio(self, audio: Path, out: Path, tl: Timeline, total: int, measured: dict) -> list[dict]:
        """Check decoded AAC before muxing. Lossy encoding can create new peaks."""
        target = tl.loudness
        if measured:
            loud = (
                f"loudnorm=I={target.target_lufs}:TP={target.true_peak_db - 0.5}:LRA={target.lra}"
                f":measured_I={measured['input_i']}:measured_TP={measured['input_tp']}"
                f":measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}"
                f":offset={measured['target_offset']}:linear=true"
            )
            # FFmpeg treats measured_LRA=0 as missing and switches to dynamic
            # mode. Preserve a single gesture when the peak allows fixed gain.
            gain = target.target_lufs - float(measured["input_i"])
            if (float(measured["input_lra"]) == 0
                    and float(measured["input_tp"]) + gain <= target.true_peak_db - .5):
                loud = f"volume={gain:.6f}dB"
        else:
            # Leave silence untouched for the normal QC checks.
            loud = "anull"

        checks = []
        trim = reserve = 0.
        for _ in range(4):
            filters = [loud]
            codec = ["-b:a", "256k"]
            if checks:
                # Reprocess the PCM mix, never the lossy attempt. Catch intersample
                # peaks at 4x and compensate lookahead so sound stays on the cut.
                limit = 10 ** (max(-24., target.true_peak_db - reserve) / 20)
                filters += ["aresample=192000", f"volume={trim:.6f}dB",
                            f"alimiter=limit={limit:.8f}:level=false:latency=true"]
                # Perceptual noise substitution can recreate peaks in transients.
                codec = ["-b:a", "320k", "-aac_pns", "0"]
            filters.append("aresample=48000")
            ffmpeg(["-i", str(audio), "-af", ",".join(filters), "-t", f"{ticks_to_sec(total):.6f}",
                    "-c:a", "aac", *codec, "-ar", "48000", "-fflags", "+bitexact",
                    "-flags:a", "+bitexact", str(out)], self.ffmpeg_bin)
            if not measured or not (decoded := self._loudness_pass1(out, tl)):
                break
            lufs, peak = float(decoded["input_i"]), float(decoded["input_tp"])
            checks.append({"lufs": lufs, "true_peak": peak})
            error = target.target_lufs - lufs
            if peak <= target.true_peak_db and abs(error) <= 1:
                break
            trim += error
            if not reserve or peak > target.true_peak_db:
                reserve += max(1., peak - target.true_peak_db + .5)
        return checks

    # ------------------------------------------------------------------
    # final encode
    # ------------------------------------------------------------------
    def _finish(
        self,
        base_video: Path,
        overlays: list[Overlay],
        audio: Path,
        out_path: Path,
        total: int,
        tl: Timeline,
        plan: RenderPlan,
    ) -> None:
        total_s = ticks_to_sec(total)
        # All segments have a common pixel format. Rebuilding the overlay graph on
        # a transition between dissimilar source metadata can lose buffered frames.
        args: list[str] = ["-reinit_filter", "0", "-i", str(base_video)]
        # Each overlay is a looped still (-loop 1, no -t) cut off by the base video
        # (shortest=1) and shown only inside its window.
        # Shifting finite streams with setpts can cause large buffers. A single
        # frame with eof_action=repeat can disappear before a late caption starts.
        for path, _span, _origin in overlays:
            args += ["-loop", "1", "-framerate", f"{tl.format.fps.num}/{tl.format.fps.den}", "-i", str(path)]
        args += ["-i", str(audio)]

        audio_index = len(overlays) + 1
        filters = ["[0:v]format=yuv420p[v0]"]
        last = "v0"
        for index, (_path, (start, end), (x, y)) in enumerate(overlays, start=1):
            filters.append(f"[{index}:v]format=rgba[o{index}]")
            filters.append(
                f"[{last}][o{index}]overlay={x}:{y}:shortest=1:enable='gte(t,{ticks_to_sec(start):.6f})*lt(t,"
                f"{ticks_to_sec(end):.6f})'[v{index}]"
            )
            last = f"v{index}"

        args += [
            "-filter_complex",
            ";".join(filters),
            "-map",
            f"[{last}]",
            "-map",
            f"{audio_index}:a",
            "-t",
            f"{total_s:.6f}",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast" if plan.proxy else plan.preset,
            "-crf",
            str(21 if plan.proxy else plan.crf),
            "-pix_fmt",
            "yuv420p",
            "-fps_mode:v", "cfr",
            "-r:v", f"{tl.format.fps.num}/{tl.format.fps.den}",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            "-fflags",
            "+bitexact",
            "-flags:v",
            "+bitexact",
            str(out_path),
        ]
        ffmpeg(args, self.ffmpeg_bin)

    def _ffmpeg_version(self) -> str:
        try:
            proc = capture_text([self.ffmpeg_bin, "-version"])
            return proc.stdout.splitlines()[0] if proc.stdout else "unknown"
        except OSError:
            return "unknown"
