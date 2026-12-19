import {
  useEffect,
  useLayoutEffect,
  useId,
  useRef,
  useState,
  type MouseEvent,
} from "react";
import {
  ArrowDown,
  ArrowUp,
  ChevronDown,
  Check,
  Copy,
  Crop,
  FilePlus2,
  Film,
  Image,
  Play,
  RotateCcw,
  Scissors,
  Trash2,
  Undo2,
  X,
} from "lucide-react";
import { api, base, remember, saved, timecode } from "./api";
import {
  checkShot,
  cropAspect,
  duplicateShot,
  frame,
  imageHeadline,
  missingIllustration,
  renderLine,
  supportsGraphic,
  unchangedClip,
  wholeFrames,
  withArtwork,
  withAsset,
} from "./cuts";
import type { Card, Project, Shot } from "./types";
import { useDialog } from "./useDialog";
import { stillFor } from "./boardStills";
import "./board.css";

export type BoardActions = {
  lines: Shot[];
  cards: Card[];
  edited: boolean;
  duration: number;
  locked: boolean;
  openEditor: (pending?: string[], index?: number) => void;
  preview: () => void;
  changes: (retry: string[]) => Record<string, unknown>[] | undefined;
};

type BoardProps = {
  project: Project;
  overview?: (board: BoardActions) => React.ReactNode;
  onRender: (lines: Record<string, unknown>[]) => void;
  notify: (text: string) => void;
  reload: () => void;
  busy: boolean;
};

export function Board(props: BoardProps) {
  const { project } = props;
  if (!project.plan?.lines.length) return null;
  const storage = "board:" + project.id + ":" + project.run;
  return <BoardEditor key={storage} {...props} storage={storage} />;
}

function referenceLabels(cards: Card[], lines: Shot[]) {
  const groups = new Map<string, Card[]>();
  for (const card of cards) {
    const group = groups.get(card.name);
    if (group) group.push(card);
    else groups.set(card.name, [card]);
  }
  const labels = new Map<string, string>();
  for (const [name, group] of groups)
    group.forEach((card, index) =>
      labels.set(
        card.id,
        group.length > 1 ? name + "（" + (index + 1) + "）" : name,
      ),
    );
  lines.forEach((shot, index) =>
    labels.set(shot.id, "第 " + (index + 1) + " 镜"),
  );
  return labels;
}

// Only expand planner references in explanatory copy. Captions, filenames and
// narration must remain verbatim, including names such as A1 and a1.mov.
function explain(text: string, labels: ReadonlyMap<string, string>) {
  return text.replace(
    /(^|[^a-zA-Z0-9_])(?:c_)?([al]\d+)(?![a-zA-Z0-9_]|\.[a-zA-Z0-9])/g,
    (_, prefix, id) =>
      prefix +
      (labels.get(id) || (id[0] === "l" ? "相关画面" : "素材 " + id.slice(1))),
  );
}

// Silent shots use a short excerpt of the visual direction. Leave the full
// direction available on open, and never rewrite the actual script or captions.
function sceneExcerpt(direction: string) {
  return (
    direction
      .split(/[，,](?:并)?(?:确认|认出|理解|明白)/, 1)[0]
      .replace(
        /^(?:先|完整)?(?:看清|看到|看见|认出|读出|读清|跟着|把视线落到)\s*/,
        "",
      )
      .trim() || direction
  );
}

function isIllustration(visual: Shot["visual"]) {
  return visual.type === "animation" && visual.template === "illustration";
}

// The server reuses the drawing from the original plan by shot ID. Layer
// data isn't editable and can exhaust session storage on long storyboards.
function editableShot(shot: Shot): Shot {
  const { visual } = shot;
  if (!isIllustration(visual)) return shot;
  return { ...shot, visual: { type: visual.type, template: visual.template } };
}

function BoardEditor({
  project,
  overview,
  storage,
  onRender,
  notify,
  reload,
  busy,
}: BoardProps & { storage: string }) {
  const group = useId();
  const [editing, setEditing] = useState(
    !overview || project.stage === "review",
  );
  // Keep the selection stable while a replacement is being made.
  const [selection, setSelection] = useState<string[]>([]);
  const [filtered, filter] = useState(false);
  const [target, focus] = useState<{ index: number; key: string }>();
  const lastView = useRef(editing);

  const original = project.plan!.lines.map(editableShot);
  const local = project.mode === "local";
  const [draft, setDraft] = useState<Shot[] | null>(() => {
    const rows = saved<Shot[] | null>(storage, null);
    if (
      !Array.isArray(rows) ||
      !rows.length ||
      !rows.every((row) => row?.id && row.visual?.type)
    )
      return null;
    const edits = rows.map(editableShot);
    if (!project.repairedShots?.length) return edits;
    // Keep local edits, including manual replacements, when the server
    // recovers an empty visual in an older version of the same storyboard.
    return edits.map((row) => {
      if (
        !project.repairedShots!.includes(row.id) ||
        !["retrieve_image", "retrieve_video"].includes(row.visual.type)
      )
        return row;
      const restored = original.find((shot) => shot.id === row.id);
      return restored ? { ...row, visual: restored.visual } : row;
    });
  });
  const [undo, setUndo] = useState<{
    label: string;
    rows: Shot[] | null;
  } | null>(null);
  const [inspecting, setInspecting] = useState<{
    index: number;
    card: Card;
  } | null>(null);
  const [uploading, setUploading] = useState(false);
  const [added, setAdded] = useState<Card[]>([]);
  const mounted = useRef(false);
  const board = useRef<HTMLDivElement>(null);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  const cards = [
    ...project.cards,
    ...added.filter((a) => !project.cards.some((c) => c.id === a.id)),
  ].filter((c) => c.kind === "image" || c.kind === "video");
  const lines = draft ?? original;
  const labels = referenceLabels(cards, lines);
  const topics = lines.map(({ beat }) =>
    !local && typeof beat === "string" ? beat.trim() : "",
  );
  const originals = new Map(original.map((s) => [s.id, s]));
  const source = (shot: Shot) => (local ? undefined : originals.get(shot.id));
  const starts = [0];
  for (const shot of lines)
    starts.push(starts.at(-1)! + (Number(shot.est_sec) || 0));

  function edit(rows: Shot[] | null, action?: string) {
    setUndo(action ? { label: action, rows: draft } : null);
    setDraft(rows);
    remember(storage, rows);
  }

  function change(
    index: number,
    shot: Shot,
    action?: string,
    splitAt?: number,
  ) {
    const next = lines.slice();
    next[index] = shot;
    edit(
      splitAt === undefined
        ? next
        : duplicateShot(next, original, index, splitAt),
      action,
    );
  }

  function move(index: number, by: number) {
    const next = lines.slice();
    const [shot] = next.splice(index, 1);
    if (by) next.splice(index + by, 0, shot);
    edit(next, by ? "移动" : "移除");
  }

  async function supplement(index: number, file: File, art: boolean) {
    if (busy || uploading) return;
    setUploading(true);
    notify("正在本机读取 " + file.name);
    try {
      const card = await api<Card>(
        project.id +
          "/supplement/" +
          project.run +
          "?name=" +
          encodeURIComponent(file.name),
        file,
      );
      if (!mounted.current) return;
      setAdded((old) => [...old, card]);
      if (art && card.kind !== "image") {
        notify("已导入素材。配图或底图只支持静态图片。");
      } else {
        const shot = lines[index];
        change(
          index,
          art ? withArtwork(shot, card.id) : withAsset(shot, card, local),
          "替换",
        );
        notify("已选用 " + card.name + "，制作新预览后生效。");
      }
      reload();
    } catch (error) {
      if (mounted.current) notify((error as Error).message);
    } finally {
      if (mounted.current) setUploading(false);
    }
  }

  const locked = busy || uploading;
  const selectedCount = lines.filter(({ id }) => selection.includes(id)).length;
  const hasSelection = selectedCount > 0 && selectedCount < lines.length;
  const subset = filtered && hasSelection;
  function openEditor(pending: string[] = [], index?: number) {
    setSelection(pending);
    filter(pending.length > 0 && pending.length < lines.length);
    setEditing(true);
    if (index !== undefined) focus({ index, key: "asset" });
  }

  useLayoutEffect(() => {
    if (lastView.current !== editing) {
      lastView.current = editing;
      const scroller = board.current?.closest(".workmain");
      if (scroller) scroller.scrollTop = 0;
      board.current
        ?.querySelector<HTMLElement>("[data-board-title]")
        ?.focus({ preventScroll: true });
    }
    if (!editing || !target) return;
    const row = board.current?.querySelector<HTMLElement>(
      '[data-pos="' + target.index + '"]',
    );
    const field = row?.querySelector<HTMLElement>(
      '[data-key="' + target.key + '"]',
    );
    row?.querySelectorAll("details").forEach((panel) => {
      if (field && panel.contains(field)) panel.open = true;
    });
    field?.focus({ preventScroll: true });
    row?.scrollIntoView?.({ block: "center" });
    focus(undefined);
  }, [editing, target]);

  function changes(retry: string[] = []) {
    if (locked) return;
    for (const [i, shot] of lines.entries()) {
      const problem = checkShot(shot, cards, source(shot));
      if (!problem) continue;
      if (
        problem.key === "asset" &&
        missingIllustration(shot) &&
        retry.includes(shot.id)
      )
        continue;
      notify("第 " + (i + 1) + " 镜，" + problem.message);
      filter(false);
      setEditing(true);
      focus({ index: i, key: problem.key });
      return;
    }
    return lines.map((shot) => renderLine(shot, source(shot)));
  }

  function submit() {
    const payload = changes();
    if (payload) onRender(payload);
  }

  const duration = Number(starts.at(-1)!.toFixed(2));
  if (overview && !editing)
    return (
      <div className="board-editor" ref={board}>
        {overview({
          lines: draft ?? project.plan!.lines,
          cards,
          edited: !!draft,
          duration,
          locked,
          openEditor,
          preview: submit,
          changes,
        })}
      </div>
    );
  return (
    <div className="board-editor" ref={board}>
      <div className="board-bar">
        <strong id="sum" tabIndex={-1} data-board-title>
          {overview ? "调整镜头" : lines.length + " 镜"}
          <span>
            {overview
              ? " · " + (subset ? selectedCount : lines.length) + " 个"
              : " · 约 " + duration + " 秒"}
          </span>
        </strong>
        {undo && (
          <button
            className="board-undo"
            disabled={locked}
            onClick={() => edit(undo.rows)}
          >
            <Undo2 size={15} />
            撤销{undo.label}
          </button>
        )}
        {draft && (
          <button
            className="icon"
            aria-label="还原这版分镜"
            title="还原这版分镜"
            disabled={locked}
            onClick={() => edit(null, "还原")}
          >
            <RotateCcw size={16} />
          </button>
        )}
        {overview ? (
          <button
            className="btn primary"
            disabled={locked}
            onClick={() => setEditing(false)}
          >
            {uploading ? "正在读取" : "完成"}
          </button>
        ) : (
          <button
            className="btn primary"
            disabled={
              locked ||
              (!!project.productionIssue &&
                (!draft || project.productionIssue.code === "decision"))
            }
            onClick={submit}
          >
            <Play size={15} fill="currentColor" />
            {uploading ? "正在读取" : "制作预览"}
          </button>
        )}
      </div>
      {hasSelection && (
        <div className="board-scope" role="group" aria-label="显示镜头">
          <button aria-pressed={subset} onClick={() => filter(true)}>
            待补画面
          </button>
          <button aria-pressed={!subset} onClick={() => filter(false)}>
            全部镜头
          </button>
        </div>
      )}
      <fieldset
        className="board-list"
        id="board"
        disabled={locked}
        aria-label="分镜列表"
      >
        {lines.map((shot, index) =>
          subset && !selection.includes(shot.id) ? null : (
            <ShotRow
              key={shot.id}
              {...{
                project,
                group,
                shot,
                filtered: subset,
                missing:
                  selection.includes(shot.id) &&
                  !(
                    shot.visual.type === "user" &&
                    shot.visual.asset &&
                    shot.visual.asset !== originals.get(shot.id)?.visual.asset
                  ),
                still: overview ? stillFor(project, shot, cards) : undefined,
                headline: imageHeadline(shot, source(shot)),
                index,
                cards,
                labels,
                start: starts[index],
                topic:
                  subset || topics[index] !== topics[index - 1]
                    ? topics[index]
                    : "",
                count: lines.length,
                update: (next, action) => change(index, next, action),
                move: (by) => move(index, by),
                duplicate: () =>
                  edit(duplicateShot(lines, original, index), "复制"),
                inspect: (card) => setInspecting({ index, card }),
                upload: (file, art) => supplement(index, file, art),
              }}
            />
          ),
        )}
      </fieldset>
      {inspecting && (
        <Inspector
          project={project}
          card={inspecting.card}
          shot={lines[inspecting.index]}
          original={source(lines[inspecting.index])}
          disabled={locked}
          close={() => setInspecting(null)}
          apply={(shot, splitAt) => {
            change(
              inspecting.index,
              shot,
              splitAt === undefined ? "取景" : "切开",
              splitAt,
            );
            setInspecting(null);
          }}
        />
      )}
    </div>
  );
}

const headings: Record<string, string> = {
  text_card: "动态标题",
  quote_card: "引语",
  animation: "示意动画",
  retrieve_video: "检索视频",
  retrieve_image: "检索图片",
  ai_image: "AI 图像",
  ai_video: "AI 视频",
  user: "原始素材",
};

function Upload({
  label,
  sole,
  art = false,
  upload,
}: {
  label: string;
  sole?: boolean;
  art?: boolean;
  upload: (file: File, art: boolean) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  return (
    <>
      <button
        className="cut-add"
        data-key={sole ? "asset" : undefined}
        title={label}
        aria-label={label}
        onClick={() => input.current?.click()}
      >
        <FilePlus2 size={16} />
        <span>{label}</span>
      </button>
      <input
        ref={input}
        hidden
        type="file"
        accept={
          art ? "image/*,.heif,.heic" : "image/*,video/*,.heif,.heic,.mkv,.avi"
        }
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file) upload(file, art);
          e.target.value = "";
        }}
      />
    </>
  );
}

type RowProps = {
  group: string;
  project: Project;
  shot: Shot;
  headline?: string;
  index: number;
  count: number;
  topic: string;
  still?: string;
  filtered: boolean;
  missing: boolean;
  start: number;
  cards: Card[];
  labels: ReadonlyMap<string, string>;
  update: (shot: Shot, action?: string) => void;
  move: (by: number) => void;
  duplicate: () => void;
  inspect: (card: Card) => void;
  upload: (file: File, art: boolean) => void;
};

function ShotRow({
  group,
  project,
  shot,
  headline,
  index,
  count,
  topic,
  still,
  filtered,
  missing,
  start,
  cards,
  labels,
  update,
  move,
  duplicate,
  inspect,
  upload,
}: RowProps) {
  const [expanded, setExpanded] = useState(false);
  const v = shot.visual;
  const eligible = supportsGraphic(v);
  const local = project.mode === "local";
  const illustration = isIllustration(v);
  const unfinished = missingIllustration(shot);
  // The editable copy deliberately omits the artwork and source program.
  const programmed =
    illustration &&
    typeof project.plan?.lines.find((row) => row.id === shot.id)?.visual.params
      ?.program === "string";
  const [showStudy, setShowStudy] = useState(false);
  const study =
    (unfinished || programmed) && /^[a-zA-Z0-9_-]{1,128}$/.test(shot.id)
      ? project.plan?.art_studies
          ?.slice()
          .reverse()
          .find((s) => s.shots.includes(shot.id))
      : undefined;
  const reviews = study?.passes.filter(
    (p) => p.stage === "still" && p.observed,
  );
  const Fields = missing || unfinished ? "details" : "div";
  const heading = unfinished
    ? "动画未完成"
    : missing
      ? "缺少画面"
      : illustration
        ? programmed
          ? "程序动画"
          : "原创插画"
        : headings[v.type] || "画面";
  const title = v.type === "text_card";
  const imageTitle = headline !== undefined;
  const graphic =
    title || imageTitle || v.type === "quote_card" || v.type === "animation";
  const layout = eligible ? v.layout : "";
  const photo = layout === "photo";
  const art = layout
    ? cards.find((c) => c.kind === "image" && c.id === v.art_asset)
    : undefined;
  const asset =
    v.type === "user" ? cards.find((c) => c.id === v.asset) : undefined;
  const card = asset || art;
  const description = local
    ? ""
    : explain(shot.viewer_task?.trim() || shot.reason?.trim() || "", labels);
  const label = "第" + (index + 1) + "镜";
  const words = title ? v.text : v.type === "quote_card" ? v.quote : headline;
  const copy = [
    shot.narration,
    words,
    shot.caption,
    v.type === "animation" && typeof v.params?.title === "string"
      ? v.params.title
      : "",
  ]
    .map((text) => text?.trim())
    .filter(Boolean);
  const primary = copy.length
    ? copy.find((text) => text !== topic)
    : sceneExcerpt(description);
  const direction = copy.includes(description) ? "" : description;
  const summary = expanded && !unfinished && !missing ? direction : primary;
  const fallback = !expanded && asset ? labels.get(asset.id) : heading;
  const rowTitle = topic || (!summary ? fallback : "");
  const reason = explain(shot.transition_reason?.trim() || "", labels);
  const fullDirection =
    (unfinished || missing) && direction && direction !== summary
      ? direction
      : "";
  const stamp = Math.round(start * 100);
  const setVisual = (patch: Partial<Shot["visual"]>) =>
    update({ ...shot, visual: { ...v, ...patch } });
  const select = (
    key: string,
    label: string,
    value: string,
    options: Record<string, string>,
    set: (x: string) => void,
  ) => (
    <label>
      {label}
      <select
        data-key={key}
        value={value}
        onChange={(e) => set(e.target.value)}
      >
        {Object.entries(options).map(([id, text]) => (
          <option key={id} value={id}>
            {text}
          </option>
        ))}
      </select>
    </label>
  );
  const field = (
    key: string,
    label: string,
    value: string | undefined,
    set: (x: string) => void,
  ) => (
    <label>
      {label}
      <input
        data-key={key}
        type="text"
        value={value || ""}
        onChange={(e) => set(e.target.value)}
      />
    </label>
  );
  const action = (
    text: string,
    icon: React.ReactNode,
    click: () => void,
    disabled = false,
  ) => (
    <button
      title={text}
      aria-label={text + label}
      className="icon"
      onClick={click}
      disabled={disabled}
    >
      {icon}
    </button>
  );

  return (
    <article
      className="shot cut-row"
      data-pos={index}
      data-shot={shot.id}
      aria-label={label}
    >
      <details
        className="cut-details"
        name={group}
        onToggle={(e) => {
          const panel = e.currentTarget;
          setExpanded(panel.open);
          if (!panel.open) return;
          // Support older webviews without exclusive details groups.
          panel
            .closest(".board-list")
            ?.querySelectorAll<HTMLDetailsElement>(".cut-details[open]")
            .forEach((other) => {
              if (other !== panel) other.open = false;
            });
          if (!panel.querySelector(".cut-options:focus-within")) {
            panel.scrollIntoView?.({ block: "nearest" });
          }
        }}
      >
        <summary>
          <span className="cut-number">
            {String(index + 1).padStart(2, "0")}
          </span>
          {card && (
            <button
              type="button"
              className="cut-thumb"
              onClick={(e) => {
                e.preventDefault();
                inspect(card);
              }}
              aria-label={"调整" + label + "取景"}
              title={card.kind === "video" ? "取景或截取片段" : "调整取景"}
            >
              {card.thumb ? (
                <img
                  alt=""
                  src={
                    base(project) +
                    "thumbs/" +
                    encodeURIComponent(card.id) +
                    ".jpg"
                  }
                  loading="lazy"
                />
              ) : card.kind === "video" ? (
                <Film />
              ) : (
                <Image />
              )}
              <span className="cut-crop-icon">
                <Crop size={16} />
              </span>
            </button>
          )}
          {!card && still && (
            <img
              className="shot-still"
              loading="lazy"
              src={still}
              alt=""
              onError={(event) => {
                event.currentTarget.hidden = true;
              }}
            />
          )}
          <span className="cut-caption">
            {rowTitle && <strong>{rowTitle}</strong>}
            {summary && summary !== rowTitle && <span>{summary}</span>}
          </span>
          <span className="cut-length">
            {(missing || unfinished) && !expanded && rowTitle !== heading ? (
              <span className="shot-waiting">
                {unfinished ? "待补画" : "缺画面"}
              </span>
            ) : Number.isFinite(shot.est_sec) ? (
              shot.est_sec + " 秒"
            ) : (
              "—"
            )}
          </span>
          <ChevronDown aria-hidden="true" />
        </summary>
        <div className="cut-options">
          <div className="cut-media">
            <div className="cut-source">
              {heading !== rowTitle && <span>{heading}</span>}
              {cards.length > 0 && (
                <select
                  aria-label={graphic ? "主画面（更换素材将替换整镜）" : "画面"}
                  data-key="asset"
                  value={asset?.id || ""}
                  onChange={(e) => {
                    const selected = cards.find((c) => c.id === e.target.value);
                    if (selected)
                      update(withAsset(shot, selected, local), "替换");
                  }}
                >
                  {!asset && (
                    <option value="">
                      {graphic ? "替换整镜" : "更换画面"}
                    </option>
                  )}
                  {cards.map((c) => (
                    <option key={c.id} value={c.id}>
                      {labels.get(c.id)}
                    </option>
                  ))}
                </select>
              )}
              <Upload
                label={card || still ? "更换画面" : "补入画面"}
                sole={!cards.length}
                upload={upload}
              />
            </div>
            {study && (study.still || study.candidate) && (
              <details
                className="cut-study"
                onToggle={(event) => setShowStudy(event.currentTarget.open)}
              >
                <summary>
                  查看美术校样 <ChevronDown aria-hidden="true" />
                </summary>
                {showStudy && (
                  <figure>
                    <img
                      src={`/api/${project.id}/board/${project.run}/${shot.id}.jpg?study=1`}
                      alt="本组镜头的代表静帧"
                    />
                    <figcaption>
                      {study.shots.length > 1 && "全组代表构图 · "}
                      {study.still ? "静帧已通过" : "静帧未通过"}
                      {reviews?.length
                        ? ` · 静帧审看 ${reviews.length} 次`
                        : ""}
                      {study.status === "needs_review"
                        ? " · 动作待复核"
                        : study.status === "sampled"
                          ? " · 动作抽帧通过"
                          : " · 动画未完成"}
                    </figcaption>
                  </figure>
                )}
              </details>
            )}
            {graphic && !illustration && (
              <details className="cut-style">
                <summary>
                  {title ? "标题样式" : imageTitle ? "画面标题" : "画面样式"}{" "}
                  <ChevronDown aria-hidden="true" />
                </summary>
                <div>
                  {imageTitle && (
                    <label>
                      标题文字（留空取消）
                      <input
                        type="text"
                        data-key="headline"
                        placeholder="最多 20 字"
                        value={headline}
                        onChange={(e) =>
                          setVisual({ headline: e.target.value })
                        }
                      />
                    </label>
                  )}
                  {title && (
                    <>
                      {field("kicker", "小标题", v.kicker, (kicker) =>
                        setVisual({ kicker }),
                      )}
                      {field(
                        "translation",
                        "译文",
                        v.translation,
                        (translation) => setVisual({ translation }),
                      )}
                      {field(
                        "highlight",
                        "重点词（须在标题中）",
                        v.focus,
                        (focus) => setVisual({ focus }),
                      )}
                    </>
                  )}
                  {eligible &&
                    select(
                      "layout",
                      "版式",
                      layout || "",
                      { "": "标准版", poster: "彩印动排", photo: "实景叠字" },
                      (layout) => {
                        const next = layout ? shot : withArtwork(shot, "");
                        update({ ...next, visual: { ...next.visual, layout } });
                      },
                    )}
                  {!layout &&
                    (!imageTitle || headline.trim()) &&
                    select(
                      "theme",
                      "视觉风格",
                      v.theme || "cinema",
                      {
                        cinema: "深色暖光",
                        paper: "暖白纸张",
                        studio: "冷调蓝白",
                      },
                      (theme) => setVisual({ theme }),
                    )}
                  {layout === "poster" &&
                    select(
                      "theme",
                      "彩印配色",
                      v.theme || "studio",
                      { studio: "钴蓝", cinema: "墨黑", paper: "暖白" },
                      (theme) => setVisual({ theme }),
                    )}
                  {layout && (
                    <div className="cut-art">
                      <label>
                        {photo ? "满幅底图（必选）" : "配图（可选）"}
                        <select
                          id={"art-" + index}
                          data-key="art_asset"
                          required={photo}
                          value={art?.id || ""}
                          onChange={(e) =>
                            update(withArtwork(shot, e.target.value), "配图")
                          }
                        >
                          <option value="">
                            {photo ? "请选择项目图片" : "不加配图"}
                          </option>
                          {cards
                            .filter((c) => c.kind === "image")
                            .map((c) => (
                              <option key={c.id} value={c.id}>
                                {labels.get(c.id)}
                              </option>
                            ))}
                        </select>
                      </label>
                      <Upload
                        label={photo ? "补入底图" : "补入配图"}
                        upload={upload}
                        art
                      />
                    </div>
                  )}
                </div>
              </details>
            )}
          </div>
          <Fields className="cut-fine">
            {(missing || unfinished) && (
              <summary>
                调整文字和时长 <ChevronDown aria-hidden="true" />
              </summary>
            )}
            <div className="cut-copy">
              {v.type === "quote_card" ? (
                <p className="cut-quote">{v.quote}</p>
              ) : (
                <label>
                  {title ? "标题" : "字幕"}
                  <textarea
                    data-key={title ? "text" : "caption"}
                    value={(title ? v.text : shot.caption) || ""}
                    rows={1}
                    placeholder={
                      title
                        ? "输入标题"
                        : shot.narration?.trim()
                          ? "自动跟随旁白"
                          : "添加字幕"
                    }
                    onChange={(e) =>
                      title
                        ? setVisual({ text: e.target.value })
                        : update({ ...shot, caption: e.target.value })
                    }
                  />
                </label>
              )}
              <label>
                时长（秒）
                <input
                  type="number"
                  min={frame}
                  step="any"
                  data-key="est_sec"
                  aria-label="时长（秒）"
                  value={Number.isFinite(shot.est_sec) ? shot.est_sec : ""}
                  onChange={(e) =>
                    update({ ...shot, est_sec: e.target.valueAsNumber })
                  }
                />
              </label>
            </div>
            {!local && (
              <label>
                {project.options?.voice
                  ? "旁白"
                  : "旁白稿（仅在字幕留空时转为字幕）"}
                <textarea
                  data-key="narration"
                  rows={shot.narration ? 2 : 1}
                  placeholder="添加旁白"
                  value={shot.narration || ""}
                  onChange={(e) =>
                    update({ ...shot, narration: e.target.value })
                  }
                />
              </label>
            )}

            <div className="cut-footer">
              <details className="cut-advanced">
                <summary>
                  剪辑设置 <ChevronDown aria-hidden="true" />
                </summary>
                <div className="cut-settings">
                  {asset?.kind === "video" && (
                    <label>
                      入点（秒）
                      <input
                        type="number"
                        data-key="in"
                        min={0}
                        step="any"
                        value={Number.isNaN(v.in) ? "" : (v.in ?? 0)}
                        onChange={(e) =>
                          setVisual({ in: e.target.valueAsNumber })
                        }
                      />
                    </label>
                  )}
                  {asset?.kind === "image" &&
                    select(
                      "motion",
                      "运镜",
                      shot.camera?.motion || "hold",
                      {
                        hold: "固定",
                        push: "推近",
                        pull: "拉远",
                        pan_left: "左移",
                        pan_right: "右移",
                      },
                      (motion) =>
                        update({ ...shot, camera: { ...shot.camera, motion } }),
                    )}
                  {select(
                    "transition",
                    "切入",
                    shot.transition || "cut",
                    { cut: "直接切换", dissolve: "叠化" },
                    (transition) => update({ ...shot, transition }),
                  )}
                  {project.plan!.music?.enabled !== false &&
                    select(
                      "music",
                      "配乐",
                      shot.sound?.music || "none",
                      {
                        full: "正常",
                        soft: "轻声",
                        out: "淡出",
                        none: "不播放",
                      },
                      (music) =>
                        update({ ...shot, sound: { ...shot.sound, music } }),
                    )}
                </div>
              </details>
              {(fullDirection ||
                (reason &&
                  reason !== description &&
                  !copy.includes(reason))) && (
                <details className="cut-reason">
                  <summary>
                    为什么这样剪 <ChevronDown aria-hidden="true" />
                  </summary>
                  {fullDirection && <p>{fullDirection}</p>}
                  {reason &&
                    reason !== description &&
                    !copy.includes(reason) && <p>{reason}</p>}
                </details>
              )}
              <div className="cut-arrange">
                <time title="开始时间">
                  {timecode(stamp / 100)}.{String(stamp % 100).padStart(2, "0")}
                </time>
                {!filtered &&
                  action("上移", <ArrowUp />, () => move(-1), index === 0)}
                {!filtered &&
                  action(
                    "下移",
                    <ArrowDown />,
                    () => move(1),
                    index === count - 1,
                  )}
                {local && action("复制", <Copy />, duplicate)}
                {action("移除", <Trash2 />, () => move(0), count === 1)}
              </div>
            </div>
          </Fields>
        </div>
      </details>
    </article>
  );
}

type InspectorProps = {
  project: Project;
  card: Card;
  shot: Shot;
  original?: Shot;
  disabled: boolean;
  close: () => void;
  apply: (shot: Shot, splitAt?: number) => void;
};

const clamp = (value: number, max: number) => Math.max(0, Math.min(value, max));

function Inspector({
  project,
  card,
  shot,
  original,
  disabled,
  close,
  apply,
}: InspectorProps) {
  const dialog = useDialog();
  const video = useRef<HTMLVideoElement>(null);
  const image = useRef<HTMLImageElement>(null);
  const isVideo = card.kind === "video";
  const src = base(project) + "source/" + encodeURIComponent(card.id);
  const layout =
    (supportsGraphic(shot.visual) && shot.visual.layout) || undefined;
  const aspect = cropAspect(project.plan?.frame_size ?? [1920, 1080], layout);
  const initialIn = Number(shot.visual.in) || 0;
  const initialOut = unchangedClip(shot, original)
    ? original!.visual.out!
    : initialIn + (shot.est_sec || 0);
  const [start, setStart] = useState(initialIn);
  const [end, setEnd] = useState(
    Math.min(initialOut, card.seconds ?? Infinity),
  );
  const [duration, setDuration] = useState(card.seconds ?? 0);
  const [focus, setFocus] = useState(shot.camera?.focus || [0.5, 0.5]);
  const [zoom, setZoom] = useState(isVideo ? 1 : shot.camera?.zoom || 1);
  const [error, setError] = useState("");
  const [size, setSize] = useState({ width: 0, height: 0 });
  const { width, height } = size;
  const cw = Math.min(width, height * aspect) / zoom;
  const ch = cw / aspect;
  const x = focus[0] * width,
    y = focus[1] * height;

  function measure() {
    const media = video.current || image.current;
    if (media)
      setSize({ width: media.clientWidth, height: media.clientHeight });
  }

  useEffect(() => {
    const observer =
      typeof ResizeObserver === "function" ? new ResizeObserver(measure) : null;
    observer?.observe((video.current || image.current)!);
    measure();
    return () => {
      observer?.disconnect();
    };
  }, []);

  function position(event: MouseEvent<HTMLElement>) {
    const rect = event.currentTarget.getBoundingClientRect();
    if (
      !rect.width ||
      !rect.height ||
      (isVideo && event.clientY > rect.bottom - 51)
    )
      return;
    setFocus([
      clamp((event.clientX - rect.left) / rect.width, 1),
      clamp((event.clientY - rect.top) / rect.height, 1),
    ]);
  }

  function trim(value: number, first: boolean) {
    setError("");
    if (first) setStart(value);
    else setEnd(value);
    if (video.current && Number.isFinite(value))
      video.current.currentTime = clamp(value, duration);
  }

  function save(split = false) {
    const next = { ...shot, camera: { ...shot.camera, focus, zoom } };
    if (!isVideo) return apply(next);
    const length = wholeFrames(Math.min(end, duration) - start);
    if (!(start >= 0 && length >= frame && end <= duration + frame)) {
      setError("请在原片范围内选择至少一帧的片段。");
      return;
    }
    if (
      split ||
      start !== initialIn ||
      end !== Math.min(initialOut, card.seconds ?? Infinity)
    ) {
      next.visual = { ...shot.visual, in: start };
      next.est_sec = length;
    }
    if (!split) return apply(next);
    const cut = Math.round((video.current!.currentTime - start) * 25) / 25;
    if (!(cut > 0 && cut < length)) {
      setError("请把播放位置移到所选片段内部。");
      return;
    }
    apply(next, cut);
  }

  return (
    <dialog
      id="inspector"
      className="cut-inspector"
      ref={dialog}
      aria-labelledby="cut-title"
      onCancel={close}
    >
      <div className="cut-heading">
        <h3 id="cut-title" tabIndex={-1}>
          {isVideo ? "取景与截取" : "调整取景"}
        </h3>
        <span title={card.name}>{card.name}</span>
        <button className="icon" id="dismiss" onClick={close} aria-label="取消">
          <X size={18} />
        </button>
      </div>
      <p>
        点击画面指定主体。
        {layout
          ? "亮框表示" +
            (layout === "poster" ? "配图" : "底图") +
            "的基础取景。成片会轻推画面并叠加文字。"
          : isVideo
            ? "亮框表示保留区域。"
            : "亮框表示运镜前的基础取景。"}
      </p>
      <div className="cut-stage">
        <div className="cut-canvas" id="canvas">
          {isVideo ? (
            <video
              id="source"
              ref={video}
              src={src}
              controls
              playsInline
              preload="metadata"
              onClick={position}
              onLoadedMetadata={(e) => {
                const media = e.currentTarget;
                if (!duration && Number.isFinite(media.duration))
                  setDuration(media.duration);
                media.currentTime = initialIn;
                measure();
              }}
              onError={() =>
                setError(
                  "浏览器无法预览此编码。可关闭窗口后直接填写入点与时长。",
                )
              }
            />
          ) : (
            <img
              id="source"
              ref={image}
              src={src}
              alt="原图"
              onLoad={measure}
              onClick={position}
              onError={() =>
                setError("浏览器无法预览这张图片，请检查图片或更换素材。")
              }
            />
          )}
          <div
            className="cut-crop"
            id="crop"
            style={{
              width: cw,
              height: ch,
              left: clamp(x - cw / 2, width - cw),
              top: clamp(y - ch / 2, height - ch),
            }}
          />
          <div className="cut-cross" id="cross" style={{ left: x, top: y }} />
        </div>
      </div>
      {isVideo ? (
        <>
          <p>
            原片共 {duration.toFixed(2)}{" "}
            秒。拖动播放进度，选择片段的起点与终点。
          </p>
          <div className="cut-trim">
            {[true, false].map((first) => {
              const value = first ? start : end;
              return (
                <div key={String(first)}>
                  <label>
                    {first ? "入点（秒）" : "出点（秒）"}
                    <input
                      id={first ? "start" : "end"}
                      type="number"
                      min={first ? 0 : frame}
                      step={frame}
                      value={Number.isFinite(value) ? value : ""}
                      onChange={(e) => trim(e.target.valueAsNumber, first)}
                    />
                  </label>
                  <button
                    id={first ? "startHere" : "endHere"}
                    onClick={() => {
                      const now = video.current!.currentTime;
                      trim(
                        first ? wholeFrames(now) : Math.round(now * 25) / 25,
                        first,
                      );
                    }}
                  >
                    {first ? "以此处为起点" : "以此处为终点"}
                  </button>
                </div>
              );
            })}
          </div>
        </>
      ) : (
        <label className="cut-zoom">
          放大
          <input
            id="zoom"
            type="range"
            min="1"
            max="3"
            step=".01"
            value={zoom}
            onChange={(e) => setZoom(e.target.valueAsNumber)}
          />
          <span id="zoomValue">{zoom.toFixed(2)} ×</span>
        </label>
      )}
      {error && (
        <p className="cut-problem" id="problem" role="alert">
          {error}
        </p>
      )}
      <div className="cut-actions">
        <button
          className="btn"
          id="resetFocus"
          onClick={() => {
            setFocus([0.5, 0.5]);
            setZoom(1);
          }}
        >
          重置取景
        </button>
        {isVideo && project.mode === "local" && (
          <button
            className="btn"
            id="split"
            disabled={disabled}
            onClick={() => save(true)}
          >
            <Scissors size={16} />
            从播放处切开
          </button>
        )}
        <button
          className="btn primary"
          id="adopt"
          disabled={disabled}
          onClick={() => save()}
        >
          <Check size={16} />
          应用
        </button>
      </div>
    </dialog>
  );
}
