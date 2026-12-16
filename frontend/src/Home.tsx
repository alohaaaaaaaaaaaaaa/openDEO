import { useEffect, useRef, useState } from "react";
import {
  Play,
  SlidersHorizontal,
  SquarePen,
  X,
  ChevronLeft,
} from "lucide-react";
import { api, defaultPrefs, remember, saved } from "./api";
import {
  Attach,
  FileThumb,
  PreferencesPanel,
  enter,
  upload,
  Modal,
  type Notify,
} from "./ui";
import type { Project, Settings } from "./types";

type Draft = {
  text: string;
  name: string;
  files: File[];
  working: string;
  budget?: number;
};
const emptyDraft: Draft = { text: "", name: "", files: [], working: "" };

// File objects belong to this tab. Only the story started on the home page
// also keeps its text in session storage.
export function useDraft(newProject = false) {
  return useState<Draft>(() => ({
    ...emptyDraft,
    text: newProject ? "" : saved("idea", ""),
  }));
}

const films = [
  {
    id: "book",
    title: "小书房这一周",
    duration: "0:15",
    line: "一周借出 120 本书，猜猜周日借走了几本？",
    note: "一周借出 120 本书，猜猜周日借走了几本？三本书排成一张图，答案就藏在书脊上。",
  },
  {
    id: "bakery",
    title: "街角的灯",
    duration: "0:21",
    line: "天还没亮，街角的面包店先亮起了灯。",
    note: "开头和结尾是同一扇亮着灯的窗。中间留了五秒，看面包在烤箱里慢慢鼓起来。",
  },
  {
    id: "lamp",
    title: "折光之间",
    duration: "0:15",
    line: "靠近一盏纸灯，看折痕怎样塑造光。",
    note: "灯亮起来，纸上的折痕一明一暗。灯罩再多一层纸，桌面上同一个位置会暗多少？",
  },
];
export function Home({
  gallery,
  newProject = false,
  editingIdea,
  draft,
  returnTo = "projects",
  startFromFilm,
  examples,
  settings,
  notify,
  openSettings,
}: {
  gallery: boolean;
  newProject?: boolean;
  editingIdea?: boolean;
  draft?: ReturnType<typeof useDraft>;
  returnTo?: "projects" | "home" | "showcase";
  startFromFilm: () => void;
  examples: string[];
  settings: Settings;
  notify: Notify;
  openSettings: (uses?: string) => void;
}) {
  const localDraft = useDraft(newProject);
  const [{ text, name, files, working, budget }, setDraft] =
    draft ?? localDraft;
  const [localIdea, setLocalIdea] = useState(() => location.hash === "#idea");
  const creating = newProject || (editingIdea ?? localIdea);
  const prefs = {
    ...defaultPrefs(settings),
    limit_cny: budget ?? settings.limit_cny,
  };
  const [show, toggle] = useState(false),
    [film, select] = useState<(typeof films)[number]>();
  const [hover, drag] = useState(false),
    input = useRef<HTMLTextAreaElement>(null);
  const available = !!text.trim() || !!files.length;
  useEffect(() => {
    if (!gallery && creating && !files.length) input.current?.focus();
  }, [gallery, creating]);
  function change(values: Partial<Draft>) {
    setDraft((prev) => ({ ...prev, ...values }));
  }
  function write(text: string) {
    change({ text });
    if (!newProject) remember("idea", text || null);
  }
  function progress(working: string) {
    change({ working });
  }
  function create(open: boolean) {
    if (newProject) return;
    if (editingIdea === undefined) setLocalIdea(open);
    location.hash = open ? "idea" : "home";
  }
  function add(batch: File[]) {
    if (working) return;
    if (batch.length) {
      setDraft((prev) => ({ ...prev, files: prev.files.concat(batch) }));
      create(true);
    }
  }
  function cancel() {
    if (
      (available || name.trim()) &&
      !window.confirm("放弃这次填写的内容？原始素材会保留。")
    )
      return;
    setDraft(emptyDraft);
    location.replace("#" + returnTo);
  }
  async function start() {
    if (working || !available) return;
    const origin = location.hash;
    // The library and a film can both open #new with different drafts.
    const composer = input.current;
    const stillHere = () =>
      location.hash === origin && input.current === composer;
    progress("正在创建项目");
    const title =
      name.trim() ||
      text
        .trim()
        .split(/[，。！？,\n]/)[0]
        .replace(/^(我想|帮我|请帮我|想)(做|剪|拍)?(一个|一支|一段)?/, "")
        .slice(0, 24) ||
      files[0]?.name.replace(/\.[^.]+$/, "") ||
      "新作品";
    let id = "";
    try {
      const p = await api<Project>("create", {
        name: title.slice(0, 80),
        options: prefs,
      });
      id = p.id;
      remember("brief:" + id, text.trim() || null);
      const errors = await upload(id, files, progress);
      if (text.trim()) {
        progress("正在保存想法");
        await api(id + "/brief", {
          text: text.trim(),
          run: p.run,
        });
        remember("brief:" + id, null);
      }
      if (errors.length) remember("errors:" + id, errors);
      if (!stillHere()) notify("项目已创建，可在「我的项目」中查看。");
    } catch (err) {
      notify((err as Error).message);
    } finally {
      if (id) {
        setDraft(emptyDraft);
        if (!newProject) remember("idea", null);
        // Finishing an upload must not override navigation away from the editor.
        if (stillHere()) location.replace("#" + id);
      } else progress("");
    }
  }
  return (
    <main
      className={
        "home" + (gallery ? " gallery" : "") + (hover ? " dropping" : "")
      }
      onDragOver={(e) => {
        if (!gallery && !working && e.dataTransfer.types.includes("Files")) {
          e.preventDefault();
          drag(true);
        }
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node)) drag(false);
      }}
      onDrop={(e) => {
        e.preventDefault();
        drag(false);
        if (!gallery) {
          if (
            Array.from(e.dataTransfer.items).some(
              (item) => item.webkitGetAsEntry?.()?.isDirectory,
            )
          ) {
            notify("请选择文件夹里的文件，再一起拖入。");
            return;
          }
          add(Array.from(e.dataTransfer.files));
        }
      }}
    >
      {!gallery && !creating && (
        <div className="welcome">
          <div className="trio" aria-hidden="true">
            <img src="/assets/evening.webp" alt="" />
            <img src="/assets/brass.webp" alt="" />
            <img src="/assets/meadow.webp" alt="" />
          </div>
          <h1>开始创作</h1>
          <p>把素材拖到这里，或从一个故事开始。</p>
          <div className="row entryActions">
            <Attach label="选择素材" disabled={!!working} add={add} />
            <button className="btn" onClick={() => create(true)}>
              <SquarePen />
              写下想法
            </button>
          </div>
        </div>
      )}
      {!gallery && creating && (
        <div className="createview">
          <div className="row between createtitle">
            {newProject ? (
              <button
                className="quietlink cancelCreation"
                onClick={cancel}
                disabled={!!working}
              >
                取消
              </button>
            ) : (
              <button
                className="icon"
                aria-label="返回创作首页"
                onClick={() => create(false)}
                disabled={!!working}
              >
                <ChevronLeft />
              </button>
            )}
            <h1>新建项目</h1>
            <button
              className="icon"
              aria-label="剪辑选项"
              title="剪辑选项"
              onClick={() => toggle(true)}
              disabled={!!working}
            >
              <SlidersHorizontal />
            </button>
          </div>
          <div className="composer">
            {newProject && (
              <input
                className="creationName"
                type="text"
                placeholder="项目名称（选填）"
                aria-label="项目名称"
                value={name}
                maxLength={100}
                onChange={(e) => change({ name: e.target.value })}
                disabled={!!working}
                onKeyDown={(e) => {
                  if (
                    e.key === "Enter" &&
                    !e.nativeEvent.isComposing &&
                    e.keyCode !== 229
                  )
                    input.current?.focus();
                }}
              />
            )}
            {files.length > 0 && (
              <div className="attachments">
                {files.map((f, i) => (
                  <div key={i} title={f.name}>
                    <FileThumb file={f} />
                    <span>{f.name}</span>
                    <button
                      className="icon"
                      disabled={!!working}
                      aria-label={"移除 " + f.name}
                      onClick={() =>
                        change({ files: files.filter((a) => a !== f) })
                      }
                    >
                      <X />
                    </button>
                  </div>
                ))}
              </div>
            )}
            <textarea
              disabled={!!working}
              rows={3}
              ref={input}
              placeholder="拖进素材或写下故事，AI都能感知你的意图并规划。"
              value={text}
              maxLength={24000}
              onChange={(e) => write(e.target.value)}
              aria-label="说说你的想法"
              onKeyDown={(e) => enter(e, start)}
            />
            <div className="row controls">
              <Attach disabled={!!working} add={add} />
              <span role="status">{working}</span>
              <button
                className="btn primary"
                title="创建项目，先确认剪辑要求"
                disabled={!available || !!working}
                onClick={start}
              >
                创建项目
              </button>
            </div>
          </div>
          <p className="muted">
            {prefs.limit_cny > 0
              ? "AI 会自主找素材、生成画面"
              : "AI 会自主找素材、制作动画"}
          </p>
        </div>
      )}
      {(gallery || !creating) && (
        <section className="showcase">
          {gallery ? (
            <h1>短片放映</h1>
          ) : (
            <h2>{examples.length ? "短片放映" : "创作灵感"}</h2>
          )}
          <div className="filmstrip">
            {films.map((f) => (
              <button className="sample" key={f.id} onClick={() => select(f)}>
                <div>
                  <img src={"/assets/" + f.id + ".webp"} alt="" />
                  <i>
                    {examples.includes(f.id) ? (
                      <Play fill="white" />
                    ) : (
                      <SquarePen />
                    )}
                  </i>
                  {examples.includes(f.id) && <span>{f.duration}</span>}
                </div>
                <h3>{f.title}</h3>
                {gallery && <p>{f.line}</p>}
              </button>
            ))}
          </div>
        </section>
      )}
      {film && (
        <Modal
          title={film.title}
          close={() => select(undefined)}
          className="screen"
        >
          <div className="stack">
            {examples.includes(film.id) ? (
              <video
                src={"/examples/" + film.id + ".mp4"}
                autoPlay
                playsInline
                controls
              />
            ) : (
              <img src={"/assets/" + film.id + ".webp"} alt="" />
            )}
            <p>{film.note}</p>
            <button className="btn primary" onClick={startFromFilm}>
              <SquarePen />
              我也有想法开始
            </button>
          </div>
        </Modal>
      )}
      {show && (
        <PreferencesPanel
          prefs={prefs}
          connectMedia={
            settings.provider === "compatible" && !settings.has_minimax_key
              ? openSettings
              : undefined
          }
          close={() => toggle(false)}
          save={(p) => change({ budget: p.limit_cny })}
        />
      )}
      {hover && <div className="dropTarget">松开，添加到这支视频</div>}
    </main>
  );
}
