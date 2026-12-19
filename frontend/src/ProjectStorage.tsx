import { useEffect, useState } from "react";
import {
  CheckCircle2,
  CircleAlert,
  FolderOpen,
  LoaderCircle,
} from "lucide-react";
import { api } from "./api";

type Location = {
  root: string;
  defaultRoot: string;
  canPick: boolean;
};

type Props = {
  onSaving: (saving: boolean) => void;
  onChange?: () => void;
};

export function ProjectStorage({ onSaving, onChange }: Props) {
  const [location, setLocation] = useState<Location>();
  const [attempt, retry] = useState(0);
  const [draft, setDraft] = useState<string>();
  const [pending, setPending] = useState<"open" | "pick" | "save">();
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    setError("");
    api<Location>("storage", undefined, controller.signal)
      .then(setLocation)
      .catch((e: Error) => {
        if (!controller.signal.aborted) setError(e.message);
      });
    return () => controller.abort();
  }, [attempt]);

  if (!location) {
    return error ? (
      <>
        <p role="alert">{error}</p>
        <button
          className="opset-link"
          type="button"
          onClick={() => retry(attempt + 1)}
        >
          重试
        </button>
      </>
    ) : (
      <p role="status">正在读取保存位置…</p>
    );
  }

  const path = draft ?? location.root;
  // A trailing space can be part of the chosen folder name on macOS and Linux.
  const windows = location.defaultRoot.includes("\\");
  const folder = windows ? path.trim() : path.trimStart();
  const changed = folder !== location.root;
  const isDefault = folder === location.defaultRoot;

  function edit(value: string) {
    setDraft(value);
    setSaved(false);
    setError("");
  }

  // Storage changes are independent of the unfinished AI settings form.
  async function change(action: "open" | "pick" | "save") {
    if (pending) return;
    setPending(action);
    onSaving(true);
    setError("");
    setSaved(false);
    try {
      if (action === "open") {
        await api("storage/open", {});
        return;
      }
      if (action === "pick") {
        const chosen = await api<{ path: string | null }>("storage/pick", {});
        if (chosen.path) edit(chosen.path);
        return;
      }
      const next = await api<Location>("storage", {
        path: isDefault ? "" : folder,
      });
      setLocation(next);
      setDraft(undefined);
      setSaved(true);
      onChange?.();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setPending(undefined);
      onSaving(false);
    }
  }

  return (
    <>
      <div className="opset-field">
        <div className="opset-line">
          <label htmlFor="opset-path">文件夹路径</label>
          <button
            className="opset-link"
            type="button"
            title={location.root}
            disabled={!!pending}
            onClick={() => change("open")}
          >
            <FolderOpen aria-hidden="true" />
            {changed ? "打开已保存的位置" : "打开文件夹"}
          </button>
        </div>
        <textarea
          id="opset-path"
          className="opset-path"
          rows={2}
          value={path}
          title={path}
          dir="ltr"
          aria-describedby="opset-path-hint"
          placeholder={windows ? "例如 D:\\视频" : "输入已有文件夹的完整路径"}
          autoCapitalize="off"
          spellCheck={false}
          disabled={!!pending}
          onChange={(e) => edit(e.target.value.replace(/[\r\n]+$/, ""))}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.nativeEvent.isComposing)
              e.preventDefault();
          }}
        />
        <p id="opset-path-hint">已有项目留在原处，仍可从「我的项目」打开。</p>
      </div>
      {(saved || error) && (
        <div
          role={error ? "alert" : "status"}
          className={
            "opset-notice opset-storage-notice" + (error ? "" : " is-ok")
          }
        >
          {error ? <CircleAlert /> : <CheckCircle2 />}
          <span>{error || "保存位置已更新"}</span>
        </div>
      )}
      <div className="opset-line opset-storage-actions">
        {!isDefault && (
          <button
            type="button"
            className="opset-link"
            disabled={!!pending}
            title={location.defaultRoot}
            onClick={() => edit(location.defaultRoot)}
          >
            恢复默认位置
          </button>
        )}
        <div className="opset-storage-buttons">
          {location.canPick && (
            <button
              type="button"
              className="btn"
              disabled={!!pending}
              onClick={() => change("pick")}
            >
              {pending === "pick" && <LoaderCircle className="opset-spin" />}
              选择文件夹
            </button>
          )}
          <button
            className="btn primary"
            type="button"
            disabled={!!pending || !folder || !changed}
            onClick={() => change("save")}
          >
            {pending === "save" && <LoaderCircle className="opset-spin" />}
            保存
          </button>
        </div>
      </div>
    </>
  );
}
