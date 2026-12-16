"""Plan + sourced visuals -> timeline (the M3 -> M4 bridge, deterministic).

Each plan line becomes one base-track clip:
  user video       -> video clip with the line's in/out
  user image       -> image clip (renderer adds slow motion)
  retrieved/generated file -> new asset (origin recorded) + clip
Optional audio:
  voice  {line_id: AssetMeta}  -> a voice clip per line; the line lasts at least as long as its voice
  music  AssetMeta             -> one music bed under the whole film, faded and ducked
Captions follow the take; rights metadata stays on the adopted asset.
"""

from __future__ import annotations

from pathlib import Path

from va.agent.finishing import voice_range
from va.analysis.assets import AssetCard
from va.core.models import AssetMeta, Camera, CaptionStyle, Clip, Duck, Fps, Format, Timeline, Track
from va.core.time import sec_to_ticks
from va.media.probe import probe

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}


def _asset_from_file(asset_id: str, path: Path) -> AssetMeta:
    # absolute: a saved project is reloaded relative to its own folder, not the cwd
    path = Path(path).resolve()
    if path.suffix.lower() in IMAGE_EXT:
        return AssetMeta(id=asset_id, path=str(path), kind="image")
    return probe(path).to_asset(asset_id)


MIN_SPEED = 0.5  # slower than half speed looks broken; a shorter source leaves a gap instead


def _fit(clip: Clip, slot: int, *, real_time: bool = False) -> Clip:
    """A video source shorter than its line is slowed down to fill the line.

    The line's length is set by its voice; if the picture ended early the next line's
    picture would start under this line's voice (and the two voice clips would overlap).
    Below MIN_SPEED the clip keeps half speed and the rest of the slot stays black, which
    QC reports, instead of corrupting the timeline."""
    src = clip.src_dur
    if 0 < src < slot and not real_time:
        clip.speed = max(MIN_SPEED, src / slot)
    return clip


def assemble(plan: dict, sourcing: dict, cards: list[AssetCard],
             width: int = 1920, height: int = 1080, fps: int = 25,
             voice: dict[str, AssetMeta] | None = None, music: AssetMeta | None = None,
             gap_sec: float = 0.0) -> tuple[Timeline, dict[str, AssetMeta], list[str]]:
    from va.media.captions import cues_for_line, hold_for_reading
    by_card = {c.id: c for c in cards}
    filled = {r["id"]: r for r in sourcing.get("lines") or []}
    assets: dict[str, AssetMeta] = {}
    credits: list[str] = []

    tl = Timeline(project_id="animatic", format=Format(width=width, height=height, fps=Fps(num=fps)))
    portrait = width < height
    tl.captions.style = CaptionStyle(font_size=56 if portrait else 44, stroke_width=2,
            background="#00000000", pos_y=.805 if portrait else .905,
            max_chars_per_line=15 if width <= height else 22)
    video = Track(id="v1", type="video")
    voice_track = Track(id="a1", type="voice")
    voice = voice or {}
    gap = sec_to_ticks(gap_sec)
    cursor = 0
    for line in plan.get("lines") or []:
        lid = line["id"]
        dur = sec_to_ticks(float(line.get("est_sec") or 3.0))
        vo = voice.get(lid)
        vo_in, vo_out = voice_range(vo) if vo and vo.duration_ticks > 0 else (0, 0)
        speech = vo_out - vo_in
        delay = sec_to_ticks(float(line.get("voice_delay_s") or 0)) if speech else 0
        tail = sec_to_ticks(float(line.get("voice_tail_s") or 0)) if speech else 0
        if speech:
            dur = max(dur, delay + speech + sec_to_ticks(0.2) - tail)
        v = line.get("visual") or {}
        res = filled.get(lid, {})

        if (res.get("origin") != "insert" and v.get("type") == "user" and v.get("asset") in by_card
                and by_card[v["asset"]].kind in ("image", "video")):
            card = by_card[v["asset"]]
            if card.id not in assets:
                assets[card.id] = _asset_from_file(card.id, Path(card.path))
            meta = assets[card.id]
            if meta.kind == "image":
                clip = Clip(id=f"c_{lid}", kind="image", asset_id=card.id, src_in=0, src_out=dur,
                            tl_start=cursor, tl_dur_ticks=dur)
            else:
                a = sec_to_ticks(float(v.get("in") or 0))
                b = min(a + dur, meta.duration_ticks or a + dur,
                        sec_to_ticks(float(v["out"])) if v.get("out") else a + dur)
                clip = _fit(Clip(id=f"c_{lid}", kind="video", asset_id=card.id, src_in=a, src_out=b, tl_start=cursor), dur,
                            real_time=bool(plan.get("real_time")))
        elif res.get("path"):
            aid = f"s_{lid}"
            meta = _asset_from_file(aid, Path(res["path"]))
            meta.generator = str(res.get("generator") or "")
            meta.rights = res.get("rights") or {}
            meta.label = str(res.get("label") or "")
            assets[aid] = meta
            if meta.kind == "image":
                clip = Clip(id=f"c_{lid}", kind="image", asset_id=aid, src_in=0, src_out=dur,
                            tl_start=cursor, tl_dur_ticks=dur)
            else:
                a = sec_to_ticks(float(res.get("in") or 0))
                b = min(a + dur, meta.duration_ticks or a + dur)
                clip = _fit(Clip(id=f"c_{lid}", kind="video", asset_id=aid, src_in=a, src_out=b, tl_start=cursor), dur,
                            real_time=bool(plan.get("real_time")))
            if res.get("rights"):
                credits.append(f"{lid}: {res['rights'].get('attribution')} — {res['rights'].get('page')}")
        else:
            cursor += dur + gap  # leave a hole; renderer fills black and QC will flag it
            continue

        clip.transition = "dissolve" if line.get("transition") == "dissolve" else "cut"
        if isinstance(line.get("camera"), dict) and not (meta.rights or meta.label or meta.generator):
            clip.camera = Camera.model_validate(line["camera"])
        video.clips.append(clip)
        if vo and speech:
            assets[vo.id] = vo
            fade = min(speech // 4, sec_to_ticks(.008))
            voice_track.clips.append(Clip(id=f"vo_{lid}", kind="voice", asset_id=vo.id, src_in=vo_in,
                                          src_out=vo_out, tl_start=cursor + delay + sec_to_ticks(.1),
                                          fade_in=fade, fade_out=fade))
        text = (line.get("caption") or line.get("narration") or "").strip()
        # Only an adopted headline is guaranteed to be printed. Avoid a
        # second copy from automatic narration captions, keeping explicit
        # captions and differences such as a qualification or a number.
        headline = str(res.get("headline") or "").strip()
        if headline and not line.get("caption") and text.rstrip("。") == headline.rstrip("。"):
            text = ""
        is_card = (meta.generator in ("text_card", "quote_card") or res.get("status") == "fallback"
                   or (not meta.generator and v.get("type") in ("text_card", "quote_card")))
        if text and not is_card:
            first = cursor + delay + sec_to_ticks(.1) if speech else cursor + min(sec_to_ticks(.2), dur // 4)
            last = first + speech if speech else cursor + dur
            cues = cues_for_line(lid, text, first, last, tl.captions.style, vo, source_in=vo_in)
            # In an L-cut the previous voice owns the lead-in. Only use the
            # interval reserved for this line, including its own voice tail.
            limit = max(last, cursor + min(dur, clip.tl_dur) + tail)
            hold_for_reading(cues, cursor + delay, limit)
            tl.captions.cues.extend(cues)
        cursor += dur + gap

    tracks = [video, Track(id="v2", type="overlay", z=10)]
    if voice_track.clips:
        tracks.append(voice_track)
    if music is not None and music.duration_ticks > 0:
        assets[music.id] = music
        tracks.append(Track(id="a2", type="music", clips=[Clip(
            id="m1", kind="music", asset_id=music.id, src_in=0, src_out=min(cursor, music.duration_ticks),
            tl_start=0, gain_db=-20, fade_in=sec_to_ticks(1.0), fade_out=sec_to_ticks(1.5),
            duck=Duck(under="a1", db=-12) if voice_track.clips else None)]))
    tl.tracks = tracks
    tl.compute_duration()
    if any("cutaways" in line for line in plan.get("lines", [])):
        from va.agent.cutaways import attach_cutaways
        attach_cutaways(tl, plan)
    return tl, assets, credits
