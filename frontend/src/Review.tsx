import { useEffect, useRef, useState } from "react";
import {
  ArrowDownToLine,
  ChevronDown,
  ExternalLink,
  FolderOpen,
  MonitorPlay,
} from "lucide-react";
import type { Project, Act } from "./types";
import { EditorDecision } from "./Decisions";
import { api, base, saved, remember } from "./api";
import { downloadName, Modal, type Notify } from "./ui";
type Props = { p: Project; act: Act; notify: Notify };
export function RewriteForm({ p, act }: Pick<Props, "p" | "act">) {
  const key = "notes:" + p.id + ":" + p.run;
  const original = p.creativeNote || "";
  const [notes, set] = useState(() => saved(key, original));
  const [editing, edit] = useState(notes !== original);
  const field = useRef<HTMLTextAreaElement>(null);
  const changed = editing && notes.trim() !== original.trim();
  const tooLong = changed && notes.trim().length > 4000;
  if (p.mode !== "online" || !p.plan) return null;
  return (
    <div className="stack rewriteForm">
      <p>
        {editing
          ? "AI 会按下面的要求重新编排镜头。"
          : "AI 会按原来的要求，重排镜头和节奏。"}
        {!!p.conversation?.outstanding?.length &&
          "也会考虑你在对话里补充的要求。"}
      </p>
      {editing && (
        <textarea
          ref={field}
          rows={4}
          aria-label="本版剪辑要求"
          placeholder="写下你想保留和改变的地方…"
          maxLength={4000}
          value={notes}
          onChange={(e) => {
            set(e.target.value);
            remember(key, e.target.value === original ? null : e.target.value);
          }}
        />
      )}
      {tooLong && (
        <small role="alert">修改后的要求请控制在 4000 字以内。</small>
      )}
      <p className="muted">
        原稿会保留在「历史版本」。<span>模型服务商按用量计费。</span>
      </p>
      <div className="row between wrap">
        <button
          className="quietlink"
          aria-expanded={editing}
          onClick={() => {
            edit(!editing);
            if (!editing) requestAnimationFrame(() => field.current?.focus());
          }}
        >
          {editing ? "沿用原要求" : "修改要求"}
        </button>
        <button
          className="btn primary"
          disabled={editing && (!notes.trim() || tooLong)}
          onClick={() =>
            act(
              "replan",
              changed ? { notes: notes.trim() } : { automatic: true },
            )
          }
        >
          重写并另存分镜
        </button>
      </div>
    </div>
  );
}
export function ProductionNotice({
  p,
  act,
  fix,
  locked,
  onBoard,
}: Pick<Props, "p" | "act"> & {
  fix?: () => void;
  locked?: boolean;
  onBoard?: boolean;
}) {
  const [open, show] = useState(false);
  const issue = p.productionIssue;
  if (!issue) return null;
  if (issue.question)
    return (
      <EditorDecision
        key={p.run}
        p={p}
        act={act}
        questions={[issue.question]}
        locked={locked}
      />
    );
  const offer =
    !p.conversation?.outstanding?.length &&
    issue.adapt?.budget === p.options?.limit_cny
      ? issue.adapt
      : undefined;
  const close = () => show(false);
  return (
    <div className="productionNotice">
      <div role="status">
        <strong>{issue.title}</strong>
        <p>{issue.message}</p>
      </div>
      <div className="row">
        {fix && (
          <button className="quietlink" disabled={locked} onClick={fix}>
            {!onBoard
              ? "调整分镜"
              : issue.code === "illustration"
                ? "查看镜头"
                : "补入画面"}
          </button>
        )}
        {offer && (
          <button
            className="btn primary"
            disabled={locked}
            aria-haspopup="dialog"
            onClick={() => show(true)}
          >
            改用 AI 演绎
          </button>
        )}
      </div>
      {offer && open && (
        <Modal title="改用 AI 演绎？" className="adaptSheet" close={close}>
          <div className="stack">
            <p>
              保留你的想法，重新编排约 {offer.seconds} 秒的短片。用 AI
              视频串起同一场景里的动作，配上合成音效，不加旁白和配乐。
            </p>
            <p className="muted">
              这一步只写分镜，由模型服务商按用量计费。画面生成前会请你确认估价。原版保留在历史版本里。
            </p>
            <div className="row">
              <button className="btn" onClick={close}>
                取消
              </button>
              <button
                className="btn primary"
                onClick={() => {
                  close();
                  act("replan", {
                    automatic: true,
                    adaptToGenerated: true,
                    adaptOffer: offer,
                  });
                }}
              >
                另存新分镜
              </button>
            </div>
          </div>
        </Modal>
      )}
    </div>
  );
}
export function Review({
  p,
  act,
  notify,
  board,
}: Props & { board: () => void }) {
  const frame = useRef<HTMLIFrameElement>(null),
    online = p.mode === "online",
    status = p.review?.status;
  const qc: Record<string, string> = {
    pass: "通过",
    warn: "有提醒",
    fail: "未通过",
  };
  const review: Record<string, string> = {
    done: "完成",
    budget_exhausted: "已达轮次或预算上限",
    llm_error: "模型连接失败",
    skipped: "未执行",
    needs_review: "待复核",
  };
  const incomplete = online && status !== "done",
    pending = p.openQuestions || 0;
  const blocked = !!(
    p.qcStatus === "fail" ||
    p.productionIssue ||
    pending ||
    (incomplete && status) ||
    p.gaps?.length ||
    p.plan?.unvoiced?.length
  );
  const attention = blocked || incomplete || p.qcStatus === "fail";
  const url = base(p) + "m3/index.html" + (online ? "" : "?local=1");
  function questions() {
    const tab =
      frame.current?.contentDocument?.querySelector<HTMLButtonElement>(
        "[data-panel=questions]",
      );
    if (!tab) {
      notify("审片页正在加载，请稍后再试。");
      return;
    }
    tab.click();
    tab.focus();
  }
  function proceed() {
    const text =
      "继续审阅当前版本，核对画面、字幕和技术提示。保留已确认的决定，有需要取舍的地方请提问。";
    act("revise", { feedback: { comments: [{ text }] } });
  }
  useEffect(() => {
    function feedback(e: MessageEvent) {
      if (
        e.origin !== location.origin ||
        !frame.current ||
        e.source !== frame.current.contentWindow ||
        e.data?.type !== "va-feedback"
      )
        return;
      if (!online) {
        notify("可以返回分镜调整，也可以先保存意见。");
        return;
      }
      if (p.productionIssue) {
        notify(p.productionIssue.message);
        return;
      }
      act("revise", { feedback: e.data.feedback });
    }
    window.addEventListener("message", feedback);
    return () => window.removeEventListener("message", feedback);
  }, [online, p, notify, act]);
  return (
    <div className="stack screening">
      <ProductionNotice p={p} act={act} fix={board} />
      {!p.productionIssue && !!p.reviewQuestions?.length && (
        <EditorDecision
          key={p.run}
          p={p}
          act={act}
          questions={p.reviewQuestions}
        />
      )}
      {p.productionIssue ? (
        <video
          className="unfinishedPreview"
          poster={"/api/" + p.id + "/cover"}
          src={base(p) + "m3/animatic.mp4"}
          controls
          playsInline
          preload="metadata"
          aria-label="未通过检查的预览"
        />
      ) : (
        <iframe id="review" title="成片审阅" ref={frame} src={url} />
      )}
      <div className="row wrap between">
        <div className="row">
          {!p.productionIssue && (
            <button className="btn" onClick={board}>
              调整分镜
            </button>
          )}
          <a
            className="icon"
            title="独立审片"
            aria-label="独立审片"
            href={url}
            target="_blank"
            rel="noreferrer"
          >
            <ExternalLink />
          </a>
        </div>
        <div className="row wrap">
          {(attention || p.error) && (
            <button
              className="btn"
              onClick={() => act("deliver", { draft: true })}
            >
              另存为待复核草稿
            </button>
          )}
          {p.productionIssue || p.reviewQuestions?.length ? null : pending >
            0 ? (
            <button className="btn primary" onClick={questions}>
              处理待确认问题
            </button>
          ) : (
            incomplete && (
              <button className="btn primary" onClick={proceed}>
                继续审片
              </button>
            )
          )}
          {!blocked && (
            <button
              className={"btn" + (attention ? "" : " primary")}
              onClick={() => act("deliver")}
            >
              <ArrowDownToLine />
              导出交付包
            </button>
          )}
        </div>
      </div>
      <details className="reviewRecord">
        <summary>
          {attention
            ? "查看待复核原因"
            : p.qcStatus === "warn"
              ? "查看检查提醒"
              : "查看检查结果"}
        </summary>
        <div className={"row wrap checks" + (attention ? " attention" : "")}>
          <span>预览质检 · {qc[p.qcStatus || ""] || "尚未检查"}</span>
          {online && (
            <span>自动审片 · {review[status || ""] || "尚未完成"}</span>
          )}
          {pending > 0 && <span>待确认 · {pending} 项</span>}
        </div>
      </details>
      {p.review?.summary && (
        <details className="panel rewrite">
          <summary>
            {attention ? "为什么还需要复核？" : "查看审片意见"} <ChevronDown />
          </summary>
          <div className="stack">
            <p className="muted">{p.review.summary}</p>
          </div>
        </details>
      )}

      {online && p.plan && (
        <details className="panel rewrite">
          <summary>
            重写分镜 <ChevronDown />
          </summary>
          <RewriteForm p={p} act={act} />
        </details>
      )}
    </div>
  );
}

const checks: Record<string, string> = {
  visual_gaps: "有画面还需要补齐",
  missing_voice: "旁白尚未完成",
  open_review_questions: "还有审片问题待回答",
  review_incomplete: "自动审片尚未通过，请回到预览查看意见",
  source_audio_mismatch: "请核对同期声和画面是否一致",
  qc_failed: "成片未通过技术检查",
  loudness_unverified: "无法确认音量是否合适",
  frame_count_drift: "成片帧数异常",
  frame_rate_drift: "成片帧率异常",
  media_format: "输出格式需要检查",
};
type Manifest = {
  status: string;
  media: { duration_s: number; width: number; height: number; frames: number };
  reasons: string[];
  qc_status: string;
};
export function Delivery({
  p,
  notify,
  review,
}: {
  p: Project;
  notify: Notify;
  review: () => void;
}) {
  const [v, select] = useState(p.export || p.exports.at(-1)!),
    [m, read] = useState<Manifest>();
  const folder = "/p/" + p.id + "/exports/" + v;
  useEffect(() => {
    const ctrl = new AbortController();
    read(undefined);
    fetch(folder + "/manifest.json", { signal: ctrl.signal })
      .then((r) => r.json())
      .then(read)
      .catch(() => {
        if (!ctrl.signal.aborted) notify("无法读取交付清单。");
      });
    return () => ctrl.abort();
  }, [folder, notify]);
  const name = (ext: string) => downloadName(p.name, v, ext);
  return (
    <div className="stack delivery">
      <div className="row between">
        <h2>
          {m?.status === "ready" ? "成片已保存" : m ? "待复核草稿" : "你的成片"}
        </h2>
        {p.exports.length > 1 && (
          <select
            aria-label="导出记录"
            value={v}
            onChange={(e) => select(e.target.value)}
          >
            {p.exports.map((id) => (
              <option value={id} key={id}>
                第 {Number(id)} 次导出
              </option>
            ))}
          </select>
        )}
      </div>
      <video
        src={folder + "/film.mp4"}
        controls
        playsInline
        preload="metadata"
      />
      {m && (
        <>
          {m.status !== "ready" && (
            <p className="notice">
              {m.reasons
                ?.map((k) => checks[k] || "请查看交付清单")
                .join(" / ") || "请复核画面和声音后再发布。"}
            </p>
          )}
        </>
      )}
      <div className="row wrap">
        <a
          className="btn primary"
          href={folder + "/film.mp4"}
          download={name(".mp4")}
        >
          <ArrowDownToLine />
          保存成片
        </a>
        <button
          className="btn"
          onClick={() =>
            api(p.id + "/reveal", { kind: "exports", version: v }).catch((e) =>
              notify(e.message),
            )
          }
        >
          <FolderOpen />
          打开文件夹
        </button>
        <button className="btn plain" onClick={review}>
          <MonitorPlay />
          回到预览
        </button>
      </div>
      <details className="extras">
        <summary>工程、字幕与技术信息</summary>
        {m && (
          <>
            {" "}
            <p className="muted">
              {m.media.width} × {m.media.height}　·　{m.media.duration_s}{" "}
              秒　·　
              {m.media.frames} 帧　·　H.264 / AAC　·　技术检查{" "}
              {{ pass: "通过", warn: "有提醒", fail: "未通过" }[m.qc_status] ||
                m.qc_status}
            </p>
          </>
        )}
        <div className="row wrap">
          <a className="btn" href={folder + ".zip"} download={name(".zip")}>
            完整工程 ZIP
          </a>
          {[
            ["captions.srt", "字幕"],
            ["credits.txt", "素材署名"],
            ["qc.json", "质检记录"],
            ["manifest.json", "交付清单"],
          ].map(([file, label]) => (
            <a
              className="quietlink"
              key={file}
              download={name("-" + file)}
              href={folder + "/" + file}
            >
              {label} ↘
            </a>
          ))}
        </div>
      </details>
    </div>
  );
}
