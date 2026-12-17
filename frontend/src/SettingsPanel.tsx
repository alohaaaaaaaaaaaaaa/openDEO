import { useLayoutEffect, useRef, useState } from "react";
import {
  ChevronLeft,
  ChevronRight,
  CheckCircle2,
  CircleAlert,
  Folder,
  LoaderCircle,
  X,
} from "lucide-react";
import { api, ApiError, DEFAULT_VISUAL_BUDGET } from "./api";
import { useDialog } from "./useDialog";
import { GenerationToggle, visualLimit } from "./ui";
import type { Settings } from "./types";
import {
  SecretField,
  SettingsIndex,
  titles,
  type SettingsPage,
} from "./SettingsFields";
import { VoiceChoices } from "./VoiceChoices";
import { ProjectStorage } from "./ProjectStorage";
import { voiceLabel } from "./voices";
import "./settings.css";

type Props = {
  settings: Settings;
  projectUses?: string;
  onSave: (next: Settings) => void;
  onStorageChange?: () => void;
  close: () => void;
};
type Action = "save" | "test" | "clear";
type Notice = { error: boolean; text: string; temporary?: boolean };
const defaults = {
  provider: "minimax",
  model: "MiniMax-M4",
  fast_model: "",
  voice_id: "",
  asr: true,
  voice: true,
  limit_cny: DEFAULT_VISUAL_BUDGET,
} as const;

export function SettingsPanel({
  settings,
  projectUses = "",
  onSave,
  onStorageChange,
  close,
}: Props) {
  const dialog = useDialog();
  const content = useRef<HTMLDivElement>(null);
  const probe = useRef<AbortController | null>(null);
  const [page, setPage] = useState<SettingsPage>("home");
  const [busy, setBusy] = useState<Action | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [savingStorage, setSavingStorage] = useState(false);
  const [confirmation, ask] = useState<"clear" | "test" | null>(null);
  const [draft, setDraft] = useState(settings);
  const [mediaKey, setMediaKey] = useState("");
  const [chatKey, setChatKey] = useState("");
  const [manualProvider, selectProvider] = useState(false);
  const [visual, setVisual] = useState<boolean>();
  const focusTarget = useRef("");
  const home = page === "home";
  const parent =
    page === "advanced" || page === "storage" ? "home" : "advanced";
  const temporary = settings.source === "session";
  const canClear =
    settings.source === "saved" || temporary || !!settings.warning;
  const changing = busy === "save" || busy === "clear" || savingStorage;

  // Connecting just the media service must preserve an existing planner.
  const addMedia =
    settings.provider === "compatible" && settings.configured && !!projectUses;
  const compatible = draft.provider === "compatible";
  const mediaStored =
    settings.has_minimax_key && draft.region === settings.region;
  const chatStored =
    settings.has_api_key &&
    draft.base_url.trim().replace(/\/+$/, "") === settings.base_url;
  const changedRegion = settings.has_minimax_key && !mediaStored;
  const plannerOnly = compatible && !mediaStored && !mediaKey.trim();
  const enabled = visual ?? (!plannerOnly && draft.limit_cny !== 0);
  const limit = visualLimit(enabled, draft.limit_cny);
  const connectingMedia = !settings.has_minimax_key && !!mediaKey.trim();
  const needMedia = !compatible || enabled || !!projectUses || changedRegion;
  const changed =
    !!(mediaKey.trim() || chatKey.trim()) ||
    ["provider", "region", "base_url", "model", "fast_model", "voice_id"].some(
      (key) => draft[key as keyof Settings] !== settings[key as keyof Settings],
    ) ||
    limit !== settings.limit_cny;
  const isDefault =
    !compatible &&
    draft.model.trim() === defaults.model &&
    !draft.fast_model.trim() &&
    !draft.voice_id &&
    enabled;
  const done = settings.configured && !changed && (!addMedia || mediaStored);
  const status =
    notice ??
    (home && settings.warning ? { error: true, text: settings.warning } : null);

  useLayoutEffect(() => () => probe.current?.abort(), []);
  useLayoutEffect(() => {
    if (content.current) content.current.scrollTop = 0;
    dialog.current
      ?.querySelector<HTMLElement>("h2")
      ?.focus({ preventScroll: true });
  }, [page, confirmation]);
  useLayoutEffect(() => {
    if (!focusTarget.current) return;
    dialog.current
      ?.querySelector<HTMLInputElement>(focusTarget.current)
      ?.focus();
    focusTarget.current = "";
  }, [page, notice, confirmation]);

  function navigate(next: SettingsPage) {
    setNotice(null);
    ask(null);
    setPage(next);
  }
  function edit(values: Partial<Settings> = {}) {
    setNotice(null);
    setDraft((prev) => ({ ...prev, ...values }));
  }
  function provider(next: Settings["provider"]) {
    setChatKey("");
    edit({
      provider: next,
      base_url: settings.base_url,
      model:
        next === settings.provider
          ? settings.model
          : next === "minimax"
            ? defaults.model
            : "",
      fast_model: next === settings.provider ? settings.fast_model : "",
      ...(!settings.has_minimax_key && settings.provider === "compatible"
        ? {
            limit_cny:
              next === "minimax"
                ? visualLimit(true, settings.limit_cny)
                : settings.limit_cny,
          }
        : {}),
    });
  }
  function changeMediaKey(value: string) {
    setMediaKey(value);
    // A new MiniMax key on the simple page switches the whole setup only
    // when the user has not explicitly chosen a separate planner.
    if (
      home &&
      settings.provider === "compatible" &&
      !addMedia &&
      !manualProvider
    )
      provider(value.trim() ? "minimax" : "compatible");
    else edit();
  }
  function restore() {
    selectProvider(true);
    setChatKey("");
    setVisual(undefined);
    edit({ ...defaults, base_url: settings.base_url });
  }
  function mediaPurpose() {
    if (changedRegion) return "更换地区后，请填写对应地区的密钥。";
    if (addMedia && compatible)
      return "这支影片需要" + projectUses + "。原有策划模型会保留。";
    if (
      home &&
      settings.provider === "compatible" &&
      settings.configured &&
      !manualProvider
    )
      return compatible
        ? "正在使用其他平台策划。填入密钥并保存可改用 MiniMax。"
        : "保存后将改用 MiniMax 编剧、配音和生成画面，由 MiniMax 按用量计费。";
    if (compatible)
      return needMedia
        ? "用于识别说话内容、配音和生成画面。两家平台分别计费。"
        : "只用其他平台策划时可留空。配音和生成画面需要这把密钥。";
    if (!home) return undefined;
    return mediaStored && !mediaKey
      ? "openDEO 免费开源。AI 服务由 MiniMax 按用量计费。"
      : "只需一把密钥就能编剧、配音和生成画面。\nopenDEO 免费开源，AI 服务由 MiniMax 按用量计费。";
  }
  function dismiss() {
    if (changing) return;
    probe.current?.abort();
    close();
  }
  function invalid(text: string, next?: SettingsPage, selector?: string) {
    ask(null);
    if (next) setPage(next);
    focusTarget.current = selector ?? "";
    setNotice({ error: true, text });
  }
  async function submit(
    action: Action,
    persist = !temporary,
    confirmed = false,
  ) {
    if (busy) return;
    if (action === "save" && done && persist === !temporary) {
      close();
      return;
    }
    const model = draft.model.trim();
    if (action !== "clear") {
      if (compatible && !draft.base_url.trim())
        return invalid("请填写接口地址。", "service", '[name="endpoint"]');
      if (!model)
        return invalid("请填写主模型名称。", "service", '[name="model"]');
      if (compatible && !chatStored && !chatKey.trim())
        return invalid(
          "请填写对应平台的策划密钥。",
          "service",
          '[name="plannerKey"]',
        );
      if (
        (!compatible || (action === "save" && needMedia)) &&
        !mediaStored &&
        !mediaKey.trim()
      ) {
        const text = changedRegion
          ? "请填写新地区的 MiniMax 密钥。"
          : projectUses
            ? "这支影片需要" + projectUses + "，请填写 MiniMax 密钥。"
            : compatible
              ? "生成图片和视频需要 MiniMax 密钥。"
              : "请先粘贴 MiniMax 密钥。";
        return invalid(
          text,
          compatible || changedRegion || page === "service"
            ? "service"
            : "home",
          '[name="mediaKey"]',
        );
      }
    }
    if (action !== "save" && !confirmed) {
      setNotice(null);
      ask(action);
      return;
    }
    const planner = {
      provider: draft.provider,
      model,
      ...(compatible
        ? { base_url: draft.base_url.trim(), api_key: chatKey.trim() }
        : { region: draft.region, minimax_key: mediaKey.trim() }),
    };
    const body = {
      ...planner,
      region: draft.region,
      fast_model: draft.fast_model.trim(),
      voice_id: draft.voice_id,
      asr: !plannerOnly && (connectingMedia || draft.asr),
      voice: !plannerOnly && (connectingMedia || draft.voice),
      limit_cny: limit,
      persist,
      ...(compatible && mediaKey.trim()
        ? { minimax_key: mediaKey.trim() }
        : {}),
    };
    setBusy(action);
    setNotice(null);
    try {
      if (action === "test") {
        const controller = new AbortController();
        probe.current = controller;
        const result = await api<{ ok: boolean; message: string }>(
          "settings/test",
          planner,
          controller.signal,
        );
        if (!controller.signal.aborted)
          setNotice({ error: !result.ok, text: result.message });
      } else {
        const next = await api<Settings>(
          "settings/" + action,
          action === "clear" ? {} : body,
        );
        onSave(next);
        close();
      }
    } catch (error) {
      if (!probe.current?.signal.aborted) {
        setNotice({
          error: true,
          text: error instanceof Error ? error.message : "操作未完成，请重试。",
          temporary:
            action === "save" &&
            persist &&
            error instanceof ApiError &&
            error.code === "storage_unavailable",
        });
      }
    } finally {
      setBusy(null);
      ask(null);
    }
  }

  const media = (
    <SecretField
      key={(home ? "home" : draft.provider) + draft.region}
      name="mediaKey"
      region={draft.region}
      label={home || !compatible ? "MiniMax 密钥" : "MiniMax 制作密钥"}
      purpose={mediaPurpose()}
      required={needMedia}
      stored={mediaStored}
      value={mediaKey}
      set={changeMediaKey}
    />
  );
  const service = (
    <>
      <div className="opset-list">
        <label className="opset-setting">
          使用其他平台
          <input
            type="checkbox"
            role="switch"
            checked={compatible}
            onChange={(e) => {
              selectProvider(true);
              provider(e.target.checked ? "compatible" : "minimax");
            }}
          />
        </label>
        {compatible && (
          <label className="opset-setting">
            接口地址
            <input
              type="url"
              name="endpoint"
              value={draft.base_url}
              autoComplete="off"
              placeholder="https://api.openai.com/v1"
              spellCheck={false}
              onChange={(e) => {
                setChatKey("");
                edit({ base_url: e.target.value });
              }}
            />
          </label>
        )}
        <label className="opset-setting">
          主模型
          <input
            name="model"
            value={draft.model}
            placeholder="填写模型名称"
            spellCheck={false}
            onChange={(e) => edit({ model: e.target.value })}
          />
        </label>
        <label className="opset-setting">
          快速模型
          <input
            value={draft.fast_model}
            placeholder="跟随主模型"
            spellCheck={false}
            onChange={(e) => edit({ fast_model: e.target.value })}
          />
        </label>
      </div>
      {compatible && (
        <SecretField
          name="plannerKey"
          label="策划密钥"
          purpose="用于对话、分析素材和编写分镜。请填写上方平台的密钥。"
          required
          stored={chatStored}
          value={chatKey}
          set={(value) => {
            setChatKey(value);
            edit();
          }}
        />
      )}
      <div className="opset-list">
        <label className="opset-setting">
          MiniMax 服务地区
          <select
            value={draft.region}
            onChange={(e) => {
              setMediaKey("");
              edit({ region: e.target.value as Settings["region"] });
            }}
          >
            <option value="cn">中国大陆</option>
            <option value="global">国际</option>
          </select>
        </label>
      </div>
      {(compatible || changedRegion || !mediaStored || mediaKey) && media}
      <div className="opset-line opset-tools">
        <button
          className="opset-link"
          type="button"
          onClick={() => submit("test")}
        >
          测试连接
        </button>
        {temporary && (
          <button
            type="button"
            className="opset-link"
            onClick={() => submit("save", true)}
          >
            保存到本机
          </button>
        )}
        {canClear && (
          <button
            className="opset-link danger"
            type="button"
            onClick={() => submit("clear")}
          >
            清除设置
          </button>
        )}
      </div>
    </>
  );
  const pending = <LoaderCircle className="opset-spin" />;
  const showSave = page !== "storage" && (home || changed);
  return (
    <dialog
      ref={dialog}
      className="opset"
      aria-labelledby="opset-title"
      onCancel={(e) => {
        e.preventDefault();
        if (confirmation && !busy) ask(null);
        else dismiss();
      }}
    >
      <form
        autoComplete="off"
        noValidate
        onSubmit={(e) => {
          e.preventDefault();
          if (!confirmation && !notice?.temporary && showSave)
            void submit("save");
        }}
      >
        <header className="opset-header">
          {!home && !confirmation && (
            <button
              type="button"
              className="icon"
              aria-label={"返回" + titles[parent]}
              disabled={!!busy || savingStorage}
              onClick={() => navigate(parent)}
            >
              <ChevronLeft />
            </button>
          )}
          <h2 tabIndex={-1} id="opset-title">
            {confirmation === "test"
              ? "测试连接"
              : confirmation === "clear"
                ? "清除设置？"
                : titles[page]}
          </h2>
          <button
            type="button"
            className="icon"
            aria-label="关闭设置"
            disabled={changing}
            onClick={dismiss}
          >
            <X />
          </button>
        </header>
        <div className="opset-content" ref={content}>
          {confirmation ? (
            <p className="opset-question">
              {confirmation === "test"
                ? "向主模型发送一条简短文字，可能产生少量费用，由模型服务商收取。不会发送项目内容或保存设置。"
                : "清除本机保存的密钥和 AI 设置。项目、素材和保存位置都会保留。"}
            </p>
          ) : (
            <fieldset className="opset-stack" disabled={!!busy}>
              {home && (
                <>
                  {media}
                  <button
                    type="button"
                    className="opset-row opset-list"
                    onClick={() => navigate("storage")}
                  >
                    <Folder aria-hidden="true" />
                    <span className="grow">{titles.storage}</span>
                    <ChevronRight aria-hidden="true" />
                  </button>
                </>
              )}
              {page === "storage" && (
                <ProjectStorage
                  onSaving={setSavingStorage}
                  onChange={onStorageChange}
                />
              )}
              {page === "advanced" && (
                <>
                  <SettingsIndex
                    voice={draft.voice_id}
                    service={
                      compatible ? draft.model.trim() || "其他平台" : "MiniMax"
                    }
                    open={navigate}
                  />
                  <GenerationToggle
                    generate={enabled}
                    enable={(next) => {
                      setVisual(next);
                      setNotice(null);
                    }}
                  />
                  {!isDefault && (
                    <button
                      type="button"
                      className="opset-link"
                      onClick={restore}
                    >
                      恢复默认设置
                    </button>
                  )}
                </>
              )}
              {page === "voice" && (
                <VoiceChoices
                  savedVoice={settings.voice_id}
                  saving={changing}
                  voice={draft.voice_id}
                  set={(voice_id) => edit({ voice_id })}
                />
              )}
              {page === "service" && service}
            </fieldset>
          )}
          {status && !confirmation && (
            <div
              role={status.error ? "alert" : "status"}
              className={"opset-notice" + (status.error ? "" : " is-ok")}
            >
              {status.error ? <CircleAlert /> : <CheckCircle2 />}
              <span>{status.text}</span>
            </div>
          )}
        </div>
        {confirmation ? (
          <footer className="opset-actions">
            <button
              className="btn"
              type="button"
              disabled={!!busy}
              onClick={() => ask(null)}
            >
              取消
            </button>
            <button
              className={
                "btn " + (confirmation === "clear" ? "opset-danger" : "primary")
              }
              type="button"
              disabled={!!busy}
              onClick={() => submit(confirmation, !temporary, true)}
            >
              {busy && pending}
              {confirmation === "clear"
                ? "确认清除"
                : busy
                  ? "测试中…"
                  : "开始测试"}
            </button>
          </footer>
        ) : notice?.temporary ? (
          <footer className="opset-actions">
            <button
              type="button"
              disabled={!!busy}
              className="btn"
              onClick={() => submit("save", false)}
            >
              临时使用
            </button>
            <button
              type="button"
              disabled={!!busy}
              className="btn primary"
              onClick={() => submit("save", true)}
            >
              重新保存
            </button>
          </footer>
        ) : (
          (showSave || page === "voice") && (
            <footer className="opset-actions">
              {home && (
                <button
                  type="button"
                  className="opset-link opset-more"
                  disabled={!!busy}
                  onClick={() => navigate("advanced")}
                >
                  高级设置
                  <ChevronRight />
                </button>
              )}
              {page === "voice" && (
                <p className="voice-current" aria-live="polite">
                  {showSave || draft.voice_id ? (
                    <>
                      已选<span>{voiceLabel(draft.voice_id)}</span>
                    </>
                  ) : (
                    "点播放键免费试听，点名称选用。"
                  )}
                </p>
              )}
              {showSave && (
                <button type="submit" disabled={!!busy} className="btn primary">
                  {busy === "save" && pending}
                  {done ? "完成" : temporary ? "应用更改" : "保存设置"}
                </button>
              )}
            </footer>
          )
        )}
      </form>
    </dialog>
  );
}
