import { useState, useEffect, useRef } from "react";
import {
  ArrowRight,
  FileText,
  SlidersHorizontal,
  NotebookPen,
  CircleCheck,
  X,
  Music,
  BookOpen,
  Info,
  PencilLine,
  ChevronRight,
} from "lucide-react";
import { api, base } from "./api";
import type { Project, Act, Options, Shot } from "./types";
import { Attach, Modal, formatSize, upload, type Notify } from "./ui";
import { Board } from "./Board";
import { ProductionNotice, RewriteForm } from "./Review";
import { storyboardNotes } from "./storyboardNotes";
import "./storyboard.css";

type Props = { p: Project; act: Act; notify: Notify };
export function Import({
  p,
  act,
  notify,
  prefs,
  locked,
  options,
  configured,
  missingMedia,
  settings,
  reload,
  editIdea,
  setLock,
  problems,
}: Props & {
  prefs: Options;
  locked: boolean;
  options: () => void;
  configured: boolean;
  missingMedia: string;
  settings: () => void;
  reload: () => void;
  editIdea: () => void;
  setLock: (b: boolean) => void;
  problems: (s: string[]) => void;
}) {
  const [progress, show] = useState(""),
    [hover, drag] = useState(false);
  async function add(files: File[]) {
    if (locked || !files.length) return;
    setLock(true);
    try {
      const errors = await upload(p.id, files, show);
      problems(errors);
      reload();
    } catch (e) {
      notify((e as Error).message);
      reload();
    } finally {
      show("");
      setLock(false);
    }
  }
  async function remove(name: string) {
    if (!window.confirm("移除「" + name + "」的项目副本？原件会保留。")) return;
    setLock(true);
    try {
      await api(p.id + "/remove", { name });
      reload();
    } catch (e) {
      notify((e as Error).message);
    } finally {
      setLock(false);
    }
  }
  const visual = p.files.some((f) => ["image", "video"].includes(f.kind));
  const brief = p.conversation.brief;
  const ready = !!(p.files.length || brief);
  const blocked = !!p.missingImports?.length || locked;
  function analyze() {
    if (!ready || blocked) return;
    if (!configured || missingMedia) {
      settings();
      return;
    }
    const shared = [
      brief && "剪辑要求",
      p.files.length && "文件名",
      p.files.some((f) => f.kind === "doc") && "文稿节选",
      visual && "画面缩略图",
    ]
      .filter(Boolean)
      .join("、");
    const speech = prefs.asr
      ? "还会将音频发给 MiniMax，把说话声转成文字。"
      : "";
    if (
      window.confirm(
        "将把" +
          shared +
          "发送给你设置的服务。" +
          speech +
          "分析可能产生费用。确认开始？",
      )
    )
      act("understand", { settings: { ...prefs, notes: brief } });
  }
  return (
    <div
      className={"intake stack" + (hover ? " hover" : "")}
      onDragOver={(e) => {
        e.preventDefault();
        drag(true);
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node)) drag(false);
      }}
      onDrop={(e) => {
        e.preventDefault();
        drag(false);
        if (
          Array.from(e.dataTransfer.items).some(
            (item) => item.webkitGetAsEntry?.()?.isDirectory,
          )
        ) {
          notify("请先打开文件夹，选择其中的素材。");
          return;
        }
        add(Array.from(e.dataTransfer.files));
      }}
    >
      <header className="row between">
        <h2>确认剪辑</h2>
        <button
          title="剪辑选项"
          aria-label="剪辑选项"
          className="icon"
          onClick={options}
          disabled={locked}
        >
          <SlidersHorizontal />
        </button>
      </header>
      {p.files.length > 0 && (
        <div className="materials">
          {p.files.map((f) => {
            const url =
              "/api/" + p.id + "/media?name=" + encodeURIComponent(f.name);
            return (
              <div key={f.name}>
                <div>
                  {f.kind === "image" ? (
                    <img loading="lazy" src={url} alt="" />
                  ) : f.kind === "video" ? (
                    <video muted preload="metadata" src={url + "#t=0.1"} />
                  ) : f.kind === "audio" ? (
                    <Music />
                  ) : (
                    <FileText />
                  )}
                  <button
                    className="icon"
                    title="移除副本"
                    aria-label={"移除 " + f.name}
                    disabled={locked}
                    onClick={() => remove(f.name)}
                  >
                    <X />
                  </button>
                </div>
                <p title={f.name + " · " + formatSize(f.bytes)}>{f.name}</p>
              </div>
            );
          })}
        </div>
      )}
      {brief ? (
        <p className="intakeBrief">{brief}</p>
      ) : (
        !visual && <p className="muted">添加素材，或写下你的想法。</p>
      )}
      <div className="row wrap intakeActions">
        <Attach add={add} disabled={locked} />
        <button className="btn plain" onClick={editIdea} disabled={locked}>
          <NotebookPen />
          我的想法
        </button>
        {progress && <small>{progress}</small>}
      </div>
      {ready && (
        <footer className="stack">
          <p className="muted">
            {!configured
              ? "项目已保存。设置 MiniMax 密钥后，就能开始分析。"
              : missingMedia
                ? "本片需要" +
                  missingMedia +
                  (missingMedia === "生成图片和视频"
                    ? "。请补充 MiniMax 密钥，或在「剪辑选项」关闭画面生成。"
                    : "。请补充 MiniMax 密钥，原有策划模型会保留。")
                : !visual && !prefs.limit_cny
                  ? "先看看 AI 推荐的剪法。稍后可以添加素材，或在「剪辑选项」里开启画面生成。"
                  : "AI 会推荐剪法，等你确认后再编排镜头。"}
          </p>
          <button className="btn primary" disabled={blocked} onClick={analyze}>
            {configured && !missingMedia ? "开始分析" : "设置 MiniMax 密钥"}
          </button>
        </footer>
      )}
    </div>
  );
}
function durationText(seconds: number) {
  const minutes = Math.floor(seconds / 60);
  const rest = Number((seconds % 60).toFixed(2));
  if (!minutes) return rest + " 秒";
  return rest ? minutes + " 分 " + rest + " 秒" : minutes + " 分钟";
}

export function Direction({ p, act }: Props) {
  const choice = p.suggestion;
  const [more, show] = useState(!choice?.answers);
  const ref = useRef<HTMLIFrameElement>(null);
  useEffect(() => {
    function receive(e: MessageEvent) {
      if (
        e.origin === location.origin &&
        ref.current &&
        e.source === ref.current.contentWindow &&
        e.data?.type === "va-answers"
      ) {
        const frame = ref.current;
        Promise.resolve(act("answers", { answers: e.data.answers })).finally(
          () => {
            if (frame.isConnected)
              frame.contentWindow?.postMessage(
                { type: "va-answers-retry" },
                location.origin,
              );
          },
        );
      }
    }
    window.addEventListener("message", receive);
    return () => window.removeEventListener("message", receive);
  }, [act]);
  if (!more && choice)
    return (
      <div className="centerstage stack">
        <p className="muted">
          推荐方向
          {choice.duration_s ? " · " + durationText(choice.duration_s) : ""}
        </p>
        <h2>{choice.name}</h2>
        <p>{choice.logline}</p>

        <div className="row wrap">
          <button className="btn" onClick={() => show(true)}>
            看看怎么剪
          </button>
          <button
            className="btn primary"
            onClick={() => act("answers", { answers: choice.answers })}
          >
            按推荐继续 <ArrowRight />
          </button>
        </div>
      </div>
    );
  return (
    <div className="stack">
      <iframe
        title="素材理解和方向"
        id="report"
        ref={ref}
        src={base(p) + "report.html"}
        onLoad={({ currentTarget }) => {
          // Saved reports carry their original CSS. Fix only the displayed copy.
          const grid =
            currentTarget.contentDocument?.querySelector<HTMLElement>(
              "#g1 > .grid",
            );
          if (
            grid &&
            getComputedStyle(grid).display === "grid" &&
            ["normal", "stretch"].includes(getComputedStyle(grid).alignItems)
          )
            grid.style.alignItems = "start";
        }}
      />
    </div>
  );
}
export function Script({ act }: Pick<Props, "act">) {
  return (
    <div className="centerstage stack">
      <CircleCheck />
      <h2>剪辑方向已确定</h2>
      <p className="muted">
        下一步用 AI 编排镜头，可能产生模型费用。
        <br />
        你可以先看分镜，再决定是否制作。
      </p>
      <button className="btn primary" onClick={() => act("script")}>
        生成分镜 <ArrowRight />
      </button>
    </div>
  );
}

function Screenplay({ p }: { p: Project }) {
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

  return (
    <div className="screenplay">
      {story.promise && <p className="storyPromise">{story.promise}</p>}
      {story.opening && <p>{story.opening}</p>}
      {story.beats?.map(
        (b, i) =>
          b && (
            <section key={i}>
              <h3>{b.beat}</h3>
              {(b.narration || b.discovery) && (
                <p>{b.narration || b.discovery}</p>
              )}
              {(b.material || b.turn) && (
                <p className="muted">
                  {[b.material, b.turn].filter(Boolean).join(" ")}
                </p>
              )}
            </section>
          ),
      )}
      {story.payoff && <p>{story.payoff}</p>}
      {story.sound_motif && <p className="muted">{story.sound_motif}</p>}
      {skillLabels.length > 0 && (
        <p className="muted">本版使用了 {skillLabels.join("、")}</p>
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

function StoryboardHeader({
  p,
  act,
  lines,
  locked,
  reveal,
}: {
  p: Project;
  act: Act;
  lines: Shot[];
  locked: boolean;
  reveal: (index: number) => void;
}) {
  const [sheet, show] = useState<"script" | "rewrite" | "notes">();
  const close = () => show(undefined);
  const plan = p.plan!;
  const { gaps, checks, questions } = storyboardNotes(p, lines);
  const repaired = lines.flatMap(({ id, visual }, i) =>
    p.repairedShots?.includes(id) && visual.type !== "user" ? [i + 1] : [],
  );
  const hasNotes = checks.length > 0 || questions.length > 0;
  return (
    <div className="storyHeading">
      <h2>{plan.title === "本地快剪" ? p.name : plan.title || p.name}</h2>
      <div className="storyTools">
        {plan.story && (
          <button onClick={() => show("script")} aria-haspopup="dialog">
            <BookOpen /> 查看剧本
          </button>
        )}
        {p.mode === "online" && !p.productionIssue?.question && (
          <button
            onClick={() => show("rewrite")}
            aria-haspopup="dialog"
            disabled={locked}
          >
            <PencilLine /> 重写分镜
          </button>
        )}
        {hasNotes && (
          <button onClick={() => show("notes")} aria-haspopup="dialog">
            <Info /> 制作提醒
          </button>
        )}
      </div>
      {p.revision && (
        <p className="muted">
          这里是制作时的分镜。审片时的局部修改会留在原预览里。
        </p>
      )}
      {p.productionIssue &&
        (plan.lines === lines || p.productionIssue.code === "decision") && (
          <ProductionNotice
            onBoard
            p={p}
            act={act}
            locked={locked}
            fix={
              ["recording", "footage", "motion", "illustration"].includes(
                p.productionIssue.code,
              )
                ? () =>
                    reveal(
                      Math.max(
                        0,
                        lines.findIndex((line) =>
                          p.productionIssue?.shots?.includes(line.id),
                        ),
                      ),
                    )
                : undefined
            }
          />
        )}
      {repaired.length > 0 && (
        <p className="muted" role="status">
          已用{shotNumbers(repaired)}的文案补上画面。
          {!gaps.length && "可以重新制作预览。"}
        </p>
      )}
      {gaps.length === 1 && (
        <div className="storyGaps">
          <GapAction gap={gaps[0]} locked={locked} reveal={reveal} />
        </div>
      )}
      {gaps.length > 1 && (
        <details className="storyGaps">
          <summary>
            有 {gaps.length} 个镜头缺少画面
            <ChevronRight />
          </summary>
          {gaps.map((gap) => (
            <GapAction key={gap.id} gap={gap} locked={locked} reveal={reveal} />
          ))}
        </details>
      )}
      {sheet === "script" && (
        <Modal
          title="剧本"
          className="storySheet screenplaySheet"
          close={close}
        >
          <Screenplay p={p} />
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
            {!p.productionIssue && (
              <p className="muted">这些建议不影响制作预览。</p>
            )}
            {checks.map(({ text, numbers }) => (
              <div key={text}>
                <p>{text}</p>
                {numbers.length > 0 && <small>{shotNumbers(numbers)}</small>}
              </div>
            ))}
            {questions.length > 0 && (
              <details open={!checks.length}>
                <summary>剧本里还可以补充的细节</summary>
                {questions.map((question) => (
                  <p key={question}>{question}</p>
                ))}
              </details>
            )}
          </div>
        </Modal>
      )}
    </div>
  );
}

function GapAction({
  gap,
  locked,
  reveal,
}: {
  gap: { number: number; seconds?: number };
  locked: boolean;
  reveal: (index: number) => void;
}) {
  return (
    <button disabled={locked} onClick={() => reveal(gap.number - 1)}>
      <span>
        第 {gap.number} 镜缺少{gap.seconds ? " " + gap.seconds + " 秒" : ""}画面
      </span>
      <span>
        更换画面
        <ChevronRight />
      </span>
    </button>
  );
}

export function Storyboard({
  p,
  act,
  notify,
  locked,
  reload,
}: Props & { locked: boolean; reload: () => void }) {
  return (
    <div className="storyboard">
      <Board
        project={p}
        header={(lines, reveal) => (
          <StoryboardHeader
            p={p}
            act={act}
            lines={lines}
            reveal={reveal}
            locked={locked}
          />
        )}
        busy={locked}
        reload={reload}
        notify={notify}
        onRender={(lines) => act("render", { lines })}
      />
    </div>
  );
}
