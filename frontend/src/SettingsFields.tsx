import { useId, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import {
  AudioLines,
  ChevronRight,
  Copy,
  Eye,
  EyeOff,
  SlidersHorizontal,
} from "lucide-react";
import type { Settings } from "./types";
import { Modal } from "./ui";
import { voiceLabel } from "./voices";

export const titles = {
  home: "设置",
  advanced: "高级设置",
  storage: "项目保存位置",
  voice: "旁白声音",
  service: "模型与连接",
};
export type SettingsPage = keyof typeof titles;

function Row({
  page,
  value,
  icon,
  open,
}: {
  page: "voice" | "service";
  value: string;
  icon: ReactNode;
  open: (page: SettingsPage) => void;
}) {
  const id = useId();
  return (
    <button
      type="button"
      className="opset-row"
      onClick={() => open(page)}
      aria-label={titles[page]}
      aria-describedby={id}
    >
      {icon}
      <span>{titles[page]}</span>
      <span id={id} className="opset-value">
        {value}
      </span>
      <ChevronRight aria-hidden="true" />
    </button>
  );
}

export function SettingsIndex({
  voice,
  service,
  open,
}: {
  voice: string;
  service: string;
  open: (page: SettingsPage) => void;
}) {
  return (
    <div className="opset-list">
      <Row
        icon={<AudioLines />}
        page="voice"
        value={voiceLabel(voice)}
        open={open}
      />
      <Row
        icon={<SlidersHorizontal />}
        page="service"
        value={service}
        open={open}
      />
    </div>
  );
}

function KeyHelp({
  label,
  region,
  close,
}: {
  label: string;
  region?: Settings["region"];
  close: () => void;
}) {
  const [copied, feedback] = useState("");
  const site =
    region === "cn"
      ? "https://platform.minimax.cn"
      : "https://platform.minimax.io";
  const path = region === "cn" ? "/console/keys" : "";
  async function copy() {
    try {
      await navigator.clipboard.writeText(site + path);
      feedback("已复制");
    } catch {
      feedback("请选中网址复制");
    }
  }
  // Keep the help actions outside the settings form, including the close button.
  return createPortal(
    <Modal
      className="keyHelp"
      title={region ? "如何获取 " + label : "如何获取" + label}
      close={close}
    >
      {region ? (
        <ol>
          <li>
            用浏览器登录 MiniMax {region === "cn" ? "国内" : "国际"}开放平台。
            <div className="keySite">
              <span>
                {site}
                <wbr />
                {path}
              </span>
              <button type="button" className="opset-link" onClick={copy}>
                <Copy aria-hidden="true" />
                <span aria-live="polite">{copied || "复制网址"}</span>
              </button>
            </div>
          </li>
          <li>在「API Key」页面创建并复制密钥。</li>
          <li>回到设置，粘贴密钥并保存。</li>
        </ol>
      ) : (
        <ol>
          <li>登录你用来策划视频的平台，在控制台创建并复制 API Key。</li>
          <li>回到「模型与连接」，粘贴到「{label}」。</li>
          <li>确认接口地址和模型名称都来自该平台，再点「保存设置」。</li>
        </ol>
      )}
    </Modal>,
    document.body,
  );
}

export function SecretField({
  name,
  label,
  purpose,
  required,
  stored,
  value,
  set,
  region,
}: {
  name: string;
  label: string;
  purpose?: string;
  required: boolean;
  stored: boolean;
  value: string;
  set: (v: string) => void;
  region?: Settings["region"];
}) {
  const id = useId();
  const [reveal, show] = useState(false);
  const [help, toggle] = useState(false);
  return (
    <div className="opset-field">
      <div className="opset-line">
        <label htmlFor={id}>
          {label}
          {stored && !value && <span className="opset-hint">已设置</span>}
          {!stored && !required && <span className="opset-hint">选填</span>}
        </label>
        <button
          type="button"
          className="opset-link"
          aria-label={"如何获取" + label}
          aria-haspopup="dialog"
          onClick={() => toggle(true)}
        >
          如何获取
        </button>
      </div>
      <div className="opset-secret">
        <input
          id={id}
          name={name}
          type={reveal ? "text" : "password"}
          aria-label={label}
          aria-required={required && !stored}
          aria-describedby={purpose ? id + "-purpose" : undefined}
          autoComplete="off"
          autoCorrect="off"
          autoCapitalize="off"
          spellCheck={false}
          value={value}
          onChange={(e) => set(e.target.value)}
          placeholder={
            stored
              ? "粘贴新密钥可更换"
              : region
                ? "粘贴 MiniMax API Key"
                : "粘贴该平台的 API Key"
          }
        />
        <button
          type="button"
          className="icon"
          aria-label={(reveal ? "隐藏" : "显示") + label}
          onClick={() => show(!reveal)}
        >
          {reveal ? <EyeOff /> : <Eye />}
        </button>
      </div>
      {purpose && <p id={id + "-purpose"}>{purpose}</p>}
      {help && (
        <KeyHelp label={label} region={region} close={() => toggle(false)} />
      )}
    </div>
  );
}
