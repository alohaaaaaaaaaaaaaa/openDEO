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
  const [manual, setManual] = useState(false);
  const [path, setPath] = useState("");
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

  function edit(value: string) {
    setPath(value);
    setSaved(false);
    setError("");
  }

  // Storage changes are independent of the unfinished AI settings form.
  async function change(action: "open" | "pick" | "save", folder?: string) {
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
        if (!chosen.path) return;
        folder = chosen.path;
        setPending("save");
      }
      const next = await api<Location>("storage", { path: folder });
      setLocation(next);
      setPath("");
      setManual(false);
      setSaved(true);
      onChange?.();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setPending(undefined);
      onSaving(false);
    }
  }

  const editing = !location.canPick || manual;
  const save = () => {
    if (path.trim()) void change("save", path.trim());
  };

  return (
    <>
      <div className="opset-field">
        <div className="opset-line">
          当前位置
          <button
            className="opset-link"
            type="button"
            disabled={!!pending}
            onClick={() => change("open")}
          >
            <FolderOpen aria-hidden="true" /> 打开文件夹
          </button>
        </div>
        <div className="opset-list opset-path" dir="ltr">
          {location.root}
        </div>
        <p>
          更改后，新项目会保存在所选位置的 openDEO
          文件夹里。已有项目留在原处，仍可从「我的项目」打开。
        </p>
      </div>
      {editing && (
        <label className="opset-field">
          文件夹路径
          <input
            type="text"
            value={path}
            dir="ltr"
            placeholder={
              location.defaultRoot.includes("\\")
                ? "例如 D:\\视频"
                : "输入已有文件夹的完整路径"
            }
            autoCapitalize="off"
            spellCheck={false}
            autoFocus={manual}
            disabled={!!pending}
            onChange={(e) => edit(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.nativeEvent.isComposing) {
                e.preventDefault();
                save();
              }
            }}
          />
        </label>
      )}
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
        {location.root !== location.defaultRoot && !manual && (
          <button
            type="button"
            className="opset-link"
            disabled={!!pending}
            title={location.defaultRoot}
            onClick={() => change("save", "")}
          >
            恢复默认位置
          </button>
        )}
        {location.canPick && (
          <button
            type="button"
            className="opset-link"
            disabled={!!pending}
            onClick={() => {
              edit("");
              setManual(!manual);
            }}
          >
            {manual ? "取消" : "输入路径"}
          </button>
        )}
        <button
          className="btn primary"
          type="button"
          disabled={!!pending || (editing && !path.trim())}
          onClick={editing ? save : () => change("pick")}
        >
          {pending && pending !== "open" && (
            <LoaderCircle className="opset-spin" />
          )}
          {editing ? "保存位置" : "选择文件夹"}
        </button>
      </div>
    </>
  );
}
