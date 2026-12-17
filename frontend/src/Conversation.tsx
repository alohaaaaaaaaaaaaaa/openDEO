import { useEffect, useRef, useState } from "react";
import {
  ArrowUp,
  Clock3,
  MessageCircle,
  SlidersHorizontal,
  X,
} from "lucide-react";
import { api, saved, remember, timecode } from "./api";
import { enter, type Notify } from "./ui";
import type { Act, Project, Options, Proposal } from "./types";

type Props = {
  p: Project;
  act: Act;
  notify: Notify;
  configured: boolean;
  close: () => void;
  options: () => void;
  settings: () => void;
  prefs: Options;
  reload: () => void;
  locked: boolean;
  visible: boolean;
  inReview: boolean;
};
export function acceptProposal(p: Project, prop: Proposal, act: Act) {
  const outstanding = p.conversation.outstanding || [];
  if (
    saved("board:" + p.id + ":" + p.run, null) &&
    !window.confirm(
      "你还有手动调整的分镜。此建议只参考已保存的版本，不会合入这些手调。仍然继续？",
    )
  )
    return;
  if (
    prop.action === "deliver" &&
    outstanding.length &&
    !window.confirm("还有未落实的要求，先导出当前版本并保留待办？")
  )
    return;
  if (
    prop.online &&
    !["render", "revise"].includes(prop.action) &&
    !window.confirm(
      prop.summary +
        "\n" +
        prop.changes.join("\n") +
        (prop.action === "understand"
          ? "\n分析可能发送需求、文档节选、缩略图和需要转成文字的音频。"
          : "") +
        "\n确认使用在线服务？",
    )
  )
    return;
  act("confirm", {
    id: prop.id,
    online: prop.online,
    ...(prop.action === "deliver" && outstanding.length
      ? { keepOutstanding: true }
      : {}),
  });
}

export function Conversation({
  p,
  act,
  notify,
  configured,
  close,
  options,
  settings,
  prefs,
  reload,
  locked,
  visible,
  inReview,
}: Props) {
  const key = "message:" + p.id;
  const local = p.mode === "local";
  const online = !local && !p.busy;
  const [text, write] = useState(() => saved(key, "")),
    [waiting, set] = useState(false);
  const [stamp, mark] = useState<number>(),
    [sent, show] = useState(""),
    [error, fail] = useState("");
  const list = useRef<HTMLDivElement>(null),
    input = useRef<HTMLTextAreaElement>(null);
  const { messages, proposals, outstanding = [] } = p.conversation;
  async function discard() {
    if (!window.confirm("放弃这些待处理要求？对话记录和已有版本都会保留。"))
      return;
    try {
      await api(p.id + "/chat", { discard: true, run: p.run });
      reload();
    } catch (e) {
      fail((e as Error).message);
    }
  }
  useEffect(() => {
    if (list.current) list.current.scrollTop = list.current.scrollHeight;
  }, [messages.length, proposals.length, waiting, visible, error]);
  useEffect(() => {
    mark(undefined);
  }, [p.run]);
  function change(t: string) {
    write(t);
    remember(key, t);
  }
  async function send() {
    const content = text.trim();
    if (!content || waiting || locked || p.archived) return;
    if (online && !configured) {
      settings();
      return;
    }
    if (
      online &&
      !window.confirm(
        "将本次要求、对话历史及素材摘要发送给你选择的 AI 服务商，对方可能按用量计费。确认发送？",
      )
    )
      return;
    set(true);
    fail("");
    show(content);
    change("");
    try {
      await api(p.id + "/chat", {
        run: p.run,
        text: content,
        online,
        mode: local ? "local" : "online",
        settings: prefs,
        expectedLimitCny: p.options?.limit_cny,
        at_s: stamp,
      });
      mark(undefined);
      reload();
    } catch (e) {
      const draft = saved(key, "");
      change(content + (draft ? "\n" + draft : ""));
      fail((e as Error).message);
    } finally {
      set(false);
      show("");
    }
  }
  function timestamp() {
    const player = document
      .querySelector<HTMLIFrameElement>("#review")
      ?.contentDocument?.querySelector<HTMLVideoElement>("#player");
    if (!player || !player.readyState) {
      notify("请先打开预览并播放到想修改的位置。");
      return;
    }
    player.pause();
    mark(Math.round(player.currentTime * 100) / 100);
    input.current?.focus();
  }
  const welcome = local
    ? "可以说“第 1 镜改成 3 秒”或“去掉配乐”。我会先列出能做的调整。"
    : "告诉我想改哪里，也可以在预览时标记具体位置。";
  return (
    <aside
      className={"assistant" + (visible ? " opened" : "")}
      aria-label="剪辑师"
      aria-hidden={!visible}
    >
      <header className="row between">
        <h3 className="row">
          <MessageCircle />
          剪辑师
        </h3>
        <button className="icon" aria-label="收起对话" onClick={close}>
          <X />
        </button>
      </header>
      <div className="thread" ref={list} aria-live="polite">
        {!messages.length && (
          <div className="greeting">
            <img src="/assets/mark.svg" alt="" />
            <h3>一起剪好这支视频</h3>
            <p className="muted">{welcome}</p>
          </div>
        )}
        {messages.map((m, i) => (
          <div key={i} className={"bubble " + m.role}>
            {m.at_s != null && <small>{timecode(m.at_s)} · </small>}
            {m.text}
          </div>
        ))}
        {waiting && (
          <>
            <div className="bubble user">{sent}</div>
            <p className="muted">{online ? "AI 正在思考…" : "正在整理…"}</p>
          </>
        )}

        {!!outstanding.length && (
          <details className="todo">
            <summary>待处理要求 · {outstanding.length}</summary>
            {outstanding.map((s, i) => (
              <p key={i}>{s}</p>
            ))}
            {!p.busy && !p.archived && (
              <button className="quietlink" onClick={discard}>
                放弃这些要求
              </button>
            )}
          </details>
        )}
        {p.missingImports?.length ? (
          <p className="notice">
            请先补齐或忽略未导入的文件。
            <button className="quietlink" onClick={close}>
              返回查看
            </button>
          </p>
        ) : null}
        {!waiting &&
          !p.archived &&
          !p.busy &&
          proposals.map((v) => (
            <div className="offer" key={v.id}>
              {v.action === "render" && !v.online && (
                <p>{v.changes.join("，")}</p>
              )}
              {v.online && (
                <details>
                  <summary>查看方案和 AI 服务费用</summary>
                  <p>{v.summary}</p>
                  <ul>
                    {v.changes.map((x, i) => (
                      <li key={i}>{x}</li>
                    ))}
                  </ul>
                </details>
              )}
              <button
                className={v === proposals[0] ? "btn primary" : "btn"}
                onClick={() => acceptProposal(p, v, act)}
                disabled={
                  locked ||
                  !!p.missingImports?.length ||
                  (v.online && !configured)
                }
              >
                {v.label}
              </button>
            </div>
          ))}
        {error && (
          <p className="notice" role="alert">
            {error}
          </p>
        )}
      </div>
      {!p.archived && (
        <footer>
          {!configured && online && (
            <button className="quietlink" onClick={settings}>
              设置 MiniMax 密钥
            </button>
          )}
          {stamp != null && (
            <button className="btn" onClick={() => mark(undefined)}>
              {timecode(stamp)} <X />
            </button>
          )}
          <div className="say">
            <textarea
              rows={3}
              ref={input}
              value={text}
              onChange={(e) => change(e.target.value)}
              onKeyDown={(e) => enter(e, send)}
              maxLength={12000}
              aria-label="给剪辑师留言"
              placeholder={
                p.busy
                  ? "可以先记下接下来想改的地方…"
                  : "告诉我想做什么，或哪里需要调整…"
              }
            />
            <div className="row">
              {online && (
                <button
                  className="icon"
                  onClick={options}
                  aria-label="剪辑选项"
                  title="剪辑选项"
                >
                  <SlidersHorizontal />
                </button>
              )}
              {inReview && (
                <button
                  className="icon"
                  title="附上播放时间"
                  aria-label="附上播放时间"
                  onClick={timestamp}
                >
                  <Clock3 />
                </button>
              )}
              <button
                className="send"
                aria-label="发送"
                disabled={!text.trim() || waiting || locked}
                onClick={send}
              >
                <ArrowUp />
              </button>
            </div>
          </div>
          {((online && configured) || p.busy) && (
            <p className="muted">
              {p.busy
                ? "留言会保留，完成后再确认修改"
                : "发送前会请你确认，AI 服务商按用量计费"}
            </p>
          )}
        </footer>
      )}
    </aside>
  );
}
