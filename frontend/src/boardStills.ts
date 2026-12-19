import { base } from "./api";
import type { Card, Project, Shot } from "./types";

// Show only pictures that already exist or can be drawn locally from this plan.
// The server always draws from disk, so a changed design must not show its old frame.
export function stillFor(project: Project, shot: Shot, cards: Card[]) {
  const v = shot.visual;
  if (v.type === "user") {
    const saved = cards.find((card) => card.id === v.asset && card.thumb);
    return saved
      ? base(project) + "thumbs/" + encodeURIComponent(saved.id) + ".jpg"
      : undefined;
  }
  if (
    !["animation", "text_card", "quote_card"].includes(v.type) ||
    v.art_asset ||
    v.layout === "photo" ||
    v.template === "image_focus" ||
    !/^[a-zA-Z0-9_-]{1,128}$/.test(shot.id)
  )
    return;
  const original = project.plan?.lines.find((s) => s.id === shot.id)?.visual;
  if (!original || v.type !== original.type) return;
  if (v.template === "illustration") {
    if (
      !Array.isArray(original.params?.layers) &&
      typeof original.params?.program !== "string"
    )
      return;
  } else if (v !== original && JSON.stringify(v) !== JSON.stringify(original))
    return;
  return (
    "/api/" + project.id + "/board/" + project.run + "/" + shot.id + ".jpg"
  );
}

// Spread three frames across the story. Prefer different scenes, and only
// request the frames we will actually show.
export function stillsFor(
  project: Project,
  lines: Shot[],
  cards: Card[],
  failed: string[] = [],
) {
  const seen = new Set<string>();
  const choices = lines.flatMap((shot, index) => {
    const url = stillFor(project, shot, cards);
    if (!url || seen.has(url) || failed.includes(url)) return [];
    seen.add(url);
    return [{ url, index, family: shot.visual.template || url }];
  });
  if (choices.length <= 3) return choices;
  const picked = [choices[0]];
  for (const target of [0.5, 0.86]) {
    const score = (item: (typeof choices)[number]) =>
      Math.abs(item.index / (lines.length - 1) - target) +
      (picked.some((s) => s.family === item.family) ? 0.22 : 0);
    const others = choices.filter((s) => !picked.includes(s));
    picked.push(others.reduce((a, b) => (score(a) <= score(b) ? a : b)));
  }
  return picked.sort((a, b) => a.index - b.index);
}
