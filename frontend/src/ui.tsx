import {
  useEffect,
  useId,
  useRef,
  useState,
  type ReactNode,
  type KeyboardEvent,
} from "react";
import { useDialog } from "./useDialog";
import { FileText, Film, Music, Plus, X } from "lucide-react";
import { accept, api, DEFAULT_VISUAL_BUDGET } from "./api";
import type { Options, QuickCutOptions } from "./types";
export type Notify = (message: string) => void;
export const formatSize = (n: number) =>
  n < 1024
    ? n + " B"
    : n < 1048576
      ? Math.round(n / 1024) + " KB"
      : n < 1073741824
        ? (n / 1048576).toFixed(1) + " MB"
        : (n / 1073741824).toFixed(2) + " GB";
export const downloadName = (name: string, v: string, ext: string) =>
  name.replace(/[\\/<>:"|?*\x00-\x1f]/g, "_").slice(0, 80) + "-V" + v + ext;
export function enter(e: KeyboardEvent<HTMLTextAreaElement>, send: () => void) {
  if (
    e.key === "Enter" &&
    (e.ctrlKey || e.metaKey) &&
    !e.shiftKey &&
    !e.nativeEvent.isComposing &&
    e.keyCode !== 229
  ) {
    e.preventDefault();
    send();
  }
}
export function Modal({
  title,
  children,
  close,
  className = "",
}: {
  title: string;
  children: ReactNode;
  close: () => void;
  className?: string;
}) {
  const ref = useDialog();
  return (
    <dialog
      className={"sheet " + className}
      aria-label={title}
      ref={ref}
      onCancel={(event) => {
        event.preventDefault();
        event.stopPropagation();
        close();
      }}
      onClick={(e) => {
        if (e.target === ref.current) close();
      }}
    >
      <div>
        <header className="row between">
          <h2 tabIndex={-1}>{title}</h2>
          <button
            type="button"
            className="icon"
            aria-label="关闭"
            onClick={close}
          >
            <X />
          </button>
        </header>
        {children}
      </div>
    </dialog>
  );
}
export function Attach({
  add,
  disabled = false,
  label = "添加素材",
}: {
  add: (list: File[]) => void;
  disabled?: boolean;
  label?: string;
}) {
  const ref = useRef<HTMLInputElement>(null);
  return (
    <>
      <input
        ref={ref}
        type="file"
        hidden
        multiple
        accept={accept}
        onChange={(e) => {
          add(Array.from(e.target.files || []));
          e.target.value = "";
        }}
      />
      <button
        type="button"
        className="btn attach"
        disabled={disabled}
        onClick={() => ref.current?.click()}
      >
        <Plus />
        {label}
      </button>
    </>
  );
}
export function FileThumb({ file }: { file: File }) {
  const [url, set] = useState("");
  useEffect(() => {
    if (!file.type.startsWith("image")) return;
    const u = URL.createObjectURL(file);
    set(u);
    return () => URL.revokeObjectURL(u);
  }, [file]);
  return url ? (
    <img alt="" src={url} />
  ) : file.type.startsWith("video") ? (
    <Film />
  ) : file.type.startsWith("audio") ? (
    <Music />
  ) : (
    <FileText />
  );
}
export async function upload(pid: string, files: File[], progress: Notify) {
  const errors: string[] = [];
  if (!files.length) return errors;
  const { token } = await api<{ token: string }>(pid + "/beginimport", {
    names: files.map((f) => f.name),
  });
  for (const [i, file] of files.entries()) {
    progress("正在导入 " + (i + 1) + " / " + files.length + " · " + file.name);
    try {
      await api(
        pid +
          "/upload?name=" +
          encodeURIComponent(file.name) +
          "&batch=" +
          encodeURIComponent(token),
        file,
      );
    } catch (e) {
      errors.push(file.name + " · " + (e as Error).message);
    }
  }
  return errors;
}
// A positive legacy value means enabled. A production estimate is confirmed separately.
export function visualLimit(enabled: boolean, previous: number) {
  return enabled ? (previous > 0 ? previous : DEFAULT_VISUAL_BUDGET) : 0;
}

export function GenerationToggle({
  generate,
  enable,
}: {
  generate: boolean;
  enable: (enabled: boolean) => void;
}) {
  const ids = useId();
  return (
    <div className="projectOptions">
      <label>
        <span>
          <span id={ids + "-visual"}>生成图片和视频</span>
          {generate && (
            <small id={ids + "-visual-help"}>
              分镜完成后，先看估价再决定。
            </small>
          )}
        </span>
        <input
          type="checkbox"
          aria-labelledby={ids + "-visual"}
          aria-describedby={generate ? ids + "-visual-help" : undefined}
          checked={generate}
          onChange={(e) => enable(e.target.checked)}
        />
      </label>
    </div>
  );
}

export function PreferencesPanel({
  prefs,
  save,
  close,
  connectMedia,
}: {
  connectMedia?: (uses: string) => void;
  prefs: Options;
  save: (v: Options) => void;
  close: () => void;
}) {
  const [generate, enable] = useState(prefs.limit_cny !== 0);
  return (
    <Modal title="剪辑选项" close={close}>
      <form
        className="prefs stack"
        onSubmit={(e) => {
          e.preventDefault();
          save({ ...prefs, limit_cny: visualLimit(generate, prefs.limit_cny) });
          close();
        }}
      >
        <GenerationToggle generate={generate} enable={enable} />
        {connectMedia && generate && (
          <button
            type="button"
            className="quietlink"
            onClick={() => connectMedia("生成图片和视频")}
          >
            设置 MiniMax 密钥
          </button>
        )}
        <button className="btn primary" type="submit">
          完成
        </button>
      </form>
    </Modal>
  );
}

export function QuickCutPanel({
  audio,
  submit,
  close,
  disabled,
}: {
  audio: string[];
  submit: (settings: QuickCutOptions) => void;
  close: () => void;
  disabled: boolean;
}) {
  const [p, update] = useState<QuickCutOptions>({
    title: "",
    aspect: "auto",
    music: "calm",
    original: true,
    still_seconds: 4,
  });
  const set = (changes: Partial<QuickCutOptions>) =>
    update({ ...p, ...changes });
  return (
    <Modal title="本机快剪" close={close}>
      <form
        className="prefs stack"
        onSubmit={(e) => {
          e.preventDefault();
          if (disabled) return;
          submit({
            ...p,
            music_file: p.music === "uploaded" ? p.music_file || audio[0] : "",
          });
        }}
      >
        <p className="muted">
          按文件名排列照片和视频，跳过文稿和故事策划。稍后可以逐镜调整顺序、时长和字幕。
        </p>
        <fieldset className="stack" disabled={disabled}>
          <label>
            片头标题
            <input
              placeholder="留空，直接进入画面"
              value={p.title}
              onChange={(e) => set({ title: e.target.value })}
            />
          </label>
          <div className="row">
            <label>
              画面比例
              <select
                value={p.aspect}
                onChange={(e) => set({ aspect: e.target.value })}
              >
                <option value="auto">跟随第一镜</option>
                <option value="16:9">横屏 16:9</option>
                <option value="9:16">竖屏 9:16</option>
                <option value="1:1">方形 1:1</option>
              </select>
            </label>
            <label>
              每张照片（秒）
              <input
                type="number"
                min=".04"
                max="3600"
                step="any"
                required
                value={p.still_seconds || ""}
                onChange={(e) => set({ still_seconds: Number(e.target.value) })}
              />
            </label>
          </div>
          <label>
            配乐
            <select
              value={p.music}
              onChange={(e) => set({ music: e.target.value })}
            >
              <option value="calm">舒缓</option>
              <option value="bright">轻快</option>
              <option value="tense">紧张</option>
              <option value="none">不配乐</option>
              {audio.length > 0 && (
                <option value="uploaded">使用我的音乐</option>
              )}
            </select>
          </label>
          {p.music === "uploaded" && (
            <label>
              已获授权的音乐
              <select
                required
                value={p.music_file || audio[0]}
                onChange={(e) => set({ music_file: e.target.value })}
              >
                {audio.map((name) => (
                  <option key={name}>{name}</option>
                ))}
              </select>
            </label>
          )}
          <label>
            <input
              type="checkbox"
              checked={p.original}
              onChange={(e) => set({ original: e.target.checked })}
            />
            保留视频原声
          </label>
        </fieldset>
        <div className="row quickActions">
          <button className="btn" type="button" onClick={close}>
            取消
          </button>
          <button className="btn primary" disabled={disabled} type="submit">
            准备分镜
          </button>
        </div>
      </form>
    </Modal>
  );
}
