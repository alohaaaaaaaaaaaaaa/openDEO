import { useCallback, useEffect, useState } from "react";
import { CircleHelp, Folder, Settings, X, ChevronLeft } from "lucide-react";
import { Home, useDraft } from "./Home";
import { Library, ProjectFiles } from "./Library";
import { Workspace } from "./Workspace";
import { Modal } from "./ui";
import { SettingsPanel } from "./SettingsPanel";
import { api } from "./api";
import type { Settings as Options, Library as Data, Summary } from "./types";

function Help({ close }: { close: () => void }) {
  return (
    <Modal title="第一次用 openDEO" close={close}>
      <div className="stack help">
        {[
          [
            "没想好怎么剪，也能开始吗？",
            "拖入素材就能创建项目。点「开始分析」并确认后，AI 会根据素材推荐剪法。选好方向后，AI 可以写脚本和台词、编排镜头、配旁白和音乐。",
          ],
          [
            "没有素材怎么办？",
            "写下你的想法就能开始。AI 可以查找素材、制作动画，也能按预算生成图片和视频。点「制作预览」查看 MiniMax 估价，确认本次金额后才会生成画面。模型和配音由服务商另计。",
          ],
          [
            "怎么让剪辑师改一处？",
            "确认方向前，可以在「我的想法」里补充要求。确认后，点右上角的「剪辑师」，比如告诉它“第 2 镜缩短到 3 秒”。预览时可以附上播放时间。确认修改后，已有预览会保留。",
          ],
          [
            "文件保存在哪里？",
            "在「设置」里打开「项目保存位置」，选择文件夹或直接编辑路径，点「保存」后对新项目生效。在「我的项目」点文件夹图标查看素材、预览和成片，点「…」归档或删除。",
          ],
          [
            "什么时候会联网？",
            "创建项目只在本机保存。确认分析、发送对话或在线制作时，相关内容会发给你选择的 AI 服务商。openDEO 免费开源，在线用量由服务商计费。",
          ],
        ].map(([q, a]) => (
          <section key={q}>
            <h3>{q}</h3>
            <p className="muted">{a}</p>
          </section>
        ))}
        <button className="btn primary" onClick={close}>
          知道了
        </button>
      </div>
    </Modal>
  );
}
export function App() {
  const [route, setRoute] = useState(location.hash.slice(1)),
    [library, set] = useState<Data>(),
    [settings, setSettings] = useState<Options>();
  const [panel, show] = useState(""),
    [projectUses, setProjectUses] = useState(""),
    [project, files] = useState<Summary>();
  const [notice, notify] = useState(""),
    [error, fail] = useState("");
  const homeDraft = useDraft();
  const newDraft = useDraft(true);
  const reload = useCallback(
    () =>
      api<Data>("projects")
        .then(set)
        .catch((e) => fail(e.message)),
    [],
  );
  const navigate = useCallback(() => {
    setRoute(location.hash.slice(1));
    show("");
    files(undefined);
    window.scrollTo(0, 0);
    reload();
  }, [reload]);
  function init() {
    fail("");
    reload();
    api<Options>("settings")
      .then(setSettings)
      .catch((e) => fail(e.message));
  }
  useEffect(() => {
    init();
    function drop(e: DragEvent) {
      if (e.dataTransfer?.types.includes("Files")) e.preventDefault();
    }
    window.addEventListener("hashchange", navigate);
    window.addEventListener("dragover", drop);
    window.addEventListener("drop", drop);
    return () => {
      window.removeEventListener("hashchange", navigate);
      window.removeEventListener("dragover", drop);
      window.removeEventListener("drop", drop);
    };
  }, [navigate]);
  useEffect(() => {
    if (notice) {
      const id = setTimeout(() => notify(""), 5500);
      return () => clearTimeout(id);
    }
  }, [notice]);
  const editing = /^[0-9a-f]{12}$/.test(route),
    gallery = route === "showcase",
    list = route === "projects",
    newProject = route === "new";
  const filmOrigin: unknown = newProject && history.state?.fromFilm;
  const fromFilm = filmOrigin === "home" || filmOrigin === "showcase";
  function startFromFilm() {
    history.pushState({ fromFilm: gallery ? "showcase" : "home" }, "", "#new");
    navigate();
  }
  useEffect(() => {
    if (!editing && library?.projects.some((p) => p.busy)) {
      const id = setTimeout(reload, 2200);
      return () => clearTimeout(id);
    }
  }, [editing, library, reload]);
  if (!library || !settings)
    return (
      <div className="blank stack">
        <img width="48" src="/assets/mark.svg" alt="openDEO" />
        {error ? (
          <>
            <p>{error}</p>
            <button className="btn" onClick={init}>
              重新连接
            </button>
          </>
        ) : (
          "正在打开工作台…"
        )}
      </div>
    );

  function openSettings(uses = "") {
    setProjectUses(uses);
    show("settings");
  }
  const brand = (
    <a className="brand" href="#home" aria-label="openDEO 首页">
      <img alt="" src="/assets/mark.svg" />
      openDEO
    </a>
  );
  return (
    <>
      {editing ? (
        <Workspace
          key={route}
          id={route}
          settings={settings}
          openSettings={openSettings}
          openFiles={files}
          notify={notify}
        />
      ) : (
        <div
          className={list || newProject ? "studio projectBrowser" : "studio"}
        >
          <header className="landingbar row">
            {brand}
            <div className="grow" />
            {gallery ? (
              <a className="navlink row" href="#home">
                <ChevronLeft />
                开始创作
              </a>
            ) : (
              !list &&
              !newProject && (
                <a className="navlink row" href="#projects">
                  <Folder />
                  我的项目
                </a>
              )
            )}
            <button
              className="icon helpButton"
              aria-label="使用帮助"
              title="使用帮助"
              onClick={() => show("help")}
            >
              <CircleHelp />
            </button>
            <button
              className="icon"
              aria-label="设置"
              title="设置"
              onClick={() => openSettings()}
            >
              <Settings />
            </button>
          </header>
          {list ? (
            <Library
              all={library.projects}
              unavailableCount={library.unavailableCount}
              reload={reload}
              notify={notify}
              files={files}
            />
          ) : (
            <Home
              key={newProject ? "new" : "home"}
              newProject={newProject}
              editingIdea={route === "idea"}
              // Film viewers start in a fresh local draft, leaving both saved drafts intact.
              draft={fromFilm ? undefined : newProject ? newDraft : homeDraft}
              returnTo={fromFilm ? filmOrigin : "projects"}
              startFromFilm={startFromFilm}
              gallery={gallery}
              examples={library.examples}
              settings={settings}
              notify={notify}
              openSettings={openSettings}
            />
          )}
        </div>
      )}
      {panel === "settings" && (
        <SettingsPanel
          settings={settings}
          projectUses={projectUses}
          onStorageChange={reload}
          onSave={(next) => {
            setSettings(next);
            reload();
            notify("设置已更新");
          }}
          close={() => show("")}
        />
      )}
      {panel === "help" && <Help close={() => show("")} />}
      {project && (
        <ProjectFiles project={project} close={() => files(undefined)} />
      )}
      {(notice || error) && (
        <div className="toast row" role="status">
          {notice || error}
          <button
            aria-label="关闭提示"
            className="icon"
            onClick={() => {
              notify("");
              fail("");
            }}
          >
            <X />
          </button>
        </div>
      )}
    </>
  );
}
