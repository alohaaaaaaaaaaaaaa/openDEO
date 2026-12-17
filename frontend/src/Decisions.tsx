import { Check } from "lucide-react";
import { useState } from "react";
import { Modal } from "./ui";
import type { Act, Project, EditorQuestion, VisualEstimate } from "./types";
import { saved, remember } from "./api";

export function EditorDecision({
  p,
  act,
  questions,
  locked,
}: {
  p: Project;
  act: Act;
  questions: EditorQuestion[];
  locked?: boolean;
}) {
  const [index, select] = useState<number>();
  const key = "decisions:" + p.id + ":" + p.run;
  const [answers, setAnswers] = useState<Record<string, string>>(() =>
    saved(key, {}),
  );
  const item = questions[index ?? 0];
  const review = !!item.id;
  const id = item.id || item.question;
  const answer = answers[id] || "";
  const [writing, write] = useState(false);
  const custom =
    !item.options.length ||
    writing ||
    (!!answer && !item.options.includes(answer));
  const change = (value: string) => {
    const next = { ...answers, [id]: value };
    setAnswers(next);
    remember(key, next);
  };
  function show(i?: number) {
    write(false);
    select(i);
  }
  const last = index === questions.length - 1;
  function submit() {
    if (!answer.trim()) return;
    if (!last) return show((index ?? 0) + 1);
    show();
    if (review) {
      act("revise", {
        feedback: {
          answers: Object.fromEntries(
            questions.map((q) => [q.id!, { free_text: answers[q.id!].trim() }]),
          ),
        },
      });
    } else {
      act("replan", {
        automatic: true,
        storyQuestion: item.question,
        storyAnswer: answer.trim(),
      });
    }
  }
  return (
    <>
      <div className="productionNotice">
        <div role="status">
          <strong>{questions[0].question}</strong>
          <p>
            {questions.length > 1
              ? "剪辑师有 " + questions.length + " 个问题想请你决定。"
              : questions[0].why}
          </p>
        </div>
        <button
          className="btn primary"
          disabled={locked}
          aria-haspopup="dialog"
          onClick={() => show(0)}
        >
          回答剪辑师
        </button>
      </div>
      {index !== undefined && (
        <Modal
          title={
            questions.length > 1
              ? "剪辑师想确认 · " + (index + 1) + "/" + questions.length
              : "剪辑师想确认"
          }
          close={() => show()}
          className="decisionSheet"
        >
          <div className="stack">
            <div>
              <strong>{item.question}</strong>
              {item.why && <p className="muted">{item.why}</p>}
            </div>
            <div className="decisionChoices">
              {item.options.map((label, i) => (
                <button
                  key={i}
                  aria-pressed={!custom && answer === label}
                  onClick={() => {
                    write(false);
                    change(label);
                  }}
                >
                  {label}
                  {!custom && answer === label && (
                    <Check size={17} aria-hidden="true" />
                  )}
                </button>
              ))}
              {custom ? (
                <textarea
                  aria-label="我的回答"
                  placeholder="说说你的想法…"
                  autoFocus
                  maxLength={1000}
                  rows={3}
                  value={answer}
                  onChange={(e) => change(e.target.value)}
                />
              ) : (
                <button
                  className="quietlink"
                  onClick={() => {
                    write(true);
                    change("");
                  }}
                >
                  自己写
                </button>
              )}
            </div>
            {last && (
              <small className="muted">
                {review
                  ? "返修前会请你确认 AI 画面预算。"
                  : "只更新分镜，模型服务商按用量计费。确认后才会制作画面。"}
              </small>
            )}
            <div className="row between">
              <button
                className="quietlink"
                onClick={() => show(index > 0 ? index - 1 : undefined)}
              >
                {index > 0 ? "上一个" : "稍后回答"}
              </button>
              <button
                className="btn primary"
                disabled={!answer.trim()}
                onClick={submit}
              >
                {last ? (review ? "查看返修方案" : "另存新分镜") : "下一个"}
              </button>
            </div>
          </div>
        </Modal>
      )}
    </>
  );
}

export type Quote = {
  run: string;
  action: string;
  extra: Record<string, unknown>;
  revise: boolean;
  enabled: boolean;
  estimate: VisualEstimate;
};
export function CostApproval({
  quote,
  close,
  accept,
  adjust,
}: {
  quote: Quote;
  close: () => void;
  accept: (amount: number) => void;
  adjust: (amount: number) => void;
}) {
  const { estimate: e, revise, enabled } = quote;
  const [amount, update] = useState(
    String(enabled && !revise ? Math.min(e.target ?? e.amount, e.amount) : 0),
  );
  const valid = /^\d+(?:\.\d{1,2})?$/.test(amount) && Number(amount) <= 1e9;
  const lower = valid && !revise && Number(amount) < e.amount;
  const costs = [
    e.videos && e.videos + " 段视频，按 " + e.seconds + " 秒计",
    e.images && e.images + " 张图片",
  ]
    .filter(Boolean)
    .join(" · ");
  return (
    <Modal
      title={revise ? "确认返修" : "制作预览"}
      close={close}
      className="costSheet"
    >
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault();
          if (valid) (lower ? adjust : accept)(Number(amount));
        }}
      >
        <div className="costFigure">
          <small>{revise ? "这次返修" : "MiniMax 画面生成估价"}</small>
          <strong>
            {revise ? "先沿用现有画面" : "约 ¥" + e.amount.toFixed(2)}
          </strong>
          <span>
            {revise
              ? "返修需要另生成多少画面，要审片后才能确定。"
              : costs || "这版分镜未安排 MiniMax 生成画面。"}
          </span>
        </div>
        {enabled && (
          <label className="costEntry">
            本次画面预算（元）
            <input
              type="number"
              aria-label="这次画面预算（元）"
              step="0.01"
              min="0"
              max="1000000000"
              inputMode="decimal"
              required
              value={amount}
              onChange={(event) => update(event.target.value)}
            />
          </label>
        )}
        <div className="costCopy">
          {lower ? (
            <p>
              {e.target === Number(amount)
                ? "新分镜的估价仍高于你的预算。"
                : "这个金额不够制作当前分镜。"}
              可以按 {amount} 元重新安排镜头，原版会保留。
            </p>
          ) : (
            <p>
              {!enabled
                ? "已关闭画面生成。"
                : revise
                  ? "默认沿用现有画面。如需补充，请填写预算。"
                  : e.searches
                    ? "这版还要查找素材。找不到时，剪辑师只能在剩余预算内生成画面。"
                    : "制作和审片共用这笔预算。填 0 可关闭画面生成。"}
            </p>
          )}
          <p>
            {lower
              ? "这一步只写分镜，由模型服务商按用量计费。"
              : "openDEO 免费开源。确认后将联网制作，画面按估价控制用量，以 MiniMax 账单为准。模型和配音由服务商另计。"}
          </p>
        </div>
        <div className="row between">
          <button type="button" className="quietlink" onClick={close}>
            取消
          </button>
          <button type="submit" className="btn primary" disabled={!valid}>
            {lower ? "按此金额重排分镜" : revise ? "确认返修" : "确认制作"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
