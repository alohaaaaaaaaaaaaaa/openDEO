import { useState, useEffect, useRef } from "react";
import {
  ArrowRight,
  FileText,
  SlidersHorizontal,
  NotebookPen,
  CircleCheck,
  X,
  Music,
} from "lucide-react";
import { api, base, durationText } from "./api";
import type { Project, Act, Options } from "./types";
import { Attach, formatSize, upload, type Notify } from "./ui";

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
          "AI 服务商可能按用量计费。确认开始？",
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
        下一步用 AI 编排镜头，服务商按用量计费。
        <br />
        你可以先看分镜，再决定是否制作。
      </p>
      <button className="btn primary" onClick={() => act("script")}>
        生成分镜 <ArrowRight />
      </button>
    </div>
  );
}

export { Storyboard } from "./Storyboard";
