import { useEffect, useRef, useState } from "react";
import {
  Archive,
  ArchiveRestore,
  ChevronDown,
  Download,
  Ellipsis,
  FolderOpen,
  FolderClosed,
  SearchX,
  Plus,
  Search,
  Clapperboard,
  GalleryVerticalEnd,
  Trash2,
} from "lucide-react";
import type { Summary } from "./types";
import { api, forgetProject, tasks, stages } from "./api";
import { formatSize, downloadName, Modal, type Notify } from "./ui";
import "./library.css";

function Cover({ p }: { p: Summary }) {
  const [failed, setFailed] = useState("");
  const src = "/api/" + p.id + "/cover?time=" + p.time;
  return (
    <span className="cover" aria-hidden="true">
      {p.hasCover === false || failed === src ? (
        <Clapperboard />
      ) : (
        <img loading="lazy" src={src} onError={() => setFailed(src)} alt="" />
      )}
    </span>
  );
}

function updatedAt(date: Date) {
  const now = new Date();
  if (date.toDateString() === now.toDateString())
    return (
      "今天 " +
      date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" })
    );
  return date.toLocaleDateString("zh-CN", {
    year: date.getFullYear() === now.getFullYear() ? undefined : "numeric",
    month: "long",
    day: "numeric",
  });
}

function status(p: Summary) {
  if (p.busy) return tasks[p.busy] || "正在处理";
  if (p.delivery === "needs_review") return "待复核草稿";
  if (p.stage === "deliver") return "成片已保存";
  return stages[p.stage];
}

function NewProject() {
  return (
    <a className="btn primary newProject" href="#new">
      <Plus aria-hidden="true" />
      新建项目
    </a>
  );
}

function ProjectActions({
  p,
  disabled,
  archive,
  remove,
}: {
  p: Summary;
  disabled: boolean;
  archive: () => void;
  remove: () => void;
}) {
  const [open, show] = useState<"above" | "below" | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    if (disabled) {
      show(null);
      return;
    }
    function dismiss(event: Event) {
      if (!root.current?.contains(event.target as Node)) show(null);
    }
    document.addEventListener("pointerdown", dismiss);
    document.addEventListener("focusin", dismiss);
    return () => {
      document.removeEventListener("pointerdown", dismiss);
      document.removeEventListener("focusin", dismiss);
    };
  }, [open, disabled]);

  function close() {
    show(null);
    trigger.current?.focus({ preventScroll: true });
  }
  return (
    <div
      className="projectActions"
      ref={root}
      onKeyDown={(e) => {
        if (open && e.key === "Escape") close();
      }}
    >
      <button
        ref={trigger}
        className="icon"
        disabled={disabled}
        aria-label="更多"
        title="更多"
        aria-expanded={!!open}
        aria-describedby={"title-" + p.id}
        onClick={(event) =>
          show(
            open
              ? null
              : event.currentTarget.getBoundingClientRect().top < 114
                ? "below"
                : "above",
          )
        }
      >
        <Ellipsis />
      </button>
      {open && !disabled && (
        <div
          className={"projectPopup " + open}
          role="group"
          aria-label="项目操作"
        >
          <button
            onClick={() => {
              close();
              archive();
            }}
          >
            {p.archived ? <ArchiveRestore /> : <Archive />}
            {p.archived ? "恢复项目" : "归档项目"}
          </button>
          <button
            className="remove"
            aria-haspopup="dialog"
            onClick={() => {
              close();
              remove();
            }}
          >
            <Trash2 />
            删除项目
          </button>
        </div>
      )}
    </div>
  );
}

export function Library({
  all,
  unavailableCount = 0,
  reload,
  notify,
  files,
}: {
  all: Summary[];
  unavailableCount?: number;
  reload: () => void;
  notify: Notify;
  files: (p: Summary) => void;
}) {
  const [search, setSearch] = useState("");
  const [archived, setArchived] = useState(false);
  const [saving, setSaving] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [target, setTarget] = useState<Summary>();
  const [error, fail] = useState("");
  const searchBox = useRef<HTMLInputElement>(null);
  const shelf = all.filter((p) => !!p.archived === archived);
  const compact = shelf.every((p) => p.hasCover === false);
  const query = search.trim().toLowerCase();
  const list = shelf.filter((p) => p.name.toLowerCase().includes(query));
  const canDelete =
    target &&
    all.some(
      (p) =>
        p.id === target.id &&
        p.run === target.run &&
        p.name === target.name &&
        !p.busy,
    );

  function switchShelf(next: boolean) {
    if (archived === next) return;
    setArchived(next);
    setSearch("");
  }

  async function refresh() {
    setRefreshing(true);
    try {
      await reload();
    } finally {
      setRefreshing(false);
    }
  }

  async function toggle(p: Summary) {
    if (
      !archived &&
      !window.confirm(
        "将「" + p.name + "」移到归档？所有文件都会保留，可以随时恢复。",
      )
    )
      return;
    setSaving(true);
    try {
      await api(p.id + "/archive", { archived: !archived });
      await reload();
      notify(archived ? "已恢复到我的项目" : "已移到「已归档」");
    } catch (e) {
      notify((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  async function remove() {
    if (!target || !canDelete || saving) return;
    setSaving(true);
    fail("");
    try {
      await api(target.id + "/delete", {
        run: target.run,
        name: target.name,
        confirm: true,
      });
      forgetProject(target.id);
      setTarget(undefined);
      notify("已删除「" + target.name + "」");
      await reload();
    } catch (e) {
      fail((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <main className="library">
      <header className="libraryBar">
        <h1>我的项目</h1>
        {!!all.length && (
          <>
            <div className="libraryTabs" role="group" aria-label="项目分类">
              <button
                onClick={() => switchShelf(false)}
                aria-pressed={!archived}
              >
                全部项目
              </button>
              <button onClick={() => switchShelf(true)} aria-pressed={archived}>
                已归档
              </button>
            </div>
            {!!shelf.length && (
              <label className="search">
                <Search aria-hidden="true" />
                <input
                  ref={searchBox}
                  type="search"
                  placeholder="搜索项目"
                  aria-label="搜索项目"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                />
              </label>
            )}
          </>
        )}
        {(!!all.length || unavailableCount > 0) && <NewProject />}
      </header>
      {unavailableCount > 0 && (
        <div
          className={shelf.length ? "libraryOffline" : "libraryEmpty"}
          role="status"
        >
          {!shelf.length && <FolderClosed aria-hidden="true" />}
          <p>
            有 {unavailableCount} 个项目暂时无法显示，请检查硬盘连接和保存位置。
          </p>
          <button className="btn" onClick={refresh} disabled={refreshing}>
            {refreshing ? "正在载入…" : "重新载入"}
          </button>
        </div>
      )}
      {!shelf.length && unavailableCount > 0 ? null : !all.length ? (
        <div className="libraryEmpty">
          <GalleryVerticalEnd aria-hidden="true" />
          <h2>制作第一支视频</h2>
          <p>写下你的想法，或导入照片和视频。</p>
          <NewProject />
        </div>
      ) : !shelf.length ? (
        <div className="libraryEmpty" role="status">
          {archived ? (
            <Archive aria-hidden="true" />
          ) : (
            <FolderClosed aria-hidden="true" />
          )}
          <h2>{archived ? "还没有归档的项目" : "项目都已归档"}</h2>
          <p>
            {archived
              ? "归档的项目会显示在这里，随时可以恢复。"
              : "在「已归档」中恢复项目，就能继续剪辑。"}
          </p>
        </div>
      ) : !list.length ? (
        <div className="libraryEmpty">
          <SearchX aria-hidden="true" />
          <h2 aria-live="polite">没有找到匹配的项目</h2>
          <button
            className="btn"
            onClick={() => {
              setSearch("");
              searchBox.current?.focus();
            }}
          >
            清除搜索
          </button>
        </div>
      ) : (
        <div className={compact ? "cards compact" : "cards"}>
          {list.map((p) => {
            const date = new Date(p.time * 1000);
            const details = (
              <p className="projectInfo">
                <span>{status(p)}</span>
                <time
                  dateTime={date.toISOString()}
                  title={date.toLocaleString("zh-CN")}
                >
                  {updatedAt(date)}
                </time>
              </p>
            );
            return (
              <article key={p.id} aria-labelledby={"title-" + p.id}>
                <a href={"#" + p.id} aria-labelledby={"title-" + p.id}>
                  <Cover p={p} />
                  <h2 id={"title-" + p.id} title={p.name}>
                    {p.name}
                  </h2>
                  {compact && details}
                </a>
                <div className="projectMeta">
                  {!compact && details}
                  <button
                    className="icon"
                    aria-label="项目文件"
                    aria-describedby={"title-" + p.id}
                    title="项目文件"
                    onClick={() => files(p)}
                  >
                    <FolderOpen />
                  </button>
                  <ProjectActions
                    p={p}
                    disabled={saving || !!p.busy}
                    archive={() => toggle(p)}
                    remove={() => {
                      fail("");
                      setTarget(p);
                    }}
                  />
                </div>
              </article>
            );
          })}
        </div>
      )}
      {target && (
        <Modal
          title={"删除「" + target.name + "」？"}
          className="deleteProject"
          close={() => !saving && setTarget(undefined)}
        >
          <p>
            项目里的素材副本、所有制作版本和导出文件都会删除，无法撤销。项目外的原始文件会保留。
          </p>
          {!saving && (error || !canDelete) && (
            <p role="alert">{error || "项目状态已变化，请返回列表后重试。"}</p>
          )}
          <footer className="row">
            <button
              className="btn"
              disabled={saving}
              onClick={() => setTarget(undefined)}
            >
              取消
            </button>
            <button
              className="btn remove"
              disabled={saving || !canDelete}
              onClick={remove}
            >
              {saving ? "正在删除…" : "删除项目"}
            </button>
          </footer>
        </Modal>
      )}
    </main>
  );
}

type Locate = { kind: string; version?: string; token?: string };
type FileRecord = {
  name: string;
  version: string;
  bytes: number;
  url: string;
  reveal?: Locate;
};
type Inventory = {
  name: string;
  total: number;
  groups: {
    key: string;
    label: string;
    count: number;
    bytes: number;
    items: FileRecord[];
  }[];
};
function edition(group: string, version: string) {
  if (!version) return "";
  const number = version.replace(/^0+(?=\d)/, "");
  return group === "exports"
    ? "第 " + number + " 次导出"
    : "第 " + number + " 版";
}

function fileName(group: string, item: FileRecord) {
  // Preview titles from storage already contain the version shown in its own column.
  return group === "previews" && item.version ? "预览.mp4" : item.name;
}

function fileLocation(kind: string, item: FileRecord): Locate | undefined {
  if (item.reveal) return item.reveal;
  // Archives live alongside the version folders in exports/, not inside them.
  if (kind === "exports" && item.url.endsWith(".zip")) return { kind };
  if (item.version && ["creative", "previews", "exports"].includes(kind))
    return { kind, version: item.version };
}

function hasGroupFolder({ key, items }: Inventory["groups"][number]) {
  if (key === "materials")
    return items.some((item) => item.reveal?.kind !== "supplements");
  if (key === "exports")
    return items.some((item) => fileLocation(key, item)?.version);
  return key === "previews";
}

export function ProjectFiles({
  project: p,
  close,
}: {
  project: Summary;
  close: () => void;
}) {
  const [view, load] = useState<Inventory>(),
    [err, fail] = useState(""),
    [query, filter] = useState("");
  useEffect(() => {
    const c = new AbortController();
    load(undefined);
    fail("");
    filter("");
    api<Inventory>(p.id + "/storage", undefined, c.signal)
      .then((next) => {
        if (!c.signal.aborted) load(next);
      })
      .catch((e) => {
        if (!c.signal.aborted) fail(e.message);
      });
    return () => c.abort();
  }, [p.id]);

  async function reveal(target: Locate) {
    try {
      fail("");
      await api(p.id + "/reveal", target);
    } catch (e) {
      fail((e as Error).message);
    }
  }

  function folder(target: Locate, label: string) {
    return (
      <button
        className="icon fileFolder"
        title={label}
        aria-label={label}
        onClick={() => reveal(target)}
      >
        <FolderOpen aria-hidden="true" />
      </button>
    );
  }

  // Aggregated production records can represent hundreds of files in a single row.
  const groups = view?.groups ?? [];
  const searchable =
    groups.reduce((n, group) => n + group.items.length, 0) >= 8;
  const search = query.toLowerCase().replace(/\s/g, "");
  const visible = groups
    .map((group) => ({
      ...group,
      items: search
        ? group.items.filter(({ name, version }) => {
            const suffix = version
              ? " v" + version + " " + edition(group.key, version)
              : "";
            return (group.label + " " + name + suffix)
              .toLowerCase()
              .replace(/\s/g, "")
              .includes(search);
          })
        : group.items,
    }))
    .filter((group) => group.items.length);

  return (
    <Modal title="项目文件" close={close} className="inventory">
      <div className="stack">
        <div className="fileOverview">
          <div>
            <h3>{p.name}</h3>
            {view && <p className="muted">本机占用 {formatSize(view.total)}</p>}
          </div>
          <button className="btn" onClick={() => reveal({ kind: "project" })}>
            <FolderOpen aria-hidden="true" />
            打开文件夹
          </button>
        </div>
        {err && (
          <p role="alert" className="notice">
            {err}
          </p>
        )}
        {searchable && (
          <label className="search">
            <Search aria-hidden="true" />
            <input
              type="search"
              value={query}
              placeholder="搜索文件或版本"
              aria-label="搜索文件"
              onChange={(e) => filter(e.target.value)}
            />
          </label>
        )}
        {view && (
          <div className="groups">
            {visible.map((group) => {
              const rows = (
                <ul>
                  {group.items.map((item, index) => {
                    const name = fileName(group.key, item);
                    const version = edition(group.key, item.version);
                    const label = [name, version].filter(Boolean).join(" · ");
                    const target = fileLocation(group.key, item);
                    return (
                      <li
                        className="fileGrid"
                        key={item.version + ":" + item.name + ":" + index}
                      >
                        <span className="fileTitle" title={name}>
                          {name}
                        </span>
                        {version && (
                          <span className="fileVersion">{version}</span>
                        )}
                        <span className="fileSize">
                          {formatSize(item.bytes)}
                        </span>
                        {item.url && (
                          <a
                            className="icon fileDownload"
                            href={item.url}
                            download={
                              item.version
                                ? downloadName(p.name, item.version, "-" + name)
                                : name
                            }
                            aria-label={"保存 " + label}
                            title="另存一份"
                          >
                            <Download aria-hidden="true" />
                          </a>
                        )}
                        {target && folder(target, "在文件夹中查看 " + label)}
                      </li>
                    );
                  })}
                </ul>
              );
              if (group.key === "work") {
                return (
                  <section key={group.key} aria-label={group.label}>
                    <details
                      className="fileRecords"
                      open={search ? true : undefined}
                    >
                      <summary className="fileGrid fileHeading">
                        <span>{group.label}</span>
                        {!search && (
                          <span className="fileSize">
                            {formatSize(group.bytes)}
                          </span>
                        )}
                        <ChevronDown aria-hidden="true" />
                      </summary>
                      {rows}
                      <p className="muted">继续剪辑需要这些文件，请保留。</p>
                    </details>
                  </section>
                );
              }
              return (
                <section key={group.key} aria-label={group.label}>
                  <div className="fileGrid fileHeading">
                    <h3>{group.label}</h3>
                    {!search && group.items.length > 1 && (
                      <span className="fileSize">
                        {formatSize(group.bytes)}
                      </span>
                    )}
                    {hasGroupFolder(group) &&
                      folder(
                        { kind: group.key },
                        "打开" + group.label + "文件夹",
                      )}
                  </div>
                  {rows}
                </section>
              );
            })}
            {!visible.length && (
              <p className="muted" role="status">
                {search ? "没有匹配的文件" : "还没有项目文件"}
              </p>
            )}
          </div>
        )}
        {!view && !err && <p className="muted">正在整理文件…</p>}
      </div>
    </Modal>
  );
}
