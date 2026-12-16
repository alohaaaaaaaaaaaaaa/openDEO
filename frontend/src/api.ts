import type { Project, Stage, Options } from "./types";

export const DEFAULT_VISUAL_BUDGET = 6;

export class ApiError extends Error {
  constructor(
    message: string,
    readonly code?: string,
  ) {
    super(message);
  }
}

export function mediaUses({ asr, voice, limit_cny }: Options) {
  return [
    asr && "识别说话内容",
    voice && "给旁白配音",
    limit_cny > 0 && "生成图片和视频",
  ]
    .filter(Boolean)
    .join("、");
}

export async function api<T = unknown>(
  path: string,
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const file = body instanceof File;
  let response: Response;
  try {
    response = await fetch("/api/" + path, {
      signal,
      ...(body === undefined
        ? {}
        : {
            method: "POST",
            headers: {
              "X-openDEO": "1",
              ...(!file ? { "Content-Type": "application/json" } : {}),
            },
            body: file ? body : JSON.stringify(body),
          }),
    });
  } catch (e) {
    if (signal?.aborted) throw e;
    throw new Error("暂时连不上工作台，请确认启动窗口仍然开着。");
  }
  const data = await response.json().catch(() => null);
  if (!response.ok || !data)
    throw new ApiError(
      data?.error || "这次操作没有完成，请稍后重试。",
      data?.code,
    );
  return data;
}
export const base = (p: Pick<Project, "id" | "run">) =>
  "/p/" + p.id + "/runs/" + p.run + "/";
export const defaultPrefs = ({ limit_cny, asr, voice }: Options): Options => ({
  limit_cny,
  asr,
  voice,
});
export const stages: Record<Stage, string> = {
  import: "创意与素材",
  direction: "确认方向",
  script: "编写脚本",
  board: "画面安排",
  review: "观看预览",
  deliver: "导出成片",
};
export const tasks: Record<string, string> = {
  local: "整理素材和画面",
  understand: "梳理内容，构思拍法",
  answers: "保存你的选择",
  script: "编排画面与声音",
  replan: "重新编排镜头",
  redraw: "补画未完成的动画",
  render: "合成画面与声音",
  revise: "按你的意见修改",
  deliver: "制作高清成片",
  restore: "打开历史版本",
};
export const accept =
  "image/*,video/*,audio/*,.mkv,.avi,.mov,.m4v,.heic,.heif,.tif,.tiff,.pdf,.docx,.md,.txt,.htm,.html";
export function saved<T>(key: string, fallback: T): T {
  try {
    return (
      JSON.parse(sessionStorage.getItem("opendeo:" + key) ?? "null") ?? fallback
    );
  } catch {
    return fallback;
  }
}
export function remember(key: string, value: unknown) {
  try {
    if (value === null) sessionStorage.removeItem("opendeo:" + key);
    else sessionStorage.setItem("opendeo:" + key, JSON.stringify(value));
  } catch {
    /* disabled browser storage */
  }
}
export function forgetProject(id: string) {
  try {
    for (const key of Object.keys(sessionStorage)) {
      const [app, field, project] = key.split(":");
      if (
        app === "opendeo" &&
        project === id &&
        ["board", "notes", "message", "brief", "errors", "decisions"].includes(
          field,
        )
      )
        sessionStorage.removeItem(key);
    }
  } catch {
    /* disabled browser storage */
  }
}
export const timecode = (s: number) =>
  [Math.floor(s / 60), Math.floor(s % 60)]
    .map((t) => String(t).padStart(2, "0"))
    .join(":");

export function durationText(seconds: number) {
  const minutes = Math.floor(seconds / 60);
  const rest = Number((seconds % 60).toFixed(2));
  if (!minutes) return rest + " 秒";
  return rest ? minutes + " 分 " + rest + " 秒" : minutes + " 分钟";
}
