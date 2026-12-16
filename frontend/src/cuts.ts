import type { Card, Shot } from "./types";

type Visual = Shot["visual"];

export const frame = 1 / 25;
export const wholeFrames = (seconds: number) =>
  Math.floor(seconds * 25 + 1e-6) / 25;

export function supportsGraphic(visual: Visual) {
  if (visual.type === "text_card") return true;
  if (visual.type !== "animation") return false;
  const items = visual.params?.items;
  return (
    visual.template === "count_up" ||
    visual.template === "dot_grid" ||
    (visual.template === "bar_compare" &&
      Array.isArray(items) &&
      [2, 3].includes(items.length))
  );
}

// Match the image region before the push-in in va.sourcing.graphic._art_box.
export function cropAspect([width, height]: number[], layout?: string) {
  if (layout !== "poster" && layout !== "photo") return width / height;
  const photo = layout === "photo";
  return height > width * 1.28
    ? width / Math.round(height * (photo ? 0.68 : 0.57))
    : Math.round(width * (photo ? 0.68 : 0.48)) / height;
}

export function withArtwork(shot: Shot, id: string) {
  if ((shot.visual.art_asset || "") === id) return shot;
  const visual = { ...shot.visual };
  if (id) visual.art_asset = id;
  else delete visual.art_asset;
  return {
    ...shot,
    visual,
    camera: { ...shot.camera, focus: [0.5, 0.5], zoom: 1 },
  };
}

export function withAsset(shot: Shot, card: Card, local: boolean): Shot {
  return {
    ...shot,
    visual: { type: "user", asset: card.id, in: 0 },
    camera: { motion: "hold", focus: [0.5, 0.5], zoom: 1 },
    est_sec: card.seconds
      ? Math.min(shot.est_sec, wholeFrames(card.seconds))
      : shot.est_sec,
    viewer_task: local ? card.name : shot.viewer_task,
  };
}

// Repeated copies always reference a source in the original plan, even if removed here.
export function duplicateShot(
  lines: Shot[],
  original: Shot[],
  index: number,
  splitAt?: number,
): Shot[] {
  const next = lines.slice();
  const shot = next[index];
  const max = [...original, ...lines].reduce(
    (n, row) => Math.max(n, Number(row.id.replace(/^l/, "")) || 0),
    0,
  );
  const copy = {
    ...shot,
    id: "l" + (max + 1),
    copy_of: shot.copy_of || shot.id,
  };
  if (splitAt !== undefined) {
    next[index] = { ...shot, est_sec: splitAt };
    copy.visual = {
      ...shot.visual,
      in: Number(((shot.visual.in || 0) + splitAt).toFixed(6)),
    };
    copy.est_sec = Number((shot.est_sec - splitAt).toFixed(2));
    copy.caption = "";
    copy.transition = "cut";
  }
  next.splice(index + 1, 0, copy);
  return next;
}

// Online voice-over may continue past a video's planned out point. The API
// retains that out point whenever the source, in point and duration are unchanged.
export function unchangedClip(shot: Shot, original?: Shot) {
  return (
    original?.visual.asset === shot.visual.asset &&
    original?.visual.out != null &&
    shot.est_sec === original.est_sec &&
    (shot.visual.in ?? 0) === (original.visual.in ?? 0)
  );
}

// An empty draft hides an existing title. An untitled shot has no control.
export function imageHeadline(shot: Shot, original = shot) {
  const source = original.visual;
  if (
    shot.visual.type === "ai_image" &&
    source.type === "ai_image" &&
    typeof source.headline === "string" &&
    source.headline.trim()
  )
    return shot.visual.headline ?? source.headline;
}

// A replacement keeps the original drawing history, but resolves the failure.
export function missingIllustration(shot: Shot) {
  return !!shot.art_error && shot.visual.type === "user" && !shot.visual.asset;
}

export function checkShot(shot: Shot, cards: Card[], original?: Shot) {
  const v = shot.visual;
  const headline = imageHeadline(shot, original);
  if (headline && Array.from(headline.trim()).length > 20)
    return { key: "headline", message: "画面标题请控制在 20 字以内。" };
  if (v.type === "text_card") {
    if (!v.text?.trim())
      return { key: "text", message: "请填写希望在片中显示的标题。" };
    if (typeof v.focus === "string" && !v.text.trim().includes(v.focus.trim()))
      return { key: "highlight", message: "请确保重点词出现在标题原文里。" };
  }
  if (!(Number.isFinite(shot.est_sec) && shot.est_sec >= frame))
    return { key: "est_sec", message: "镜头时长至少需要一帧（0.04 秒）。" };
  if (
    supportsGraphic(v) &&
    v.layout &&
    (v.layout === "photo" || v.art_asset) &&
    !cards.some((c) => c.kind === "image" && c.id === v.art_asset)
  )
    return { key: "art_asset", message: "请选择有效的项目图片。" };
  if (v.type !== "user") return;
  if (missingIllustration(shot))
    return { key: "asset", message: "动画没能画好，可以重写分镜或更换画面。" };
  const card = cards.find((c) => c.id === v.asset);
  if (!card) return { key: "asset", message: "请选择项目中的图片或视频。" };
  if (card.kind !== "video") return;
  const start = v.in ?? 0;
  if (!Number.isFinite(start) || start < 0)
    return { key: "in", message: "请填写有效的视频入点。" };
  const end = unchangedClip(shot, original)
    ? original!.visual.out!
    : start + shot.est_sec;
  if (
    card.seconds &&
    (start >= card.seconds ||
      end <= start ||
      end > card.seconds + 0.040001 ||
      (!original && wholeFrames(card.seconds - start) < frame))
  )
    return {
      key: "in",
      message: "请调整入点或时长，原片共 " + card.seconds.toFixed(2) + " 秒。",
    };
}

export function renderLine(
  shot: Shot,
  original?: Shot,
): Record<string, unknown> {
  const v = shot.visual;
  const headline = imageHeadline(shot, original)?.trim();
  return {
    id: shot.id,
    copy_of: shot.copy_of,
    est_sec: shot.est_sec,
    caption: shot.caption || "",
    narration: shot.narration || "",
    asset: v.type === "user" ? v.asset : "",
    in: v.in || 0,
    text: v.text,
    headline,
    theme: v.type === "ai_image" && !headline ? undefined : v.theme,
    kicker: v.kicker,
    translation: v.translation,
    highlight:
      v.type === "text_card" && typeof v.focus === "string"
        ? v.focus
        : undefined,
    focus: shot.camera?.focus,
    zoom: shot.camera?.zoom,
    motion: shot.camera?.motion,
    music: shot.sound?.music,
    transition: shot.transition,
    ...(supportsGraphic(v)
      ? { layout: v.layout || "", art_asset: v.art_asset || "" }
      : {}),
  };
}
