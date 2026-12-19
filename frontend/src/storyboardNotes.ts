import type { Project, Shot } from "./types";
import { missingIllustration } from "./cuts";

// Planner diagnostics describe the original proposal. Only the result of an
// actual sourcing attempt tells us which shots were missing at preview time.
const visualChecks = new Set([
  "NEEDS_FOOTAGE",
  "NO_QUERY",
  "NO_PROMPT",
  "BAD_ANIMATION",
  "DOC_AS_FOOTAGE",
  "UNKNOWN_ASSET",
  "BAD_VISUAL_TYPE",
]);
const messages = new Map([
  ["MISSING_SOURCE", "发布前，请核实旁白中提到的事实和出处。"],
  ["UNKNOWN_SOURCE", "没有找到对应的原文，发布前请核对出处。"],
  ["UNVERIFIED_QUOTE", "在素材里没有找到这段引语，请核对原文。"],
  ["PRODUCTION_NOTE", "已略去疑似制作说明的文字，请核对字幕和旁白。"],
  ["BAD_RANGE", "请检查选取的片段是否超出了原片时长。"],
  ["SOURCE_SHORT", "选取的片段可能太短，可以换一段更长的画面。"],
  ["SHORT_TITLE", "标题停留时间较短，可以减少文字或延长画面。"],
  ["BAD_LAYOUT", "原来的排版不适合这幅画面，请看看现在的效果。"],
  ["BAD_ART_ASSET", "没有找到合适的配图，可以另选一张。"],
  ["EXTERNAL_VISUAL", "请核对画面来源是否符合你的要求。"],
  ["DENSE_LINE", "这段信息较多，可以适当延长画面。"],
  ["NARRATION_TOO_LONG", "旁白可能讲不完，可以精简几句或延长画面。"],
  ["DURATION_OFF", "预计时长和你选的时长相差较大。"],
  ["UNRENDERED_PARAMS", "部分动画细节可能无法显示，请在预览里看看效果。"],
  ["BAD_CUTAWAY", "有一处穿插的画面无法使用。"],
  ["REDUNDANT_ENDING", "结尾和上一镜的内容有些重复。"],
  ["STATIC_CARD_RUN", "连续几镜都是文字，可以换一段有动作的画面。"],
  [
    "READING_RUN",
    "这段有较多文字和步骤图。想看具体过程，可以试试「重写分镜」。",
  ],
  ["STAGE_DIRECTION", "有一句画面说明可能会出现在片中，请核对预览。"],
  ["REPEATED_DEMO", "这两镜演示了同一个动作，可以合并或保留其中一镜。"],
  ["REPEATED_SCENE", "这段画面比较相似，可以把关键动作或人物反应剪进来。"],
  ["LOST_EXPLANATION", "旁白可能漏了一处关键解释，请对照脚本听一遍。"],
  [
    "NARRATION_LIST",
    "这段旁白连着讲了好几个概念，用一个例子串起来更容易听懂。",
  ],
  ["NO_SOURCE_AUDIO", "这段原片没有可用的现场声。"],
  ["NO_FOLEY", "关键动作还没配上声音。"],
  ["STILL_RUN", "这段静图停留较久，试试用视频接上关键动作。"],
  ["MOTION_REQUIRED", "这里需要连续动作，静图只能呈现其中一刻。"],
  ["VISUAL_BUDGET", "这版分镜可能超出画面生成预算。"],
  ["EMPTY_REVEAL", "这里点开后只显示了名称，可以补上观众想看的内容。"],
  ["REPEATED_HOOK", "开头两镜说了同一句话，可以精简其中一处。"],
  ["FALSE_FLOW", "一个动作被拆成了好几步，可以换成连续画面。"],
  ["REUSED_ACTION", "这一镜和上一镜用了部分相同的片段。"],
  ["SAME_SOURCE_RUN", "连续几镜的画面相似，可以试试换个角度。"],
  ["PHOTO_OVERUSED", "同一张照片出现了好几次，可以换一张。"],
]);

export function storyboardNotes(p: Project, lines: Shot[]) {
  const positions = new Map(lines.map((line, i) => [line.id, i + 1]));
  const original = new Map(p.plan!.lines.map((line) => [line.id, line.visual]));
  const drawings = new Set(lines.filter(missingIllustration).map((s) => s.id));
  const replaced = new Set(
    lines
      .filter(
        ({ id, visual }) =>
          visual.type === "user" &&
          visual.asset &&
          visual.asset !== original.get(id)?.asset,
      )
      .map(({ id }) => id),
  );
  const gaps = new Map(
    (p.gaps || [])
      .filter(
        ({ id }) => positions.has(id) && !replaced.has(id) && !drawings.has(id),
      )
      .map(({ id, needed_seconds }) => [id, needed_seconds]),
  );
  const checks = new Map<string, Set<number>>();
  const questions = new Set<string>();
  function add(text: string, id?: string | null) {
    if (!text.trim() || (id && !positions.has(id))) return;
    const shots = checks.get(text) ?? new Set<number>();
    if (id) shots.add(positions.get(id)!);
    checks.set(text, shots);
  }

  for (const { code = "", line, from, detail } of p.plan!.issues || []) {
    if (line && drawings.has(line) && visualChecks.has(code)) continue;
    if (
      replaced.has(line || "") &&
      ["NO_SOURCE_AUDIO", "NEEDS_FOOTAGE", "PROGRAM_REVIEW"].includes(code)
    )
      continue;
    if (code === "NEEDS_FOOTAGE" && p.productionIssue) {
      const issue = p.productionIssue;
      if (!line || !issue.shots || issue.shots.includes(line))
        add(
          issue.code === "illustration"
            ? "这里还缺画面。"
            : "需要补入视频的镜头",
          line,
        );
    } else if (code === "PROGRAM_REVIEW") {
      add(detail && /[\u4e00-\u9fff]/.test(detail) ? detail : "这段程序动画仍需复核。", line);
    } else if (code === "STORY_QUESTION") {
      questions.add(detail);
    } else if (visualChecks.has(code)) {
      if (!line || (!gaps.has(line) && !replaced.has(line)))
        add("请在预览里看看替代画面是否合适。", line);
    } else if (
      [
        "READING_RUN",
        "MOTION_REQUIRED",
        "STILL_RUN",
        "REPEATED_SCENE",
        "NARRATION_LIST",
      ].includes(code) &&
      from &&
      line
    ) {
      // Resolve the saved range before mapping it to the current draft's shot numbers.
      const saved = p.plan!.lines;
      const start = saved.findIndex((shot) => shot.id === from);
      const end = saved.findIndex((shot) => shot.id === line);
      if (start < 0 || end < start) continue;
      const passage = saved.slice(start, end + 1);
      const first = positions.get(from);
      if (
        first &&
        passage.every(
          ({ id }, i) => positions.get(id) === first + i && !replaced.has(id),
        )
      ) {
        for (const { id } of passage) add(messages.get(code)!, id);
      }
    } else if (messages.has(code)) {
      add(messages.get(code)!, line);
    } else if (detail && /[\u4e00-\u9fff]/.test(detail)) {
      add(detail, line);
    }
  }
  for (const warning of p.warnings || []) {
    const [id, ...rest] = warning.split(":");
    if (rest.join(":").trim() === "no usable synchronous source audio") {
      if (!replaced.has(id)) add(messages.get("NO_SOURCE_AUDIO")!, id);
    } else add(warning);
  }
  // Resolve against the current draft, including reordered and deleted shots.
  // Drawing failures have their own action and do not belong in optional notes.
  const affected = new Set([
    ...(p.productionIssue?.shots || []),
    ...gaps.keys(),
  ]);
  const pending = lines
    .filter(
      ({ id, visual }) =>
        (visual.type === "user" && !visual.asset) ||
        (affected.has(id) && !replaced.has(id)),
    )
    .map((row) => row.id);
  const eligible =
    p.mode === "online" &&
    p.stage === "board" &&
    !p.hasPreview &&
    p.productionIssue?.code === "illustration"
      ? p.redrawableShots
      : [];
  const retry = pending.filter(
    (id) => drawings.has(id) && eligible?.includes(id),
  );
  return {
    pending,
    retry,
    manual: pending.filter((id) => !retry.includes(id)),
    gaps: lines.flatMap(({ id }, index) =>
      gaps.has(id) ? [{ id, number: index + 1, seconds: gaps.get(id) }] : [],
    ),
    checks: Array.from(checks, ([text, positions]) => ({
      text,
      numbers: [...positions].sort((a, b) => a - b),
    })),
    questions: [...questions],
  };
}
