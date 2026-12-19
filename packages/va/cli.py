"""Command line interface for openDEO."""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from va import activity
from va.core.digest import timeline_digest
from va.core.models import AssetMeta, Timeline
from va.core.ops import OpContext, apply_ops
from va.media.contact import contact_sheet
from va.media.probe import probe
from va.media.render import Renderer, RenderPlan
from va.qc.runner import run_qc
from va.sourcing import DEFAULT_VISUAL_BUDGET_CNY


def load_project(path: str | Path) -> tuple[Timeline, dict[str, AssetMeta], Path]:
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    base = path.parent
    timeline = Timeline.model_validate(data["timeline"])
    assets: dict[str, AssetMeta] = {}
    for key, value in data.get("assets", {}).items():
        value = dict(value)
        asset_path = Path(value["path"])
        if not asset_path.is_absolute():
            value["path"] = str((base / asset_path).resolve())
        assets[key] = AssetMeta.model_validate(value)
    return timeline, assets, path


def save_project(path: Path, timeline: Timeline, assets: dict[str, AssetMeta]) -> None:
    payload = {
        "project_id": timeline.project_id,
        "timeline": timeline.model_dump(),
        # absolute paths: load_project resolves relative ones against the project's folder,
        # so a cwd-relative path (e.g. from TTS or sourcing) would be joined twice
        "assets": {k: v.model_dump() | {"path": str(Path(v.path).resolve())} for k, v in assets.items()},
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _cmd_probe(args) -> int:
    info = probe(args.path)
    print(json.dumps(info.__dict__, ensure_ascii=False, indent=2))
    return 0


def _cmd_render(args) -> int:
    timeline, assets, _ = load_project(args.project)
    missing = [
        c.asset_id
        for _t, c in timeline.video_clips()
        if c.asset_id and c.asset_id not in assets
    ]
    if missing:
        print(f"missing assets: {sorted(set(missing))}", file=sys.stderr)
        return 2
    renderer = Renderer(args.workdir or str(Path(args.out).parent / "work"))
    activity.step("export")
    result = renderer.render(
        timeline,
        assets,
        args.out,
        RenderPlan(
            proxy=args.proxy,
            crf=args.crf,
            preset=args.preset,
            motion=not args.no_motion,
        ),
    )
    print(
        json.dumps(
            {
                "out": str(result.path),
                "width": result.width,
                "height": result.height,
                "duration_s": round(result.duration_ticks / 90_000, 3),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _cmd_qc(args) -> int:
    timeline = None
    if args.timeline:
        timeline, _, _ = load_project(args.timeline)
    activity.step("quality")
    report = run_qc(args.video, timeline)
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    if args.strict and report.status == "fail":
        return 1
    return 0


def _cmd_contact(args) -> int:
    path = contact_sheet(args.video, args.out, count=args.count, cols=args.cols)
    print(path)
    return 0


def _cmd_digest(args) -> int:
    timeline, _, _ = load_project(args.project)
    print(timeline_digest(timeline))
    return 0


def _cmd_apply(args) -> int:
    timeline, assets, project_path = load_project(args.project)
    ops = json.loads(Path(args.ops).read_text(encoding="utf-8"))
    result = apply_ops(timeline, ops, OpContext(assets=assets), expected_version=args.version)
    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    if not result.ok:
        return 1
    out = Path(args.out) if args.out else project_path.with_name(project_path.stem + f".v{result.version}.json")
    save_project(out, result.timeline, assets)  # type: ignore[arg-type]
    print(f"wrote {out}")
    return 0


def _load_env(explicit: str | None) -> None:
    from va.agent.llm import load_env

    candidates = [Path(explicit)] if explicit else [Path(".env"), Path(__file__).resolve().parents[2] / ".env"]
    for candidate in candidates:
        if candidate.exists():
            load_env(candidate)
            return


def _cmd_understand(args) -> int:
    from va.agent.llm import OpenAICompatLLM
    from va.media.minimax import MiniMax
    from va.understand_pipeline import creative_document, run

    _load_env(args.env)
    llm = OpenAICompatLLM.from_env(max_tokens=40000, timeout=600)
    fast = OpenAICompatLLM.from_env(fast=True, max_tokens=16000)
    # compare step: strong model at low effort (52 s vs 90 s at medium on g06)
    intent = OpenAICompatLLM.from_env(max_tokens=40000, timeout=600, reasoning_effort="low")
    folder, out = Path(args.folder), Path(args.out)
    asr = None if args.no_asr or creative_document(folder.resolve(), out.resolve()) else MiniMax()
    result = run(folder, out, llm, fast_llm=fast, asr=asr,
                 skip_directions=args.no_directions, single_sample=args.single_sample, intent_llm=intent, notes=args.notes)
    print(json.dumps({"report": str(result["report"]), "questions": len(result["questions"]),
                      "directions": len((result["directions"] or {}).get("directions") or []),
                      "timings": result["timings"]}, ensure_ascii=False))
    return 0



def _cmd_answer(args) -> int:
    from va.answers import apply_answers

    answers = json.loads(Path(args.answers).read_text(encoding="utf-8"))
    summary = apply_answers(Path(args.run_dir), answers, user=args.user)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if summary["open_questions"]:
        print(f"{len(summary['open_questions'])} question(s) still open; rerun `va understand` to refresh the Brief "
              "and directions with your answers locked in.")
    return 1 if summary["unknown"] else 0


def _write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def _visual_provider(args):
    from va.media.minimax import MiniMax
    from va.sourcing.execute import AIBudget

    if not args.allow_paid:
        return None
    provider = MiniMax()
    provider.budget = AIBudget(args.max_ai_usd, max_cny=args.max_ai_cny)
    return provider


def picture_gaps(plan: dict, sourcing: dict, tl: Timeline) -> list[dict]:
    from va.core.time import sec_to_ticks

    clips = {clip.id: clip for _, clip in tl.video_clips()}
    rows = {row["id"]: row for row in sourcing["lines"]}
    gaps = []
    for line in plan["lines"]:
        lid = line["id"]
        row = rows.get(lid, {})
        shot = clips.get(f"c_{lid}")
        if not shot or shot.tl_dur < sec_to_ticks(line["est_sec"]) - 1 or row.get("status") in ("missing", "fallback"):
            gaps.append({"id": lid, "viewer_task": line.get("viewer_task"),
                         "reason": row.get("reason") or ("source too short" if shot else "missing picture"),
                         "needed_seconds": line["est_sec"]})
    return gaps


def _review_model():
    """Reserve room for a tool response on long multimodal reviews."""
    from va.agent.llm import MINIMAX_REGIONS, OpenAICompatLLM

    model = OpenAICompatLLM.from_env(max_tokens=16000, timeout=240)
    if (getattr(model, "model", "").lower() == "minimax-m4"
            and model.base_url.removesuffix("/v1") in MINIMAX_REGIONS.values()):
        # Review is iterative. M4 can consume an entire 16k turn before
        # requesting even the first frame page. Scope this to the review.
        model.reasoning_effort = "low"
        model.max_tokens = 24000
        model.timeout = 360
    return model


def _sequence_model():
    """Short, single-pass advisory read. Slow responses should not trigger resubmission."""
    from va.agent.llm import OpenAICompatLLM

    return OpenAICompatLLM.from_env(fast=True, max_tokens=3000, timeout=150, retries=0)


def _cmd_plan(args) -> int:
    from va.agent.assemble import assemble
    from va.agent.llm import OpenAICompatLLM
    from va.agent.planner import plan as make_plan, repair_visuals
    from va.analysis.assets import AssetCard
    from va.creative import is_creative
    from va.media.minimax import MiniMax
    from va.sourcing.execute import fill

    from va.agent.finishing import frame_size, sound_decisions, time_shots, score_timeline, credit_lines
    from va.sourcing.local import load_takes, picture_key, reuse_pictures
    from va.answers import brief_for_edit, chosen_direction

    run = Path(args.run_dir)
    if args.redraw and (not args.reuse_plan or not args.script_only or args.offline or args.reuse_sourcing):
        print("重画动画需要在线处理已有分镜，请使用 --reuse-plan --script-only。", file=sys.stderr)
        return 2
    if args.reuse_sourcing:
        args.reuse_plan = True
    if args.offline:
        args.allow_paid = False
        args.no_review = True
        args.reuse_plan = True
    else:
        _load_env(args.env)

    dirs = json.loads((run / "directions.json").read_text(encoding="utf-8"))
    chosen = chosen_direction(run)
    if args.direction == "auto":
        want = dirs.get("recommended")
        print(f"direction: {want} (delegated with --direction auto)")
    elif args.direction:
        want = args.direction
    elif chosen:
        want = chosen["id"]
    else:
        # G1 is a gate: the film's direction is the user's call (contract C5)
        print("no direction chosen yet. Open report.html, answer the questions and pick a direction, then:\n"
              f"  va answer {run} answers.json\n"
              "or let the system choose: va plan ... --direction auto", file=sys.stderr)
        return 2
    direction = next((d for d in dirs.get("directions") or [] if d.get("id") == want), None)
    if direction is None:
        print(f"direction {want!r} not found", file=sys.stderr)
        return 1
    brief = brief_for_edit(run)
    cards = []
    base = run.resolve()
    for path in sorted((run / "cards").glob("a*.json"), key=lambda p: int(p.stem[1:])):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("error") or (data.get("kind") == "doc" and is_creative(base, data.get("path"))):
            continue
        cards.append(AssetCard.from_dict(data))
    if not args.reuse_plan:
        from va.analysis.shots import FRAME_SAMPLING
        from va.understand_pipeline import _cached_card

        for index, card in enumerate(cards):
            if card.kind != "video" or (card.meta.get("frame_sampling") == FRAME_SAMPLING
                                        and card.preview and Path(card.preview).is_file()):
                continue
            # Rewriting an old board can bypass understand. Upgrade only
            # matching source files locally, preserving the previous analysis.
            if not card.id[1:].isdecimal() or not card.id.startswith("a"):
                continue
            cache = run / "cards" / f"{card.id}.json"
            refreshed = _cached_card(cache, Path(card.path), run / "work" / card.id)
            if refreshed:
                cards[index] = refreshed
                _write_json(cache, refreshed.to_dict())
    out = run / "m3"
    out.mkdir(exist_ok=True)
    saved_plan = out / "plan.json"
    previous = None
    if args.reuse_plan:
        if not saved_plan.is_file():
            print(f"Missing plan: {saved_plan}", file=sys.stderr)
            return 2
        plan = json.loads(saved_plan.read_text(encoding="utf-8"))
        if not args.no_review and not args.script_only:
            from va.agent.review import load_previous_review

            previous = load_previous_review(out)
        if plan.get("direction_id") and plan["direction_id"] != want:
            print("Saved plan belongs to another direction. Generate a new plan.", file=sys.stderr)
            return 2
        if args.redraw:
            # Repaint only the empty shots on the fork. Never run sourcing, TTS
            # or the director here, even when the project permits paid video.
            from va.agent import illustration
            from va.agent.planner import art_direction, story_question

            if (story_question(plan) or not illustration.allowed(brief)
                    or not any(illustration.can_redraw(row) for row in plan.get("lines", []))):
                print("请先确认当前需要重画的镜头。", file=sys.stderr)
                return 2
            artist = OpenAICompatLLM.from_env(fast=True, max_tokens=24000, timeout=300, retries=1)
            lead = (OpenAICompatLLM.from_env(max_tokens=24000, timeout=480, retries=0)
                    if any((r["visual"].get("illustration") or {}).get("method") == "program"
                           for r in plan["lines"] if illustration.can_redraw(r)) else artist)
            # A failed redraw is diagnostic data, never a replacement for the
            # user's saved plan. The artist also checks the exact brief hash.
            attempt_file = out / "drawing_attempt.json"
            if attempt_file.is_file() and not attempt_file.is_symlink() and attempt_file.stat().st_size <= 4_000_000:
                try:
                    attempts = json.loads(attempt_file.read_text("utf-8")).get("art_studies", [])
                    for study in attempts:
                        if (isinstance(study, dict) and study.get("status") == "unfinished"
                                and study.get("brief_sha256") and (study.get("candidate") or study.get("still"))
                                and study not in plan.get("art_studies", [])):
                            plan.setdefault("art_studies", []).append(study)
                except (ValueError, TypeError, AttributeError, OSError):
                    pass
            previous_studies = len(plan.get("art_studies", []))
            if not illustration.redraw(artist, plan, frame_size(brief, direction),
                                       program_llm=lead, direction=art_direction(brief, direction),
                                       fixed_camera=illustration.fixed_camera(brief)):
                attempts = plan.get("art_studies", [])[previous_studies:]
                if attempts:
                    _write_json(out / "drawing_attempt.json", {"art_studies": attempts})
                print("重画动画失败。", file=sys.stderr)
                return 2
            _write_json(saved_plan, plan)
            if plan.get("story"):
                _write_json(out / "story.json", plan["story"])
            return 0
        _apply_generation_limits(plan, brief)
    else:
        llm = OpenAICompatLLM.from_env(max_tokens=40000, timeout=900)
        estimate_first = args.script_only and args.estimate_first
        plan = make_plan(llm, direction, brief, cards, allow_ai=args.allow_paid, directed=True,
                         sequence_llm=_sequence_model(),
                         art_llm=OpenAICompatLLM.from_env(fast=True, max_tokens=24000, timeout=300, retries=1),
                         max_ai_usd=None if estimate_first else args.max_ai_usd,
                         max_ai_cny=None if estimate_first else args.max_ai_cny)
    if not plan.get("lines"):
        print("Empty plan", file=sys.stderr)
        return 2
    if args.reuse_plan:
        # The locked user request may have changed since the board was drawn.
        from va.agent.illustration import wordless_original

        plan.pop("wordless_art", None)
        if not cards and wordless_original(brief):
            plan["wordless_art"] = True
    plan["direction_id"] = want
    size = frame_size(brief, direction)
    plan["frame_size"] = list(size)
    if "music" not in plan:
        plan["music"] = direction.get("music") or {}
    sound_decisions(plan, brief)
    if args.reuse_plan and not args.reuse_sourcing:
        # Explicit cache reuse must preserve the original picture key and
        # never re-source any shot, even when repairing a previous cut.
        repair_visuals(plan)
    if args.script_only:
        _write_json(saved_plan, plan)
        if plan.get("story"):
            _write_json(out / "story.json", plan["story"])
        print(f"Wrote {saved_plan}. Review it, then use --reuse-plan for production.")
        return 0
    try:
        inserts, voice = load_takes(args.inserts, plan, not args.no_sound)
    except (ValueError, OSError) as exc:
        print(f"Invalid inserts: {exc}", file=sys.stderr)
        return 2
    if not args.offline and not args.reuse_sourcing:
        from va.agent.production import production_issue
        from va.sourcing.execute import AIBudget

        budget = (AIBudget(args.max_ai_usd, max_cny=args.max_ai_cny) if args.allow_paid
                  else AIBudget(max_cny=0))
        issue = production_issue(plan, cards, brief, budget=budget, sound=not args.no_sound,
                                 inserts=inserts, voice=voice, tts=not args.no_tts)
        if issue:
            _write_json(saved_plan, plan)
            print(issue["message"], file=sys.stderr)
            print("production check:", issue["code"], file=sys.stderr)
            return 2
    spoken = [ln for ln in plan["lines"] if (ln.get("narration") or "").strip()]
    todo = [ln for ln in spoken if ln["id"] not in voice]
    if todo and not args.no_sound and not args.no_tts:
        from va.media.sound import narrate

        activity.step("narration")
        try:
            synth = None if args.offline or args.reuse_sourcing else MiniMax()
            voice.update(narrate({"lines": todo}, out / "voice", synth, genre_key=plan.get("playbook", "explainer")))
        except Exception as exc:  # captions remain readable if the TTS service is down
            print(f"narration skipped: {exc}", file=sys.stderr)
    # Round real-time footage down within its selected source window.
    # Rounding up by even a fraction of a frame would silently disable live audio.
    from va.agent.finishing import align_live_ranges

    align_live_ranges(plan, cards, voice)
    time_shots(plan, voice)
    plan["unvoiced"] = [ln["id"] for ln in spoken if ln["id"] not in voice]
    if plan["unvoiced"] and not args.no_sound:
        print(f"Draft only, missing narration: {plan['unvoiced']}", file=sys.stderr)
    _write_json(saved_plan, plan)
    if plan.get("story"):
        _write_json(out / "story.json", plan["story"])
    print(f"plan: {len(plan['lines'])} shots, {plan['total_s']}s, {size[0]}x{size[1]}, "
          f"{len(plan.get('issues') or [])} issues, {len(voice)}/{len(spoken)} voiced")

    if not args.offline and not args.reuse_sourcing:
        # Speech changes the final shot lengths. Recheck every primary request
        # against the same consent before any parallel purchases can start.
        issue = production_issue(plan, cards, brief, budget=budget, sound=not args.no_sound,
                                 inserts=inserts, voice=voice, tts=False)
        if issue:
            print(issue["message"], file=sys.stderr)
            print("production check:", issue["code"], file=sys.stderr)
            return 2
    activity.step("visuals")
    user_images = {c.id: c.path for c in cards if c.kind == "image"}
    paid = None
    saved = out / "sourced" / "sourcing.json"
    key = picture_key(plan, cards)
    fast = None
    if args.reuse_sourcing:
        sourcing = reuse_pictures(saved, key, inserts)
        if sourcing is None:
            print("No matching, complete sourcing cache. Rerun without --reuse-sourcing or use --offline.",
                  file=sys.stderr)
            return 2
    else:
        if not args.offline:
            fast = OpenAICompatLLM.from_env(fast=True, max_tokens=8000)
        paid = _visual_provider(args)
        art_options = {}
        if paid and any(r["visual"].get("overlay_method") for r in plan["lines"]):
            art_options["program_llm"] = OpenAICompatLLM.from_env(max_tokens=24000, timeout=480, retries=0)
            if args.reuse_plan:
                art_options["retry_picture_key"] = key
        sourcing = fill(plan, out / "sourced", llm=fast, allow_paid=args.allow_paid, minimax=paid,
                        user_images=user_images, inserts=inserts, offline=args.offline, **art_options)
        sourcing["picture_key"] = key
    _write_json(saved, sourcing)
    print("sourcing:", sourcing["summary"])

    activity.step("assemble")
    tl, assets, _ = assemble(plan, sourcing, cards, width=size[0], height=size[1], voice=voice)
    _write_json(saved_plan, plan)  # includes any rejected excerpt requests
    gaps = picture_gaps(plan, sourcing, tl)
    _write_json(out / "visual_gaps.json", gaps)
    if gaps:
        # Offline and explicit cache reuse skip the normal preflight.
        from va.agent.production import illustration_issue

        if issue := illustration_issue(plan["lines"], [gap["id"] for gap in gaps]):
            print(issue["message"], file=sys.stderr)
            print("production check:", issue["code"], file=sys.stderr)
            return 2
        print(f"{len(gaps)} unusable shot(s). See {out / 'visual_gaps.json'}. "
              "Supply --inserts takes.json with --reuse-plan --reuse-sourcing to resume.", file=sys.stderr)
        return 2
    warnings = []
    if not args.no_sound:
        activity.step("sound")
        user_music = {c.id: c.path for c in cards if c.kind == "audio"}
        warnings = score_timeline(tl, assets, plan, out / "sound", user_music=user_music)
    tl.intentional_silence = not tl.audio_clips() and (args.no_sound or plan.get("intentional_silence") is True)
    _write_json(out / "sound_warnings.json", warnings)
    for warning in warnings:
        print(warning, file=sys.stderr)
    save_project(out / "animatic.json", tl, assets)
    if not args.no_render and not args.no_review:
        from functools import partial

        from va.agent.review import review
        from va.sourcing.execute import fill_line

        vision = _review_model()
        refill = partial(fill_line, llm=fast, allow_paid=args.allow_paid, minimax=paid, user_images=user_images)
        if args.reuse_sourcing:
            refill = None  # an explicit reuse must never start another search or generation
        activity.step("review")
        rv = review(vision, plan, sourcing, tl, assets, Renderer(work_root=out / "work"), out / "review",
                    fill_line=refill, max_turns=args.review_turns, previous_review=previous,
                    scope={ln["id"] for ln in plan["lines"]} - set(inserts) if inserts else None,
                    brief={k: {"value": f.value, "locked": f.locked} for k, f in brief.fields.items()})
        tl, assets = rv.timeline, rv.assets
        if paid is not None:
            sourcing["ai_spend"] = paid.budget.report()
            _write_json(saved, sourcing)
        summary = _write_review(out, rv)
        print(f"review: {rv.status} in {rv.turns} turns, {rv.ops_calls} op batches, "
              f"{len(rv.resourced)} line(s) re-sourced, {len(rv.questions)} question(s) for you")
        if summary:
            print(f"  {summary[:300]}")
        save_project(out / "animatic.json", tl, assets)
    (out / "credits.txt").write_text("\n".join(credit_lines(tl, assets)), encoding="utf-8")
    if not args.no_render:
        activity.step("export")
        result = Renderer(work_root=out / "work").render(tl, assets, out / "animatic.mp4", RenderPlan(proxy=not args.full))
        activity.step("quality")
        report = run_qc(result.path, tl)
        contact_sheet(result.path, out / "animatic_contact.jpg")
        (out / "qc.json").write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"animatic: {result.path} ({result.duration_ticks / 90000:.1f}s) qc={report.status}")
        _review_file(run)
        if report.status == "fail":
            return 1
    return 0


def _apply_generation_limits(plan, brief) -> None:
    """Older saved boards predate per-medium limits. Keep all existing exclusions."""
    from va.agent.illustration import fixed_camera
    from va.skills import generation_exclusions

    kinds = set(plan.get("excluded_generation") or []) | set(generation_exclusions(brief))
    if kinds:
        plan["excluded_generation"] = sorted(kinds)
    for row in plan.get("lines", []):
        if (row.get("visual") or {}).get("overlay_method") == "cutout" and fixed_camera(brief):
            row["locked_framing"] = True


def _cmd_revise(args) -> int:
    from functools import partial

    from va.agent.llm import OpenAICompatLLM
    from va.agent.review import load_previous_review, review
    from va.core.brief import Question
    from va.revise import build_task, next_round, update_questions, with_decisions
    from va.agent.finishing import credit_lines
    from va.sourcing.execute import fill_line

    _load_env(args.env)
    m3 = Path(args.run_dir) / "m3"
    if (m3 / "qc.json").is_file():
        from va.agent.production import silent_preview

        if silent_preview(json.loads((m3 / "qc.json").read_text(encoding="utf-8"))):
            print("请先在分镜中补上声音，再制作预览。", file=sys.stderr)
            print("production check: sound", file=sys.stderr)
            return 2
    tl, assets, _ = load_project(m3 / "animatic.json")
    plan = json.loads((m3 / "plan.json").read_text(encoding="utf-8"))
    if (m3.parent / "brief.json").exists():
        from va.answers import brief_for_edit
        _apply_generation_limits(plan, brief_for_edit(m3.parent))
    sourcing = json.loads((m3 / "sourced" / "sourcing.json").read_text(encoding="utf-8"))
    # Recover attribution where old projects stored it only in sourcing.
    for row in sourcing.get("lines", []):
        meta = assets.get(f"s_{row['id']}")
        if meta and row.get("path") and Path(meta.path).resolve() == Path(row["path"]).resolve():
            meta.rights = meta.rights or row.get("rights") or {}
            meta.label = meta.label or row.get("label") or ""
            meta.generator = meta.generator or row.get("generator") or ""
    qpath = m3 / "review_questions.json"
    questions = [Question.model_validate(q) for q in json.loads(qpath.read_text(encoding="utf-8"))] if qpath.exists() else []
    feedback = json.loads(Path(args.feedback).read_text(encoding="utf-8"))
    try:
        task, scope, decisions = build_task(feedback, questions, tl)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    log = m3 / "decisions.json"
    history = json.loads(log.read_text(encoding="utf-8")) if log.exists() else []
    task = with_decisions(task, history)
    rnd = next_round(m3)
    (rnd / "task.txt").write_text(task, encoding="utf-8")
    save_project(rnd / "before.json", tl, assets)
    fast = OpenAICompatLLM.from_env(fast=True, max_tokens=8000)
    paid = _visual_provider(args)
    cards_dir = Path(args.run_dir) / "cards"
    user_images = {}
    for path in cards_dir.glob("a*.json"):
        card = json.loads(path.read_text(encoding="utf-8"))
        if card.get("kind") == "image" and not card.get("error"):
            user_images[card["id"]] = card["path"]
    refill = partial(fill_line, llm=fast, allow_paid=args.allow_paid, minimax=paid, user_images=user_images)
    activity.step("review")
    replied = {d["question"] for d in decisions}
    rv = review(_review_model(), plan, sourcing, tl, assets,
                Renderer(work_root=m3 / "work"), rnd, fill_line=refill, max_turns=args.turns, task=task, scope=scope,
                previous_review=load_previous_review(m3),
                pending_questions=[q for q in questions if q.status == "open" and q.id not in replied],
                brief=_brief_view(Path(args.run_dir)))
    if paid is not None:
        _write_json(rnd / "ai_spend.json", paid.budget.report())
    save_project(rnd / "after.json", rv.timeline, rv.assets)
    save_project(m3 / "animatic.json", rv.timeline, rv.assets)
    new_questions = update_questions(m3, rnd, questions, feedback, rv.questions)
    summary = _write_review_status(m3, rv)
    (m3 / "credits.txt").write_text("\n".join(credit_lines(rv.timeline, rv.assets)), encoding="utf-8")
    log.write_text(json.dumps(history + decisions, ensure_ascii=False, indent=2), encoding="utf-8")
    activity.step("export")
    result = Renderer(work_root=m3 / "work").render(rv.timeline, rv.assets, m3 / "animatic.mp4", RenderPlan(proxy=not args.full))
    activity.step("quality")
    report = run_qc(result.path, rv.timeline)
    (m3 / "qc.json").write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    contact_sheet(result.path, m3 / "animatic_contact.jpg")
    print(f"revision {rnd.name}: {rv.status} in {rv.turns} turns, {rv.ops_calls} op batches, "
          f"{len(rv.resourced)} line(s) re-sourced; timeline v{rv.timeline.version}; qc={report.status}")
    if summary:
        print(f"  {summary[:400]}")
    _review_file(m3.parent)
    if new_questions:
        print(f"  {len(new_questions)} new question(s): {rnd / 'questions.json'}")
    return 1 if report.status == "fail" else 0


def _brief_view(run: Path) -> dict | None:
    from va.answers import brief_for_edit

    path = run / "brief.json"
    if not path.exists():
        return None
    brief = brief_for_edit(run)
    return {k: {"value": f.value, "locked": f.locked} for k, f in brief.fields.items()}


def _review_summary(text: str) -> str:
    """Only post-render QC can declare a pass. Keep shot observations and quoted dialogue."""
    import re

    if not isinstance(text, str):
        return ""
    check = r"(?:最终|正式|技术|自动)?(?:质检|质量检查|质量检测|QC|qualitychecks?)"
    claim = re.compile(
        rf"(?:成片|全片|本次|预览|各项|全部|所有)*"
        rf"(?:{check}(?:项目?|结果)?[：:=]?(?:全部|均|都)?(?:已经?)?(?:通过了?|合格|pass(?:ed)?)"
        rf"|(?:已经?)?通过了?{check}|passed{check})", re.I)
    parts = re.split(r"([，,；;。！!\n]|\.(?!\d))", text)
    for i in range(len(parts) - 1, -1, -2):
        if claim.fullmatch(re.sub(r"\s+", "", parts[i])):
            # Preserve the full stop if the claim ends a longer sentence.
            start = i - 1 if i and parts[i - 1] in "，,；;" else i
            del parts[start:start + 2]
    return "".join(parts).strip()


def _write_review_status(out: Path, rv) -> str:
    summary = _review_summary(rv.summary)
    (out / "review.json").write_text(json.dumps({
        "status": rv.status, "summary": summary, "turns": rv.turns, "ops_calls": rv.ops_calls,
        "resourced": rv.resourced, **getattr(rv, "review_state", {})}, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def _write_review(out: Path, rv) -> str:
    summary = _write_review_status(out, rv)
    (out / "review_questions.json").write_text(json.dumps(
        [q.model_dump() | {"ask_score": q.ask_score} for q in rv.questions], ensure_ascii=False, indent=2),
        encoding="utf-8")
    return summary


def _review_file(run: Path) -> Path:
    from va.review_page import build_review_page

    page = build_review_page(run)
    print(f"review page: {page}")
    return page


def _cmd_review_page(args) -> int:
    _review_file(Path(args.run_dir))
    return 0


def _cmd_deliver(args) -> int:
    from va.delivery import DeliveryError, deliver

    try:
        result = deliver(Path(args.run_dir), Path(args.out), allow_draft=args.allow_draft)
    except DeliveryError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["written"] else 1


def _cmd_studio(args) -> int:
    from va.studio.server import serve

    _load_env(args.env)
    return serve(Path(args.root), args.port, not args.no_open)


def _visual_options(parser: argparse.ArgumentParser) -> None:
    def amount(value: str) -> float:
        cap = float(value)
        if not math.isfinite(cap) or cap < 0:
            raise argparse.ArgumentTypeError("画面预算必须为有限的非负金额。")
        return cap

    parser.add_argument("--no-ai", dest="allow_paid", action="store_false",
                        help="do not generate AI images/videos (enabled by default)")
    parser.add_argument("--allow-paid", dest="allow_paid", action="store_true", help=argparse.SUPPRESS)
    parser.set_defaults(allow_paid=True)
    caps = parser.add_mutually_exclusive_group()
    caps.add_argument("--max-ai-cny", type=amount, metavar="CNY",
                      help=f"cap this run's estimated visual generation cost at mainland MiniMax prices "
                           f"(default: {DEFAULT_VISUAL_BUDGET_CNY:g} yuan)")
    caps.add_argument("--max-ai-usd", type=amount, metavar="USD",
                      help="use legacy USD estimates and the specified dollar cap for this run")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="va", description="openDEO · 本机剪辑、审片与交付")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("studio", help="open the local editing workspace in your browser")
    p.add_argument("--root", default="out/studio")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-open", action="store_true")
    p.add_argument("--env", default=None)
    p.set_defaults(func=_cmd_studio)

    p = sub.add_parser("review-page", help="refresh the offline screening and feedback page")
    p.add_argument("run_dir")
    p.set_defaults(func=_cmd_review_page)

    p = sub.add_parser("deliver", help="G4: export a portable full resolution edit and QC package")
    p.add_argument("run_dir")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--allow-draft", action="store_true", help="allow explicitly marked drafts")
    p.set_defaults(func=_cmd_deliver)

    p = sub.add_parser("probe", help="inspect a media file")
    p.add_argument("path")
    p.set_defaults(func=_cmd_probe)

    p = sub.add_parser("render", help="render a project.json")
    p.add_argument("project")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--proxy", action="store_true")
    p.add_argument("--no-motion", action="store_true")
    p.add_argument("--crf", type=int, default=18)
    p.add_argument("--preset", default="medium")
    p.add_argument("--workdir")
    p.set_defaults(func=_cmd_render)

    p = sub.add_parser("qc", help="run automated QC on a rendered video")
    p.add_argument("video")
    p.add_argument("--timeline")
    p.add_argument("--strict", action="store_true")
    p.set_defaults(func=_cmd_qc)

    p = sub.add_parser("contact", help="build a contact sheet")
    p.add_argument("video")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--count", type=int, default=12)
    p.add_argument("--cols", type=int, default=4)
    p.set_defaults(func=_cmd_contact)

    p = sub.add_parser("digest", help="print the timeline digest")
    p.add_argument("project")
    p.set_defaults(func=_cmd_digest)

    p = sub.add_parser("apply-ops", help="apply an ops JSON file to a project")
    p.add_argument("project")
    p.add_argument("ops")
    p.add_argument("--version", type=int, required=True)
    p.add_argument("-o", "--out")
    p.set_defaults(func=_cmd_apply)

    p = sub.add_parser("understand", help="materials -> G0 understanding/questions -> G1 directions (M1)")
    p.add_argument("folder")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--env", default=None, help=".env file (default: current directory, then the project root)")
    p.add_argument("--notes", default="", help="optional creative instructions for the editor")
    p.add_argument("--no-asr", action="store_true", help="skip speech-to-text for video/audio")
    p.add_argument("--no-directions", action="store_true")
    p.add_argument("--single-sample", action="store_true", help="one Brief sample instead of three (cheaper, less reliable questions)")
    p.set_defaults(func=_cmd_understand)

    p = sub.add_parser("plan", help="M3: chosen direction -> script + visual plan -> sourcing -> animatic")
    p.add_argument("run_dir", help="output dir of `va understand`")
    p.add_argument("--direction", default=None, help="direction id, or 'auto' to let the system choose (default: the one chosen with va answer)")
    p.add_argument("--env", default=None)
    _visual_options(p)
    p.add_argument("--no-render", action="store_true")
    p.add_argument("--script-only", action="store_true", help="stop before TTS, searches, generation and rendering")
    p.add_argument("--redraw", action="store_true", help="retry missing code animations with --reuse-plan --script-only")
    p.add_argument("--no-tts", action="store_true", help="disable online narration synthesis, keep local sound")
    p.add_argument("--estimate-first", action="store_true", help="plan before choosing a visual cap (script only)")
    p.add_argument("--no-sound", action="store_true", help="skip narration, music, ambience and source sound")
    p.add_argument("--offline", action="store_true", help="reuse plan, local media only, no models, searches or TTS")
    p.add_argument("--inserts", type=Path, help="JSON mapping shot IDs to local picture and/or voice takes")
    p.add_argument("--full", action="store_true", help="render at timeline resolution")
    p.add_argument("--reuse-plan", action="store_true", help="keep m3/plan.json; redo sourcing, sound and render only")
    p.add_argument("--reuse-sourcing", action="store_true",
                   help="keep m3/sourced (no new searches or AI charges); redo sound, review and render")
    p.add_argument("--no-review", action="store_true", help="skip the Editor's self-review of the animatic")
    p.add_argument("--review-turns", type=int, default=12, help="max Editor turns in the self-review")
    p.set_defaults(func=_cmd_plan)

    p = sub.add_parser("revise", help="G3: answers to review questions + comments on the animatic -> targeted edits")
    p.add_argument("run_dir")
    p.add_argument("feedback", help='{"answers": {"r01": {"option_id": "o1"}}, "comments": [{"line": "l4", "text": "..."}]}')
    p.add_argument("--env", default=None)
    p.add_argument("--turns", type=int, default=8)
    p.add_argument("--full", action="store_true", help="render revision at timeline resolution")
    _visual_options(p)
    p.set_defaults(func=_cmd_revise)

    p = sub.add_parser("answer", help="G0/G1: record answers and the chosen direction from report.html")
    p.add_argument("run_dir")
    p.add_argument("answers", help="answers.json from the report's button")
    p.add_argument("--user", default="user")
    p.set_defaults(func=_cmd_answer)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd in ("plan", "revise"):
        if args.max_ai_usd is None and args.max_ai_cny is None:
            args.max_ai_cny = DEFAULT_VISUAL_BUDGET_CNY
        if args.max_ai_usd == 0 or args.max_ai_cny == 0:
            args.allow_paid = False
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
