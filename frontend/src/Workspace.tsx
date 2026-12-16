import { useState, useEffect, useRef, useCallback } from "react";
import {
  ChevronLeft,
  ChevronDown,
  Pencil,
  SlidersHorizontal,
  FolderOpen,
  History,
  MessageCircle,
  Settings as SettingsIcon,
  ArchiveRestore,
  Ellipsis,
  Scissors,
} from "lucide-react";
import { api, defaultPrefs, mediaUses, saved, remember, stages } from "./api";
import type { Settings, Stage, Project, Summary, Options, Act } from "./types";
import {
  enter,
  Modal,
  PreferencesPanel,
  QuickCutPanel,
  type Notify,
} from "./ui";
import { CostApproval, type Quote } from "./Decisions";
import { TaskActivity } from "./TaskActivity";
import { Conversation } from "./Conversation";
import { Import, Direction, Script, Storyboard } from "./Stages";
import { Review, Delivery } from "./Review";
import "./workspace.css";

type Props = {
  id: string;
  settings: Settings;
  notify: Notify;
  openSettings: (uses?: string) => void;
  openFiles: (p: Summary) => void;
};
export function Workspace({
  id,
  settings,
  notify,
  openSettings,
  openFiles,
}: Props) {
  const [p, load] = useState<Project>(),
    [locked, lock] = useState(false),
    [error, fail] = useState("");
  const [step, setStep] = useState<Stage>(),
    [panel, show] = useState(""),
    [name, rename] = useState("");
  const [visible, toggle] = useState(false),
    [errors, problems] = useState(() => saved<string[]>("errors:" + id, []));
  const draftKey = "brief:" + id;
  const [idea, setIdea] = useState<string | null>(() => saved(draftKey, null)),
    [ideaError, setIdeaError] = useState("");
  const [quote, setQuote] = useState<Quote>();
  const [prefs, setPrefs] = useState(() => defaultPrefs(settings));
  const serial = useRef(0),
    prior = useRef(settings),
    content = useRef<HTMLDivElement>(null);
  const reload = useCallback(async () => {
    const token = ++serial.current;
    try {
      const project = await api<Project>(id);
      if (token === serial.current) {
        load(project);
        fail("");
        if (project.options) {
          const options = project.options;
          setPrefs({
            ...defaultPrefs(prior.current),
            limit_cny: options.limit_cny,
            ...(project.stage !== "import"
              ? { asr: options.asr, voice: options.voice }
              : {}),
          });
        }
      }
    } catch (e) {
      if (token === serial.current) fail((e as Error).message);
    }
  }, [id]);
  useEffect(() => {
    reload();
    return () => {
      serial.current++;
    };
  }, [reload]);
  useEffect(() => {
    if (!p?.busy) return;
    let cancelled = false;
    let timer: number;
    // Slow responses must not get invalidated by an overlapping poll.
    function schedule() {
      if (!cancelled)
        timer = window.setTimeout(() => void reload().then(schedule), 1000);
    }
    schedule();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [p?.busy, reload]);
  useEffect(() => {
    if (content.current) {
      content.current.scrollTop = 0;
    }
  }, [p?.stage, p?.run, step]);
  useEffect(() => {
    if (p?.name) document.title = p.name + " · openDEO";
    return () => {
      document.title = "openDEO · 视频创作";
    };
  }, [p?.name]);
  async function preferences(v: Options) {
    try {
      if (p && !p.busy && !p.archived && p.mode !== "local") {
        lock(true);
        await api(id + "/chat", {
          run: p.run,
          refresh: true,
          expectedLimitCny: p.options?.limit_cny ?? 0,
          mode: "online",
          settings: v,
          online: false,
        });
        await reload();
      }
    } catch (e) {
      notify((e as Error).message);
      await reload();
    } finally {
      lock(false);
    }
  }
  useEffect(() => {
    if (settings !== prior.current) {
      prior.current = settings;
      if (p && !locked && !p.busy && !p.archived && p.mode !== "local") {
        const next = {
          ...prefs,
          voice: settings.voice,
          asr: p.stage === "import" ? settings.asr : prefs.asr,
        };
        if (p.needsBudgetReview) {
          setPrefs(next);
        } else if (
          next.voice !== prefs.voice ||
          next.asr !== prefs.asr ||
          (p.stage === "import" && p.conversation.messages.length)
        )
          preferences(next);
      }
    }
  }, [settings]);
  if (!p)
    return (
      <div className="blank stack">
        <p>{error || "正在打开项目…"}</p>
        {error && (
          <button className="btn" onClick={reload}>
            重新连接
          </button>
        )}
        <a className="btn" href="#projects">
          我的项目
        </a>
      </div>
    );
  const stage = step || p.stage,
    busy = !!p.busy,
    readOnly = !!p.archived;
  // The current project and the screen being viewed can differ when revisiting a direction.
  const canChat =
    !readOnly &&
    p.stage !== "import" &&
    p.stage !== "direction" &&
    stage !== "direction" &&
    p.busy !== "understand" &&
    p.busy !== "answers";
  const hasAudio =
    p.stage === "import" &&
    p.files.some((file) => file.kind === "audio" || file.kind === "video");
  const uses =
    p.mode === "local" && p.stage !== "import"
      ? ""
      : mediaUses({
          ...prefs,
          asr: hasAudio && prefs.asr,
        });
  const needsMedia =
    settings.provider === "compatible" && !settings.has_minimax_key;
  const serviceSettings = () =>
    openSettings(needsMedia && uses ? uses : undefined);
  const missing = p.missingImports || [];
  const todo = p.conversation.outstanding || [];
  const canQuickCut =
    !readOnly &&
    !busy &&
    p.stage === "import" &&
    p.files.some((f) => f.kind === "image" || f.kind === "video");
  function closeIdea() {
    setIdea(null);
    setIdeaError("");
    remember(draftKey, null);
  }
  async function saveIdea() {
    if (!p || locked || idea === null) return;
    lock(true);
    setIdeaError("");
    try {
      const conversation = await api<Project["conversation"]>(id + "/brief", {
        run: p.run,
        text: idea.trim(),
      });
      load({ ...p, conversation });
      await reload();
      closeIdea();
    } catch (e) {
      setIdeaError((e as Error).message);
    } finally {
      lock(false);
    }
  }
  async function dismiss() {
    if (
      !window.confirm(
        "这 " +
          missing.length +
          " 份文件不会加入项目。确认仅使用已成功导入的素材？",
      )
    )
      return;
    try {
      await api(id + "/dismissimport", { names: missing });
      problems([]);
      remember("errors:" + id, null);
      reload();
    } catch (e) {
      notify((e as Error).message);
    }
  }
  const act: Act = async (action, extra = {}) => {
    if (locked || busy || readOnly) return;
    if (action === "local" && !canQuickCut) return;
    if (missing.length) {
      toggle(false);
      notify("请先补齐缺少的文件，或确认忽略。");
      return;
    }
    if (
      (action === "understand" ||
        (action === "confirm" && extra.online === true) ||
        (p.mode === "online" &&
          ["script", "replan", "render", "revise", "redraw"].includes(
            action,
          ))) &&
      (!settings.configured || (action !== "redraw" && needsMedia && uses))
    ) {
      serviceSettings();
      return;
    }
    const effective =
      action === "confirm"
        ? p.conversation.proposals.find((item) => item.id === extra.id)?.action
        : action;
    if (
      p.mode === "online" &&
      (effective === "render" || effective === "revise") &&
      extra.approvedVisualCny === undefined
    ) {
      const revise = effective === "revise";
      if (revise && p.productionIssue) {
        notify(p.productionIssue.message);
        return;
      }
      lock(true);
      try {
        const estimate = revise
          ? { amount: 0, videos: 0, seconds: 0, images: 0, searches: 0 }
          : await api<Quote["estimate"]>(p.id + "/estimate", {
              lines: extra.lines,
              run: p.run,
              expectedLimitCny: p.options?.limit_cny ?? 0,
            });
        setQuote({
          action,
          extra,
          run: p.run,
          estimate,
          enabled: prefs.limit_cny > 0,
          revise,
        });
      } catch (e) {
        notify((e as Error).message);
        await reload();
      } finally {
        lock(false);
      }
      return;
    }
    extra = { ...extra, estimateFirst: true };
    if (
      todo.length &&
      (["deliver", "restore"].includes(action) ||
        (action === "render" && p.mode === "online"))
    ) {
      if (
        !window.confirm(
          "还有未落实的要求。要先按当前版本继续吗？这些要求会留在对话里等待处理。",
        )
      )
        return;
      extra = { ...extra, keepOutstanding: true };
    }
    if (
      p.mode === "online" &&
      ["script", "replan", "render", "revise"].includes(action)
    ) {
      const { limit_cny, voice } = prefs;
      extra = { ...extra, onlineOptions: { limit_cny, voice } };
    }
    if (
      action === "replan" &&
      saved("board:" + p.id + ":" + p.run, null) &&
      !window.confirm(
        "手动调整只保留在这个标签页的原分镜里，不会带到新版本。继续重写？",
      )
    )
      return;
    lock(true);
    try {
      await api(id + "/" + action, {
        ...extra,
        run: p.run,
        expectedLimitCny: p.options?.limit_cny ?? 0,
      });
      show("");
      toggle(false);
      await reload();
      setStep(undefined);
    } catch (e) {
      const message = (e as Error).message;
      if (
        (action === "render" || action === "local") &&
        message.includes("还不能自动应用") &&
        window.confirm(message + "\n按当前分镜制作，保留待办稍后处理？")
      ) {
        try {
          await api(id + "/" + action, {
            ...extra,
            run: p.run,
            expectedLimitCny: p.options?.limit_cny ?? 0,
            keepOutstanding: true,
          });
          setStep(undefined);
          show("");
          toggle(false);
        } catch (err) {
          notify((err as Error).message);
        }
      } else notify(message);
      await reload();
    } finally {
      lock(false);
    }
  };
  const go = (s: Stage) => {
    if (s === "direction") toggle(false);
    setStep(s);
    show("");
  };
  const chat = () => {
    toggle(true);
    requestAnimationFrame(() => {
      const list = document.querySelector(".thread");
      if (list) list.scrollTop = list.scrollHeight;
      if (!p.conversation.proposals.length)
        document.querySelector<HTMLTextAreaElement>(".say textarea")?.focus();
    });
  };
  const options = () => show("options");
  const choices: Stage[] =
    p.mode === "local" && p.stage !== "import"
      ? ["import", "board", "review", "deliver"]
      : ["import", "direction", "script", "board", "review", "deliver"];
  const available = (s: Stage) =>
    s === p.stage ||
    (s === "direction" && p.hasReport && p.stage === "script") ||
    (s === "board" && !!p.plan) ||
    (s === "review" && p.hasPreview) ||
    (s === "deliver" && !!p.exports.length);
  const versions = [...p.versions, ...p.boards].sort().reverse();
  const props = {
    p:
      p.mode === "online"
        ? {
            ...p,
            options: {
              asr: p.options?.asr ?? false,
              limit_cny: prefs.limit_cny,
              voice: prefs.voice,
            },
          }
        : p,
    act,
    notify,
  };
  async function saveName() {
    try {
      await api(id + "/rename", { name });
      show("");
      reload();
    } catch (e) {
      notify((e as Error).message);
      show("");
    }
  }
  return (
    <div className="workspace">
      <div className="workbar row">
        <a
          href="#projects"
          className="icon"
          aria-label="返回我的项目"
          title="我的项目"
        >
          <ChevronLeft />
        </a>
        <button
          className="projectName row"
          title="项目选项"
          onClick={() => show("menu")}
        >
          <strong>{p.name}</strong>
          <ChevronDown />
        </button>
        <div className="grow" />
        <button
          className="icon"
          title="项目文件"
          aria-label="项目文件"
          onClick={() => openFiles(p)}
        >
          <FolderOpen />
        </button>
        {canChat && (
          <button
            className="btn chatToggle"
            aria-pressed={visible}
            onClick={() => (visible ? toggle(false) : chat())}
            aria-label="剪辑师"
          >
            <MessageCircle />
            <span>剪辑师</span>
            {todo.length > 0 && <small>{todo.length} 条待处理</small>}
          </button>
        )}
      </div>
      <div className="workspaceBody">
        <main className="workmain" ref={content}>
          <div className="workcontent stack">
            {readOnly && (
              <p className="notice row between">
                已归档，恢复后可以继续编辑。
                <button
                  className="btn"
                  onClick={() =>
                    api(id + "/archive", { archived: false })
                      .then(reload)
                      .catch((e) => notify(e.message))
                  }
                >
                  <ArchiveRestore />
                  恢复项目
                </button>
              </p>
            )}
            {(error || (p.error && !(stage === "board" && p.redrawFailed))) && (
              <div className="notice" role="alert">
                {error || p.error}
                {error && <button onClick={reload}>重新连接</button>}
              </div>
            )}
            {p.needsBudgetReview &&
              !readOnly &&
              !busy &&
              p.mode !== "local" && (
                <div className="notice row between">
                  旧版的画面生成已关闭。开启后，制作前会请你确认估价。
                  <button className="btn" disabled={locked} onClick={options}>
                    剪辑选项
                  </button>
                </div>
              )}
            {missing.length > 0 && (
              <div className="notice stack">
                <strong>
                  还有 {missing.length} 份文件没有导入，暂未开始剪辑
                </strong>
                <p>{missing.join("、")}</p>
                {errors.length > 0 && (
                  <details>
                    <summary>查看原因</summary>
                    {errors.map((err, i) => (
                      <p key={i}>{err}</p>
                    ))}
                  </details>
                )}
                <p>点下方「添加素材」重新选择同名文件，或忽略它们后继续。</p>
                <button className="btn" disabled={locked} onClick={dismiss}>
                  忽略缺失文件
                </button>
              </div>
            )}
            {busy ? (
              <TaskActivity
                project={p}
                disconnected={!!error}
                onChat={canChat && !visible ? chat : undefined}
              />
            ) : readOnly ? (
              <div className="centerstage stack">
                <FolderOpen />
                <h2>{p.name}</h2>
                <p className="muted">素材和已完成的版本都已保留。</p>
                <button className="btn" onClick={() => openFiles(p)}>
                  查看项目文件
                </button>
              </div>
            ) : (
              <div key={stage + p.run} className="scene">
                {stage === "import" && (
                  <Import
                    {...props}
                    locked={locked}
                    options={options}
                    prefs={{ ...prefs, asr: hasAudio && prefs.asr }}
                    configured={settings.configured}
                    settings={serviceSettings}
                    missingMedia={needsMedia ? uses : ""}
                    editIdea={() => setIdea(p.conversation.brief)}
                    reload={reload}
                    setLock={lock}
                    problems={problems}
                  />
                )}
                {stage === "direction" && <Direction {...props} />}
                {stage === "script" && <Script act={act} />}
                {stage === "board" && p.plan && (
                  <Storyboard
                    {...props}
                    locked={locked}
                    reload={reload}
                    review={p.hasPreview ? () => go("review") : undefined}
                  />
                )}
                {stage === "review" && p.hasPreview && (
                  <Review {...props} board={() => go("board")} />
                )}
                {stage === "deliver" && (
                  <Delivery p={p} notify={notify} review={() => go("review")} />
                )}
              </div>
            )}
          </div>
        </main>
        {quote && !busy && !readOnly && quote.run === p.run && (
          <CostApproval
            quote={quote}
            close={() => setQuote(undefined)}
            accept={(amount) => {
              setQuote(undefined);
              act(quote.action, { ...quote.extra, approvedVisualCny: amount });
            }}
            adjust={(amount) => {
              setQuote(undefined);
              act("replan", { automatic: true, planLimitCny: amount });
            }}
          />
        )}
        {canChat && visible && (
          <button
            className="shade"
            onClick={() => toggle(false)}
            aria-label="收起剪辑师"
          />
        )}
        {canChat && (
          <Conversation
            {...props}
            prefs={prefs}
            visible={visible}
            inReview={!busy && stage === "review"}
            locked={locked}
            reload={reload}
            close={() => toggle(false)}
            configured={settings.configured}
            options={options}
            settings={serviceSettings}
          />
        )}
      </div>
      {idea !== null && stage === "import" && !busy && !readOnly && (
        <Modal
          title="我的想法"
          className="ideaEditor"
          close={() => !locked && closeIdea()}
        >
          <div className="stack">
            <textarea
              data-dialog-initial
              aria-label="我的想法"
              rows={6}
              maxLength={24000}
              value={idea}
              disabled={locked}
              onChange={(event) => {
                setIdea(event.target.value);
                remember(draftKey, event.target.value);
              }}
              onKeyDown={(event) => enter(event, saveIdea)}
            />
            {ideaError && (
              <p className="notice" role="alert">
                {ideaError}
              </p>
            )}
            <div className="row quickActions">
              <button className="btn" disabled={locked} onClick={closeIdea}>
                取消
              </button>
              <button
                className="btn primary"
                disabled={locked}
                onClick={saveIdea}
              >
                保存
              </button>
            </div>
          </div>
        </Modal>
      )}
      {panel === "menu" && (
        <Modal className="projectMenu" title="项目选项" close={() => show("")}>
          {!readOnly && (
            <button
              onClick={() => {
                rename(p.name);
                show("name");
              }}
              disabled={busy || locked}
            >
              <Pencil />
              更改项目名
            </button>
          )}
          <button onClick={() => show("history")} disabled={busy}>
            <History />
            历史版本
          </button>
          {!readOnly &&
            !busy &&
            (p.stage === "import" || p.mode !== "local") && (
              <button onClick={options} disabled={locked}>
                <SlidersHorizontal />
                剪辑选项
              </button>
            )}
          <button
            onClick={() => {
              show("");
              openSettings();
            }}
          >
            <SettingsIcon />
            设置
          </button>
          {canQuickCut && (
            <details className="moreTools">
              <summary>
                <Ellipsis />
                更多工具
                <ChevronDown />
              </summary>
              <div>
                <button
                  disabled={locked || !!missing.length}
                  onClick={() => show("quick")}
                >
                  <Scissors />
                  本机快剪
                </button>
              </div>
            </details>
          )}
          {!busy &&
            !readOnly &&
            choices.some((s) => s !== stage && available(s)) && (
              <div className="locations">
                <small>跳转到</small>
                {choices
                  .filter((s) => s !== stage && available(s))
                  .map((s) => (
                    <button onClick={() => go(s)} key={s}>
                      {stages[s]}
                    </button>
                  ))}
              </div>
            )}
        </Modal>
      )}
      {panel === "options" && (
        <PreferencesPanel
          prefs={prefs}
          connectMedia={needsMedia ? openSettings : undefined}
          save={preferences}
          close={() => show("")}
        />
      )}
      {panel === "quick" && canQuickCut && (
        <QuickCutPanel
          audio={p.files.filter((f) => f.kind === "audio").map((f) => f.name)}
          disabled={locked || !!missing.length}
          submit={(settings) => act("local", { settings })}
          close={() => show("")}
        />
      )}
      {panel === "name" && (
        <Modal title="更改项目名" close={() => show("")}>
          <form
            className="stack"
            onSubmit={(e) => {
              e.preventDefault();
              saveName();
            }}
          >
            <input
              aria-label="项目名"
              data-dialog-initial
              maxLength={100}
              value={name}
              required
              onChange={(e) => rename(e.target.value)}
            />
            <p className="muted">更改名称不会移动素材和版本。</p>
            <button className="btn primary" disabled={!name.trim()}>
              保存
            </button>
          </form>
        </Modal>
      )}
      {panel === "history" && (
        <Modal title="历史版本" close={() => show("")}>
          <div className="stack">
            <p className="muted">切换版本会保留已有的预览和导出文件。</p>
            {!versions.length && !p.exports.length && (
              <p>做好第一版预览后，就能在这里回看了。</p>
            )}
            {versions.map((v) => (
              <div className="row between" key={v}>
                <span>
                  {p.versions.includes(v) ? "预览" : "分镜"} · 第 {Number(v)} 版
                </span>
                <button
                  className="btn"
                  disabled={v === p.run || locked || readOnly}
                  onClick={() => act("restore", { version: v })}
                >
                  {v === p.run ? "当前版本" : "打开"}
                </button>
              </div>
            ))}
            {!!p.exports.length && !readOnly && (
              <button className="btn" onClick={() => go("deliver")}>
                查看 {p.exports.length} 次导出
              </button>
            )}
          </div>
        </Modal>
      )}
    </div>
  );
}
