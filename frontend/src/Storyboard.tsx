import { useState } from "react";
import {
  BookOpen,
  ChevronLeft,
  ChevronRight,
  Clapperboard,
  Ellipsis,
  Film,
  RotateCw,
  Info,
  PencilLine,
} from "lucide-react";
import { Board, type BoardActions } from "./Board";
import { ProductionNotice, RewriteForm } from "./Review";
import { durationText } from "./api";
import { stillsFor } from "./boardStills";
import { storyboardNotes } from "./storyboardNotes";
import type { Act, Project, Shot } from "./types";
import { Modal, type Notify } from "./ui";
import "./storyboard.css";

type Props = { p: Project; act: Act; review?: () => void };

function Screenplay({ p, lines }: { p: Project; lines: Shot[] }) {
  const plan = p.plan!,
    story = plan.story!;
  // The discipline is stable across versions of the skill namespace.
  const labels = new Map([
    ["sequence", "叙事与剪接"],
    ["type", "文字排版"],
    ["motion", "动画"],
    ["image", "图片"],
    ["video", "视频"],
    ["sound", "声音设计"],
  ]);
  const skills = plan.skills_used;
  const skillLabels = [skills?.shared, skills?.director]
    .flatMap((group) => (Array.isArray(group) ? group : []))
    .flatMap((id) =>
      typeof id === "string"
        ? (labels.get(id.slice(id.lastIndexOf("-") + 1)) ?? [])
        : [],
    );

  // Read the current cut in order, including any edits to the spoken lines.
  const passages: { beat: string; copy: string[] }[] = [];
  for (const row of lines) {
    const beat = row.beat?.trim() || "";
    if (passages.at(-1)?.beat !== beat) passages.push({ beat, copy: [] });
    const words = row.narration?.trim() || row.caption?.trim();
    if (words) passages.at(-1)!.copy.push(words);
  }
  const script = passages.some((group) => group.copy.length)
    ? passages.map(({ beat, copy }) => ({
        beat,
        text: copy.reduce(
          (text, part) =>
            text +
            (/[a-z0-9,.!?]$/i.test(text) && /^[a-z0-9]/i.test(part)
              ? " "
              : "") +
            part,
          "",
        ),
      }))
    : (story.beats || [])
        .filter(Boolean)
        .map((b) => ({ beat: b.beat, text: b.narration || b.discovery }));
  const details = [
    story.promise,
    story.opening,
    ...(story.beats || []).map((b) =>
      [b?.material, b?.turn].filter(Boolean).join(" "),
    ),
    story.payoff,
    story.sound_motif,
  ].filter(Boolean);
  return (
    <div className="screenplay">
      {script.map(
        ({ beat, text }, i) =>
          (beat || text) && (
            <section key={i}>
              {beat && <h3>{beat}</h3>}
              {text && <p>{text}</p>}
            </section>
          ),
      )}
      {(details.length > 0 || skillLabels.length > 0) && (
        <details open={!script.length}>
          <summary>画面与声音</summary>
          {details.map((text, i) => (
            <p key={i}>{text}</p>
          ))}
          {skillLabels.length > 0 && (
            <p className="muted">本版使用了 {skillLabels.join("、")}</p>
          )}
        </details>
      )}
    </div>
  );
}

function shotNumbers(numbers: number[]) {
  const ranges = [];
  for (let i = 0; i < numbers.length; i++) {
    const first = numbers[i];
    while (numbers[i + 1] === numbers[i] + 1) i++;
    ranges.push(
      first === numbers[i] ? String(first) : first + "–" + numbers[i],
    );
  }
  return "第 " + ranges.join("、") + " 镜";
}

function Filmstrip({
  p,
  lines,
  cards,
  openEditor,
}: Pick<BoardActions, "lines" | "cards" | "openEditor"> & { p: Project }) {
  const [failed, hide] = useState<string[]>([]);
  const [selected, select] = useState<number>();
  const stills = stillsFor(p, lines, cards, failed);
  const active = stills.find((frame) => frame.index === selected);
  const current = active && lines[active.index];
  const browse = (by: number) => {
    if (active)
      select(
        stills[(stills.indexOf(active) + by + stills.length) % stills.length]
          .index,
      );
  };
  if (!stills.length)
    return <Clapperboard className="storyIcon" aria-hidden="true" />;
  const [width, height] = p.plan?.frame_size || [1920, 1080];
  return (
    <>
      <div
        className={"storyStills" + (height > width ? " portrait" : "")}
        role="group"
        aria-label="分镜画面"
      >
        {stills.map(({ index, url }) => (
          <button
            key={url}
            aria-label={"查看第 " + (index + 1) + " 镜"}
            aria-haspopup="dialog"
            title={"查看第 " + (index + 1) + " 镜"}
            onClick={() => select(index)}
          >
            <img
              alt=""
              src={url}
              onError={() => hide((prev) => [...prev, url])}
            />
          </button>
        ))}
      </div>
      {active && current && (
        <Modal
          className="storySheet storyViewer"
          title={"第 " + (active.index + 1) + " 镜"}
          close={() => select(undefined)}
        >
          <div
            className="storyFrame"
            data-dialog-initial
            tabIndex={-1}
            onKeyDown={(e) => {
              if (e.key === "ArrowRight") browse(1);
              if (e.key === "ArrowLeft") browse(-1);
            }}
          >
            <img
              alt={current.beat || "分镜画面"}
              src={active.url}
              onError={() => hide((prev) => [...prev, active.url])}
            />
            {(current.narration || current.caption) && (
              <p aria-live="polite">{current.narration || current.caption}</p>
            )}
            <div className="row">
              {stills.length > 1 && (
                <>
                  <button
                    className="icon"
                    aria-label="上一张"
                    onClick={() => browse(-1)}
                  >
                    <ChevronLeft />
                  </button>
                  <button
                    className="icon"
                    aria-label="下一张"
                    onClick={() => browse(1)}
                  >
                    <ChevronRight />
                  </button>
                </>
              )}
              <button
                className="quietlink"
                onClick={() => openEditor([], active.index)}
              >
                调整这一镜
              </button>
            </div>
          </div>
        </Modal>
      )}
    </>
  );
}

function Overview({
  p,
  act,
  review,
  lines,
  cards,
  duration,
  edited,
  locked,
  openEditor,
  preview,
  changes,
}: Props & BoardActions) {
  const [sheet, show] = useState<
    "script" | "more" | "rewrite" | "notes" | "redraw"
  >();
  const close = () => show(undefined);
  const plan = p.plan!;
  const issue = p.productionIssue;
  const {
    gaps,
    checks: notes,
    questions,
    pending: ids,
    retry,
    manual,
  } = storyboardNotes(p, lines);
  const hasNotes = !!(notes.length || questions.length);
  const rewrite = p.mode === "online" && issue?.code !== "decision";
  const repaired = lines.flatMap(({ id, visual }, i) =>
    p.repairedShots?.includes(id) && visual.type !== "user" ? [i + 1] : [],
  );
  const redraw = retry.length > 0 && !manual.length;
  const numbers = (selection: string[]) =>
    lines.flatMap((row, i) => (selection.includes(row.id) ? [i + 1] : []));
  const fix = () =>
    openEditor(
      manual,
      lines.findIndex((row) => row.id === manual[0]),
    );
  const hasIssue =
    issue &&
    issue.code !== "illustration" &&
    (issue.code === "decision" ||
      (issue.shots?.length ? manual.length > 0 : !edited));
  const hasFix =
    hasIssue && ["recording", "footage", "motion"].includes(issue.code);
  const needsRewrite =
    hasIssue && (issue.code === "sound" || issue.code === "budget");
  const onlyGap = manual.length === 1 && gaps.find((g) => g.id === manual[0]);
  const showOriginal = !!review && !edited && !ids.length && !hasIssue;
  function nextStep() {
    if (hasIssue)
      return (
        <>
          <ProductionNotice
            p={p}
            act={act}
            locked={locked}
            onBoard
            fix={
              hasFix ? (manual.length ? fix : () => openEditor()) : undefined
            }
          />
          {needsRewrite && (
            <button
              className="btn primary"
              disabled={locked}
              onClick={() => (rewrite ? show("rewrite") : openEditor())}
            >
              {rewrite ? "重写分镜" : "调整镜头"}
            </button>
          )}
        </>
      );
    if (redraw)
      return (
        <>
          {p.redrawFailed ? (
            <p role="alert">
              上次补画没成功，原分镜已保留。还有 {retry.length} 段动画待补。
            </p>
          ) : (
            <p role="status">还差 {retry.length} 段动画，补好就能制作预览。</p>
          )}
          <button
            className="btn primary"
            disabled={locked}
            aria-haspopup="dialog"
            onClick={() => show("redraw")}
          >
            让 AI 补画
          </button>
        </>
      );
    if (manual.length)
      return (
        <>
          <p role="status">
            {onlyGap
              ? "第 " +
                onlyGap.number +
                " 镜缺少" +
                (onlyGap.seconds ? " " + onlyGap.seconds + " 秒" : "") +
                "画面。"
              : "还有 " + manual.length + " 个镜头需要你补入画面。"}
            {retry.length > 0 &&
              "其余 " + retry.length + " 段动画可以稍后让 AI 补画。"}
          </p>
          <button className="btn primary" disabled={locked} onClick={fix}>
            补入画面
          </button>
        </>
      );
    if (showOriginal)
      return (
        <button className="btn primary" onClick={review}>
          返回预览
        </button>
      );
    return (
      <>
        <p role="status">
          {repaired.length
            ? "已用" +
              shotNumbers(repaired) +
              "的文案补上画面。可以重新制作预览。"
            : p.revision
              ? "审片时的局部修改只保留在原版。"
              : review
                ? "制作新预览后，就能看到刚才的调整。"
                : p.mode === "online"
                  ? "镜头已排好。先看一版，再告诉剪辑师哪里想改。"
                  : "镜头已排好，预览后还能调整。"}
        </p>
        <button className="btn primary" disabled={locked} onClick={preview}>
          {review ? "制作新预览" : "制作预览"}
        </button>
      </>
    );
  }
  return (
    <div className="storyOverview">
      <Filmstrip {...{ p, lines, cards, openEditor }} />
      <h2 tabIndex={-1} data-board-title>
        {plan.title === "本地快剪" ? p.name : plan.title || p.name}
      </h2>
      <p className="storyLength">
        约 {durationText(Math.round(duration) || duration)} · {lines.length}{" "}
        个镜头
      </p>
      <div className="storyNext">{nextStep()}</div>
      <div className="storyTools">
        {review && !showOriginal && <button onClick={review}>看原预览</button>}
        {plan.story && (
          <button onClick={() => show("script")} aria-haspopup="dialog">
            <BookOpen />
            查看剧本
          </button>
        )}
        {!hasFix && !(needsRewrite && !rewrite) && (
          <button onClick={() => openEditor(ids)}>
            <Film />
            调整镜头
          </button>
        )}
        {(hasNotes || rewrite || showOriginal) && (
          <button
            onClick={() => show("more")}
            aria-label="更多选项"
            title="更多选项"
            aria-haspopup="dialog"
          >
            <Ellipsis />
          </button>
        )}
      </div>
      {sheet === "more" && (
        <Modal title="更多选项" className="storySheet storyMenu" close={close}>
          {hasNotes && (
            <button onClick={() => show("notes")}>
              <Info />
              制作提醒
              <ChevronRight />
            </button>
          )}
          {showOriginal && (
            <button
              disabled={locked}
              onClick={() => {
                close();
                preview();
              }}
            >
              <RotateCw />
              重新制作预览
              <ChevronRight />
            </button>
          )}
          {rewrite && (
            <button onClick={() => show("rewrite")} disabled={locked}>
              <PencilLine />
              重写分镜
              <ChevronRight />
            </button>
          )}
        </Modal>
      )}
      {sheet === "script" && (
        <Modal
          title="剧本"
          className="storySheet screenplaySheet"
          close={close}
        >
          <Screenplay p={p} lines={lines} />
        </Modal>
      )}
      {sheet === "redraw" && redraw && (
        <Modal
          title={"补画 " + retry.length + " 个镜头？"}
          className="storySheet storyRedraw"
          close={close}
        >
          <div className="stack">
            <p>
              只补画{shotNumbers(numbers(retry))}，其余镜头
              {edited ? "和你的手动修改" : ""}
              都会保留。原稿可以在「历史版本」里找到。
            </p>
            {!!p.conversation?.outstanding?.length && (
              <p>对话里还没处理的要求会留到之后。</p>
            )}
            <p className="muted">
              这一步会调用文字模型，由服务商按用量计费。补画后不会自动制作预览。
            </p>
            <div className="row">
              <button className="btn" onClick={close}>
                取消
              </button>
              <button
                className="btn primary"
                disabled={locked}
                onClick={() => {
                  const payload = changes(retry);
                  close();
                  if (payload) act("redraw", { lines: payload, shots: retry });
                }}
              >
                确认补画
              </button>
            </div>
          </div>
        </Modal>
      )}
      {sheet === "rewrite" && (
        <Modal title="重写分镜" className="storySheet" close={close}>
          <RewriteForm
            p={p}
            act={(action, data) => {
              close();
              act(action, data);
            }}
          />
        </Modal>
      )}
      {sheet === "notes" && (
        <Modal title="制作提醒" className="storySheet" close={close}>
          <div className="storyNotes">
            {!issue && <p className="muted">这些建议不影响制作预览。</p>}
            {notes.map(({ text, numbers }) => (
              <div key={text}>
                <p>{text}</p>
                {numbers.length > 0 && <small>{shotNumbers(numbers)}</small>}
              </div>
            ))}
            {questions.length > 0 && (
              <details open={!notes.length}>
                <summary>剧本里还可以补充的细节</summary>
                {questions.map((q) => (
                  <p key={q}>{q}</p>
                ))}
              </details>
            )}
          </div>
        </Modal>
      )}
    </div>
  );
}

export function Storyboard({
  p,
  act,
  review,
  notify,
  locked,
  reload,
}: Props & { notify: Notify; locked: boolean; reload: () => void }) {
  return (
    <div className="storyboard">
      <Board
        project={p}
        busy={locked}
        reload={reload}
        notify={notify}
        onRender={(lines) => act("render", { lines })}
        overview={(state) => (
          <Overview p={p} act={act} review={review} {...state} />
        )}
      />
    </div>
  );
}
