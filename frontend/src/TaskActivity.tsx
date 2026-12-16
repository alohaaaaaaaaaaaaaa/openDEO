import { useEffect, useState, useRef } from "react";
import { Check, ChevronDown, LoaderCircle } from "lucide-react";
import { api, tasks, timecode } from "./api";
import type { Activity, Project } from "./types";
import "./activity.css";

type Step = Activity["steps"][number];
const stages: Record<string, string> = {
  materials: "查看素材",
  story: "梳理内容线索",
  perspectives: "分析剪辑需求",
  compare: "核对剪辑要求",
  directions: "构思剪辑方向",
  report: "整理备选方案",
  script: "编写脚本",
  shots: "编排镜头",
  illustrate: "绘制动画",
  narration: "准备旁白",
  visuals: "准备画面",
  assemble: "剪接画面",
  sound: "调整声音",
  review: "审看片子",
  export: "输出视频",
  quality: "检查影片",
};

function title(step: Step, idea: boolean) {
  if (step.code === "materials" && idea) return "阅读你的想法";
  return stages[step.code] ?? "处理项目";
}

const explanationHints = {
  deepseek: "DeepSeek 提供的分析说明",
  minimax: "MiniMax 提供的分析说明",
  summary: "模型提供的分析摘要",
};
type Explanation = { kind: keyof typeof explanationHints; text: string };
const answerHint = "这一步交给剪辑程序的方案原文，生成中还会变化";
type Live = Activity & {
  outputs?: string[];
  explanations?: (Explanation | null)[];
};

function LiveText({
  text,
  label,
  index,
}: {
  text: string;
  label: string;
  index: number;
}) {
  const scroll = useRef<HTMLPreElement>(null);
  const follow = useRef(true);
  useEffect(() => {
    follow.current = true;
  }, [index, label]);
  useEffect(() => {
    const view = scroll.current;
    if (view && follow.current) view.scrollTop = view.scrollHeight;
  }, [index, label, text]);
  return (
    <pre
      ref={scroll}
      tabIndex={0}
      aria-label={label}
      onScroll={(e) => {
        const view = e.currentTarget;
        follow.current =
          view.scrollHeight - view.scrollTop - view.clientHeight < 24;
      }}
    >
      {text}
    </pre>
  );
}

function Output({
  texts,
  explanations,
}: {
  texts: string[];
  explanations?: Live["explanations"];
}) {
  const [selected, select] = useState(0);
  const [readingNote, showNote] = useState(false);
  const index = Math.min(selected, texts.length - 1);
  const note = explanations?.[index];
  const answer = texts[index];
  const showingNote = readingNote && !!note;
  const text = showingNote ? note.text : answer;
  return (
    <div className="live-output">
      <div className="row between live-heading">
        <div className="live-views">
          {note && (
            <button
              type="button"
              title={explanationHints[note.kind]}
              aria-expanded={answer ? undefined : showingNote}
              aria-pressed={answer ? showingNote : undefined}
              onClick={() => showNote(!!answer || !showingNote)}
            >
              分析思路
              {!answer && <ChevronDown aria-hidden="true" />}
            </button>
          )}
          {answer &&
            (note ? (
              <button
                type="button"
                title={answerHint}
                aria-pressed={!showingNote}
                onClick={() => showNote(false)}
              >
                剪辑方案
              </button>
            ) : (
              <small title={answerHint}>剪辑方案</small>
            ))}
        </div>
        {texts.length > 1 && (
          <div role="group" aria-label="同时生成的回复">
            {texts.map((_, i) => (
              <button
                type="button"
                key={i}
                aria-pressed={i === index}
                aria-label={"回复 " + (i + 1)}
                onClick={() => {
                  if (i !== index) showNote(false);
                  select(i);
                }}
              >
                {i + 1}
              </button>
            ))}
          </div>
        )}
      </div>
      {text && (
        <LiveText
          label={showingNote ? "分析思路" : "剪辑方案"}
          text={text}
          index={index}
        />
      )}
    </div>
  );
}

function count(step: Step, idea: boolean) {
  return step.total && !(idea && step.code === "materials")
    ? ` · ${step.done}/${step.total}`
    : "";
}

type Props = {
  project: Project;
  disconnected: boolean;
  onChat?: () => void;
};

export function TaskActivity({ project, disconnected, onChat }: Props) {
  const { busy, id, run } = project;
  const [open, expand] = useState(false);
  const [live, setLive] = useState<Live>();
  useEffect(() => {
    if (!open || !id || !busy) return;
    const controller = new AbortController();
    let timer: number;
    async function read() {
      try {
        const data = await api<Live>(
          id + "/activity",
          undefined,
          controller.signal,
        );
        if (!controller.signal.aborted && Array.isArray(data.steps))
          setLive(data);
      } catch {
        // Fall back to the workspace poll without showing stale provider text.
        if (!controller.signal.aborted) setLive(undefined);
      }
      if (!controller.signal.aborted)
        timer = window.setTimeout(read, document.hidden ? 1200 : 280);
    }
    void read();
    return () => {
      controller.abort();
      clearTimeout(timer);
      setLive(undefined);
    };
  }, [open, id, run, busy]);
  const activity =
    live && live.elapsed >= (project.activity?.elapsed ?? 0)
      ? live
      : project.activity;
  const steps = activity?.steps ?? [];
  const current = steps.at(-1);
  const outputs =
    current &&
    current.code !== "illustrate" &&
    live?.steps.at(-1)?.code === current.code
      ? live.outputs
      : undefined;
  const idea = busy === "understand" && !project.files.length;
  const elapsed = Math.floor(activity?.elapsed ?? 0);
  const [stale, setStale] = useState(false);
  useEffect(() => {
    setStale(false);
    const timer = window.setTimeout(() => setStale(true), 8000);
    return () => clearTimeout(timer);
  }, [project]);
  const paused = disconnected || stale;
  const headline = paused
    ? "等待工作台更新进度"
    : current
      ? "正在" + title(current, idea)
      : tasks[busy] || "正在处理";
  return (
    <div className="task-activity">
      <h2 role="status">
        {!paused && <LoaderCircle className="spin" aria-hidden="true" />}
        <span>{headline}</span>
      </h2>
      {activity && (
        <details
          className="task-details"
          onToggle={(e) => expand(e.currentTarget.open)}
        >
          <summary>
            <span className="task-more">查看进度</span>
            <span className="task-less">收起进度</span>
            <span className="task-clock" aria-live="off">
              {timecode(elapsed)}
            </span>
            <ChevronDown aria-hidden="true" />
          </summary>
          <div className="task-log">
            {steps.length > 0 && (
              <ol aria-label="剪辑师的工作进度">
                {steps.map((step, index) => {
                  const next = steps[index + 1];
                  const seconds = (next?.at ?? activity.elapsed) - step.at;
                  return (
                    <li
                      key={step.code + ":" + index}
                      aria-current={next ? undefined : "step"}
                    >
                      {next ? (
                        <Check aria-label="已完成" />
                      ) : (
                        <i aria-hidden="true" />
                      )}
                      <span>
                        {title(step, idea)}
                        {count(step, idea)}
                      </span>
                      <span className="task-duration">
                        {seconds < 1
                          ? "不到 1 秒"
                          : timecode(Math.floor(seconds))}
                      </span>
                    </li>
                  );
                })}
              </ol>
            )}
            {paused ? (
              <p>暂时没有收到新进度，重新连接后会自动更新。</p>
            ) : outputs?.length ? (
              <Output
                key={current?.code}
                texts={outputs}
                explanations={live?.explanations}
              />
            ) : activity.waiting ? (
              <p className="task-wait">正在等待模型回复</p>
            ) : null}
          </div>
        </details>
      )}
      {activity?.question && (
        <div className="liveQuestion" aria-live="polite">
          <strong>{activity.question}</strong>
          <p>剪辑师会保留这部分，预览做好后等你决定。</p>
        </div>
      )}
      {onChat && (
        <button className="quietlink" onClick={onChat}>
          {project.conversation.pending ? "查看新留言" : "给剪辑师留言"}
        </button>
      )}
    </div>
  );
}
