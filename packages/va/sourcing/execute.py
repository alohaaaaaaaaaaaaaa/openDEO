"""Fill a plan's visuals: plan.json -> sourced/ + sourcing.json.

  user            -> nothing to fetch (the asset is already on disk)
  retrieve_*      -> search Commons/Openverse, rank candidates, download the best
  text_card       -> render a timed title
  quote_card      -> render a timed quotation
  ai_image/video  -> MiniMax (only when allow_paid=True; otherwise marked unresolved if no source works)

Ranking: a cheap model looks at a contact sheet of the top candidates and
scores them against the line's description. Candidates below the threshold
are not forced in. A directed cut reports an unresolved shot or uses a
specified backup image.
"""

from __future__ import annotations

import json
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from va.agent.llm import chat_json
from va.sourcing import cards
from va.sourcing.search import Candidate, download, search

MIN_SCORE = 0.5          # 0-1 from the ranker; below this, do not force a pick
RANK_TOP = 6             # candidates shown to the ranker per line

RANK_SYSTEM = """你是图片编辑。给你一个画面需求和几张候选图（视频候选给的是封面帧），按"能不能用在这个镜头"打分。
打分标准：
- 0.8-1：主体和动作都对，可以直接用。
- 0.5-0.8：主体对，动作、角度或环境不完全一样，但观众看了不会觉得对不上旁白，可以用。
- 0.2-0.5：主体对但明显不是这个意思，或主体不对但相关。
- 0-0.2：无关，或是会误导的东西：主体是别的物种、别的地方、别的人（例如需求是狼，标题写着 husky / 哈士奇，就是 0.1）。
解说片的空镜不需要和描述一模一样，主体对、不误导就行。只输出 JSON。"""


def _rank(llm, need: str, found: list[Candidate], workdir: Path, subject: str = "") -> list[Candidate]:
    """Score candidates 0-1 against the description with one multimodal call."""
    if llm is None or not found:
        for i, c in enumerate(found):
            c.score = round(1.0 - i * 0.1, 2)  # keep search order
        return found
    from PIL import Image

    from va.agent.llm import image_part

    shown = found[:RANK_TOP]
    thumbs = []
    for i, c in enumerate(shown):
        thumb = workdir / f"cand{i}.jpg"
        try:
            if c.kind == "image" or c.preview:
                # images: a small thumbnail; videos: the Commons poster frame (seconds, not minutes)
                from va.sourcing.search import fetch

                thumb.write_bytes(fetch(c.preview or c.url, timeout=60))
                with Image.open(thumb) as im:
                    im.convert("RGB").resize((480, int(480 * im.height / max(im.width, 1)))).save(thumb, "JPEG")
            else:
                from va.media.ffmpeg import ffmpeg

                ffmpeg(["-ss", str(min(3.0, max(c.duration_s / 3, 0))), "-i", c.url, "-frames:v", "1",
                        "-vf", "scale=480:-2", str(thumb)], timeout=120)
            thumbs.append((i, thumb))
        except Exception:  # noqa: BLE001 - an unreachable candidate just drops out
            continue
    if not thumbs:
        return []
    titles = "\n".join(f"#{i}: {shown[i].title}  {shown[i].extra.get('description', '')[:120]}" for i, _ in thumbs)
    check = (f"\n主体必须是：{subject}。先单独判断每个候选的主体是不是 {subject} 本身"
             f"（不是长得像的别的东西，也不是名字里带这个词的别的物种），写在 subject_ok 里。") if subject else ""
    prompt = (f"画面需求：{need}{check}\n候选的标题和说明（标题常常写明拍的是什么物种或地点，要结合画面一起判断）：\n{titles}\n"
              "图片按上面的顺序排列。输出 JSON：{\"scores\": [{\"id\": 候选编号, \"subject_ok\": true或false, "
              "\"score\": 0到1, \"why\": \"一句话\"}]}")
    content = [{"type": "text", "text": prompt}, *[image_part(t, max_side=480) for _, t in thumbs]]
    try:
        data = chat_json(llm, RANK_SYSTEM, content)
    except Exception:  # noqa: BLE001 - ranking is best effort
        data = {}
    scores = {}
    for item in data.get("scores") or []:
        raw = str(item.get("id", "")).strip().lstrip("#").strip()
        if raw.isdigit():  # models write 0, "0" or "#0"
            try:
                score = float(item.get("score") or 0)
            except (TypeError, ValueError):
                continue
            if subject and str(item.get("subject_ok")).lower() in ("false", "0", "no"):
                score = min(score, 0.1)  # wrong subject: never usable, whatever the overall score
            scores[int(raw)] = score
    for i, c in enumerate(shown):
        c.score = round(scores.get(i, 0.0), 2)
    reachable = {i for i, _ in thumbs}
    return sorted([c for i, c in enumerate(shown) if i in reachable], key=lambda c: -c.score)


def _fallback_card(line: dict, out: Path, reason: str) -> dict:
    if line.get("shot_role"):
        return {"status": "missing", "reason": reason, "viewer_task": line.get("viewer_task", "")}
    text = (line.get("caption") or line.get("narration") or "").strip()[:28] or "（画面待补）"
    cards.text_card(text, out)
    return {"status": "fallback", "path": str(out), "reason": reason, "origin": "generated"}


def broaden(query: str, keep: int = 2) -> list[str]:
    """'lighthouse storm coast Brittany' -> that, then shorter prefixes down to `keep` words.
    The subject comes first in our queries, so trimming from the end keeps it."""
    words = query.split()
    out = [" ".join(words[:n]) for n in range(len(words), keep - 1, -1)] or [query]
    return list(dict.fromkeys(out))


def fill_line(line: dict, out_dir: Path, llm=None, allow_paid: bool = False, minimax=None,
              user_images: dict[str, str] | None = None) -> dict:
    """Fill one line's visual by trying sources in order until one works.

    The plan's own type goes first; then the line's `fallbacks` (planned alternatives);
    then any free source the line has enough information for; paid AI only when approved;
    a planner-approved photo or an unresolved request last. Every attempt is recorded so the report shows why a source was skipped."""
    v = line.get("visual") or {}
    lid = line.get("id", "l")
    work = out_dir / "work" / lid
    work.mkdir(parents=True, exist_ok=True)
    if v.get("type") == "user":
        return {"status": "user", "asset": v.get("asset")}

    attempts: list[dict] = []
    for step in _shot_sources(line, allow_paid):
        kind = step.get("type")
        if kind in (line.get("_excluded_generation") or []):
            attempts.append({"type": kind, "status": "skipped", "reason": "generation excluded by brief"})
            continue
        if line.get("_no_stock") and kind in ("retrieve_image", "retrieve_video"):
            attempts.append({"type": kind, "status": "skipped", "reason": "stock disabled"})
            continue
        if line.get("_offline") and kind not in ("animation", "quote_card", "text_card"):
            attempts.append({"type": kind, "status": "skipped", "reason": "offline"})
            continue
        if line.get("shot_role") and kind in ("quote_card", "text_card") and kind != v.get("type"):
            continue
        if line.get("shot_role") == "footage" and kind in ("animation", "quote_card", "text_card"):
            attempts.append({"type": kind, "status": "skipped", "reason": "shot needs footage"})
            continue
        try:
            res = _try(kind, step, line, out_dir, work, llm, minimax, user_images or {})
        except Exception as exc:  # noqa: BLE001 - try the next source
            res = {"status": "failed", "reason": f"{type(exc).__name__}: {exc}"[:200]}
        attempts.append({"type": kind, "status": res.get("status"), "reason": res.get("reason", "")})
        if res.get("status") == "ready":
            if (kind == "text_card" and not step.get("kicker") and not step.get("translation")
                    and not step.get("art_asset") and step.get("text")):
                res["shown_text"] = step["text"]
            res["attempts"] = attempts
            if kind != v.get("type"):
                res["fell_back_from"] = v.get("type")
            return res
        if res.get("candidates"):
            line.setdefault("_candidates", res["candidates"])
    backup = v.get("backup_asset")
    if backup and (user_images or {}).get(backup) and Path(user_images[backup]).is_file():
        return {"status": "ready", "origin": "user", "asset": backup, "path": str(user_images[backup]),
                "attempts": attempts, "fell_back_from": v["type"]}
    res = _fallback_card(line, out_dir / f"{lid}_card.png", "; ".join(
        f"{a['type']}: {a['reason']}" for a in attempts if a["reason"])[:400] or "no visual source worked")
    res["attempts"] = attempts
    if line.get("_candidates"):
        res["candidates"] = line.pop("_candidates")
    pending = next((st for st in _shot_sources(line, True) if str(st.get("type", "")).startswith("ai_")
                    and st["type"] not in (line.get("_excluded_generation") or [])), None)
    if pending and not allow_paid:
        res["pending_ai"] = {"type": pending["type"], "prompt": pending.get("prompt")}
    return res


def video_seconds(seconds: float) -> int:
    """Bill and request the same whole-second H3-Lite duration."""
    return min(15, max(4, math.ceil(seconds)))


class AIBudget:
    """Per-run cap on estimated visual costs, shared by sourcing and review.

    USD keeps the previous CLI estimates. Mainland CNY prices are independent
    of exchange rates (https://platform.minimax.cn/docs/pricing/overview,
    2026-12-15). H3-Image uses tokens, so round the 2K example of ¥0.1531 up
    to ¥0.16 for reservations. A failed request may still be billed.
    """

    VIDEO_PER_SEC = 0.025
    IMAGE_EACH = 0.03
    VIDEO_PER_SEC_CNY = 0.26
    IMAGE_EACH_CNY = 0.16

    def __init__(self, max_usd: float | None = None, *, max_cny: float | None = None):
        import threading

        if (max_usd is None) == (max_cny is None):
            raise ValueError("请指定一种画面预算币种。")
        self.limit = max_cny if max_cny is not None else max_usd
        if not math.isfinite(self.limit) or self.limit < 0:
            raise ValueError("画面预算必须为有限的非负金额。")
        self.max_usd = max_usd
        self.max_cny = max_cny
        if max_cny is not None:
            self.currency, self.unit = "cny", "元"
            self.image_each, self.video_per_sec = self.IMAGE_EACH_CNY, self.VIDEO_PER_SEC_CNY
        else:
            self.currency, self.unit = "usd", "美元"
            self.image_each, self.video_per_sec = self.IMAGE_EACH, self.VIDEO_PER_SEC
        self.spent = 0.0
        self.log: list[dict] = []
        self._lock = threading.Lock()

    def pricing_note(self) -> str:
        return (f"图片每张 {self.image_each:g} {self.unit}，视频每秒 {self.video_per_sec:g} {self.unit}。"
                "每个生成视频按该镜秒数向上取整，每次至少 4 秒、至多 15 秒。"
                + ("图片按 Token 计费，单张金额仅为估算。" if self.currency == "cny" else ""))

    def report(self) -> dict:
        with self._lock:
            return {f"estimated_{self.currency}": self.spent, f"cap_{self.currency}": self.limit,
                    "calls": list(self.log)}

    def _cost(self, kind: str, seconds: float) -> float:
        return self.image_each if kind == "ai_image" else round(self.video_per_sec * video_seconds(seconds), 4)

    def affordable(self, seconds: float) -> list[str]:
        with self._lock:
            return [kind for kind in ("ai_image", "ai_video")
                    if round(self.spent + self._cost(kind, seconds), 4) <= self.limit]

    def reserve(self, kind: str, seconds: float = 0.0) -> float | None:
        cost = self._cost(kind, seconds)
        with self._lock:
            total = round(self.spent + cost, 4)
            if total > self.limit:
                return None
            self.spent = total
            self.log.append({"kind": kind, "seconds": video_seconds(seconds) if kind == "ai_video" else 0,
                             self.currency: cost})
            return cost


# after the plan's own choices, cheapest-first; paid AI only when approved
AUTO_ORDER = ("retrieve_video", "retrieve_image", "animation", "quote_card", "ai_video", "ai_image")
NEEDS = {"retrieve_video": "query", "retrieve_image": "query", "animation": "template",
         "quote_card": "quote", "ai_video": "prompt", "ai_image": "prompt"}


def _chain(v: dict, allow_paid: bool) -> list[dict]:
    """Sources to try for one line, in order:
    1. the plan's own type, 2. its listed `fallbacks` (each inherits the line's fields),
    3. any other source the line already has the input for (query, template, quote, prompt).
    Paid AI steps are dropped unless approved. Directed cuts can report a gap."""
    alternatives = [alt for alt in v.get("fallbacks") or [] if isinstance(alt, dict) and alt.get("type")]
    if (v.get("type") in ("retrieve_image", "retrieve_video")
            and not any(str(v.get(key) or "").strip() for key in ("query", "subject"))):
        # Older boards used an empty search for a shot awaiting filming. Never
        # inherit a shooting instruction as a paid image or video prompt.
        identified = [v] + [alt for alt in alternatives if not str(alt["type"]).startswith("ai_")
                            or allow_paid and str(alt.get("prompt") or "").strip()]
        return [{key: value for key, value in step.items() if key != "headline"} for step in identified]
    planned = [v] + [{**v, **alt} for alt in alternatives]
    if allow_paid and str(v.get("type", "")).startswith("retrieve_") and (v.get("prompt") or v.get("description")):
        # a line that needs real-looking footage: when search fails, a generated picture of
        # the same thing is closer to the plan than a diagram, so AI goes right after search
        ai = "ai_video" if v["type"] == "retrieve_video" else "ai_image"
        listed = next((st for st in planned[1:] if st.get("type") == ai), None)
        step = listed or {**v, "type": ai}
        planned = [planned[0], step] + [st for st in planned[1:] if st is not listed]
    seen = {st.get("type") for st in planned}
    # a line that says what should be on screen can always be generated: the description
    # written for retrieval doubles as the AI prompt
    auto = [{**v, "type": k} for k in AUTO_ORDER if k not in seen
            and (v.get(NEEDS[k]) or (k.startswith("ai_") and v.get("description")))]

    def candidate(step):
        # A title is composed for a particular generated still. The alternate
        # picture may not even leave the same part of the frame free.
        if "headline" in step and (step is not v or step.get("type") != "ai_image"):
            return {key: value for key, value in step.items() if key != "headline"}
        return step

    return [candidate(st) for st in planned + auto if allow_paid or not str(st.get("type", "")).startswith("ai_")]


def _shot_sources(line: dict, allow_paid: bool) -> list[dict]:
    v = line.get("visual") or {}
    steps = _chain(v, allow_paid)
    if line.get("shot_role") != "footage":
        return steps
    if (line.get("sound") or {}).get("ambience") == "source":
        # Generated and library clips have no usable synchronous recording.
        return [s for s in steps if s.get("type") not in ("ai_image", "ai_video")]
    if v.get("type") in ("retrieve_video", "ai_video"):
        explicit = {alt.get("type") for alt in v.get("fallbacks") or [] if isinstance(alt, dict)}
        return [s for s in steps if s.get("type") not in ("ai_image", "retrieve_image") or s["type"] in explicit]
    return steps


def _try(kind: str, v: dict, line: dict, out_dir: Path, work: Path, llm, minimax, user_images: dict) -> dict:
    lid = line.get("id", "l")
    seconds = max(0.2, float(line.get("est_sec") or 4.0))
    size = tuple(line.get("_size") or (1920, 1080))
    if kind in ("text_card", "animation") and v.get("layout") in ("poster", "photo"):
        from va.sourcing import graphic
        if kind == "text_card" and not str(v.get("text") or "").strip():
            return {"status": "skipped", "reason": "no text"}
        p = graphic.render(v, out_dir / f"{lid}_{v['layout']}.mp4", seconds, size, user_images,
                           camera=line.get("camera"))
        source = kind if kind == "text_card" else f"animation:{v['template']}"
        return {"status": "ready", "path": str(p), "origin": "generated", "generator": source,
                "layout": v["layout"], "art_asset": v.get("art_asset")}
    if kind in ("text_card", "quote_card"):
        field = "quote" if kind == "quote_card" else "text"
        if not str(v.get(field) or "").strip():
            return {"status": "skipped", "reason": f"no {field}"}
        p = cards.render_type(v, out_dir / f"{lid}_{kind}.mp4", seconds, size=size)
        return {"status": "ready", "path": str(p), "origin": "generated", "generator": kind}
    if kind == "animation":
        from va.sourcing import motion

        spec = {"template": v.get("template"), "params": motion.model_params(v),
                "illustrative": v.get("illustrative"), "theme": v.get("theme", "cinema")}
        if spec["illustrative"] is None:
            spec.pop("illustrative")
        if v is line.get("visual") and isinstance(line.get("animation_timing"), dict):
            timing = line["animation_timing"]
            if spec["template"] == "pictogram" and "reveal_at" in timing:
                spec["params"].setdefault("reveal_at", timing["reveal_at"])
            if spec["template"] == "timeline" and timing.get("answer_first"):
                spec["answer_first"] = True
        if spec["template"] == "image_focus":
            asset = str(spec["params"].get("asset") or "")
            if asset not in user_images:
                return {"status": "skipped", "reason": f"image_focus asset {asset!r} is not a user image"}
            spec["params"]["image"] = user_images[asset]
        p = motion.render(spec, out_dir / f"{lid}_anim.mp4", seconds=seconds, size=size)
        return {"status": "ready", "path": str(p), "origin": "generated", "generator": f"animation:{spec['template']}"}
    if kind in ("retrieve_image", "retrieve_video"):
        return _retrieve(kind, v, line, out_dir, work, llm)
    if kind in ("ai_image", "ai_video"):
        if minimax is None:
            return {"status": "skipped", "reason": "AI generation not approved"}
        prompt = (v.get("prompt") or v.get("description") or "").strip()
        if not prompt:
            return {"status": "skipped", "reason": "no prompt"}
        budget = getattr(minimax, "budget", None)
        dur = video_seconds(seconds)
        if budget is not None and budget.reserve(kind, dur if kind == "ai_video" else 0) is None:
            if budget.currency == "cny":
                reason = f"本次画面预算 {budget.limit:g} 元，已用约 {budget.spent:g} 元，余额不足"
            else:
                reason = f"AI budget ${budget.limit:.2f} used up (${budget.spent:.2f} spent)"
            return {"status": "skipped", "reason": reason}
        if kind == "ai_image":
            shape = {(1080, 1920): "1088x1920", (1080, 1080): "1088x1088"}.get(size)
            path = minimax.image(prompt, work / "ai.jpg", **({"size": shape} if shape else {}))
        else:
            ratio = {(1080, 1920): "9:16", (1080, 1080): "1:1"}.get(size)
            task = minimax.video_submit(prompt, model="MiniMax-H3-Lite", duration=dur,
                                        **({"ratio": ratio} if ratio else {}))
            path = minimax.video_wait(task, work / "ai.mp4")
        chip = cards.source_chip("AI 生成", out_dir / f"{lid}_ai_chip.png", size=size, corner="top-left")
        result = {"status": "ready", "origin": "generated", "generator": kind, "label": "AI 生成"}
        headline = v.get("headline")
        if kind == "ai_image" and isinstance(headline, str) and 0 < len(headline.strip()) <= 20:
            from va.sourcing import graphic

            try:
                labelled = graphic.render_headline(
                    headline.strip(), path, chip, out_dir / f"{lid}_ai_title.mp4", seconds, size,
                    theme=v.get("theme"), camera=line.get("camera"),
                )
            except Exception:  # noqa: BLE001
                # A local typesetting failure must not trigger another paid
                # generation. Keep the same marked still for the review.
                result["reason"] = "标题排版失败，已保留原生成画面。"
            else:
                return {**result, "path": str(labelled), "headline": headline.strip()}
        labelled = _burn_chip(path, chip, out_dir / f"{lid}_ai{path.suffix}")
        return {**result, "path": str(labelled)}
    return {"status": "skipped", "reason": f"unknown visual type {kind}"}


def _retrieve(kind: str, v: dict, line: dict, out_dir: Path, work: Path, llm) -> dict:
    lid = line.get("id", "l")
    media = "image" if kind == "retrieve_image" else "video"
    query = str(v.get("query") or "").strip() or str(v.get("subject") or "").strip()
    if not query:
        return {"status": "skipped", "reason": "no query"}
    found: list[Candidate] = []
    tried: list[str] = []
    search_errors: list[str] = []
    # CC libraries index by short titles: a long query usually returns nothing,
    # so drop words from the end until something comes back
    for q in broaden(query):
        tried.append(q)
        found = search(q, media, limit=8, errors=search_errors)
        if found:
            break
    # the subject is what must be on screen; older plans have none, so use the query's first word
    subject = (v.get("subject") or (query.split() or [""])[0]).strip()
    ranked = _rank(llm, v.get("description") or query, found, work, subject=subject)
    if not ranked or ranked[0].score < MIN_SCORE:
        if not found:
            why = f"search failed ({search_errors[-1]})" if search_errors else "nothing found"
        elif not ranked:
            why = "candidates could not be previewed"
        else:
            why = f"no candidate scored ≥{MIN_SCORE}"
        return {"status": "failed", "reason": f"{why} for '{query}' (tried: {', '.join(tried)})",
                "candidates": [c.to_dict() for c in ranked[:3]]}
    # A poster is insufficient. Check the actual crop and selected action.
    # Isolate downloads so parallel shots cannot overwrite each other.
    failures = []
    window = {}
    for best in (c for c in ranked[:2] if c.score >= MIN_SCORE):
        try:
            path = download(best, out_dir / "retrieved" / lid)
            if media == "video" and line.get("shot_role"):
                from va.sourcing.selection import choose_window

                window = choose_window(path, {**line, "visual": v}, llm, work)
                if not window["ok"]:
                    failures.append(window["reason"])
                    continue
            break
        except Exception as exc:  # a bad first download should not discard the second
            failures.append(str(exc)[:200])
    else:
        return {"status": "failed", "reason": "; ".join(failures) or "no usable action",
                "candidates": [c.to_dict() for c in ranked[:3]]}
    chip = cards.source_chip(f"资料画面 · {best.attribution()}", out_dir / f"{lid}_chip.png", size=tuple(line.get("_size") or (1920, 1080)), corner="top-left")
    labelled = _burn_chip(path, chip, out_dir / "retrieved" / f"{lid}_{path.stem}_labelled{path.suffix}")
    return {"status": "ready", "path": str(labelled), "origin": "retrieved", "chip": str(chip),
            "rights": best.to_dict(), "in": window.get("start", 0), "selection": window,
            "candidates": [c.to_dict() for c in ranked if c is not best][:2]}


def fill(plan: dict, out_dir: Path, llm=None, allow_paid: bool = False, minimax=None, workers: int = 2,
         user_images: dict[str, str] | None = None, *, inserts: dict | None = None,
         offline: bool = False) -> dict:
    """user_images maps project image IDs to paths for focus shots and graphic artwork."""
    out_dir.mkdir(parents=True, exist_ok=True)
    lines = [{**ln, "_size": plan.get("frame_size"), "_offline": offline or bool(plan.get("local_visuals")),
              "_excluded_generation": plan.get("excluded_generation"),
              "_no_stock": bool(plan.get("no_stock"))} for ln in plan.get("lines") or []]
    def safe(line: dict) -> dict:
        if inserts and line.get("id") in inserts:
            return inserts[line["id"]]
        try:
            return fill_line(line, out_dir, llm, allow_paid, minimax, user_images)
        except Exception as exc:  # noqa: BLE001 - one bad line must not sink the whole plan
            return _fallback_card(line, out_dir / f"{line.get('id', 'l')}_card.png", f"{type(exc).__name__}: {exc}")

    # 2 workers: Commons rate-limits bursts of downloads (HTTP 429)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        # Library fallbacks can spend only what remains after the quoted
        # primary pictures. Keep the original edit order in the report.
        main, other = [], []
        for i, line in enumerate(lines):
            paid = allow_paid and (line.get("visual") or {}).get("type") in ("ai_video", "ai_image")
            (main if paid else other).append(i)
        results = [None] * len(lines)
        for batch in (main, other):
            for index, result in zip(batch, pool.map(safe, (lines[i] for i in batch))):
                results[index] = result
    report = {"lines": [{"id": ln.get("id"), "type": (ln.get("visual") or {}).get("type"), **r}
                        for ln, r in zip(lines, results)]}
    counts: dict[str, int] = {}
    for r in report["lines"]:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    report["summary"] = counts
    budget = getattr(minimax, "budget", None)
    if allow_paid and isinstance(budget, AIBudget):
        report["ai_spend"] = budget.report()
    (out_dir / "sourcing.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def _burn_chip(media: Path, chip: Path, out: Path) -> Path:
    """Overlay the attribution chip so retrieved footage is always labelled on screen
    (genre rule: retrieved or generated visuals must not pass as the user's own)."""
    from va.media.ffmpeg import ffmpeg

    from PIL import Image
    out.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(chip) as plaque:
        w, h = plaque.size
    scale = f"[0]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1[b];[b][1]overlay"
    if media.suffix.lower() in (".jpg", ".jpeg", ".png"):
        ffmpeg(["-i", str(media), "-i", str(chip), "-filter_complex", scale, "-frames:v", "1", "-q:v", "2", str(out)])
    else:
        ffmpeg(["-i", str(media), "-i", str(chip), "-filter_complex", scale, "-an",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", str(out)])
    return out
