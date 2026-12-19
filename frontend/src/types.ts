export type Stage =
  "import" | "direction" | "script" | "board" | "review" | "deliver";
export type Mode = "local" | "online";
export type MediaKind = "audio" | "image" | "video" | "doc";
export type Material = { name: string; bytes: number; kind: MediaKind };
export type Card = {
  id: string;
  name: string;
  kind: MediaKind;
  thumb: boolean;
  seconds?: number | null;
};
export interface Shot {
  id: string;
  art_error?: string;
  copy_of?: string;
  est_sec: number;
  caption?: string;
  narration?: string;
  beat?: string;
  viewer_task?: string;
  reason?: string;
  transition?: string;
  transition_reason?: string;
  visual: {
    type: string;
    asset?: string;
    in?: number;
    out?: number;
    template?: string;
    params?: { items?: unknown[]; [key: string]: unknown };
    text?: string;
    headline?: string;
    quote?: string;
    theme?: string;
    kicker?: string;
    translation?: string;
    focus?: string;
    layout?: string;
    art_asset?: string;
    prompt?: string;
    [key: string]: unknown;
  };
  camera?: { motion?: string; focus?: number[]; zoom?: number };
  sound?: { music?: string; ambience?: string };
}
export type Plan = {
  title: string;
  lines: Shot[];
  art_studies?: {
    shots: string[];
    status: string;
    still?: string;
    candidate?: string;
    passes: { stage: string; observed?: string; fix?: string }[];
  }[];
  frame_size?: number[];
  music?: { enabled?: boolean };
  issues?: {
    line?: string | null;
    from?: string;
    code?: string;
    detail: string;
  }[];
  unvoiced?: unknown[];
  story?: {
    opening?: string;
    promise?: string;
    beats?: {
      beat: string;
      narration?: string;
      discovery?: string;
      material?: string;
      turn?: string;
    }[];
    payoff?: string;
    sound_motif?: string;
  };
  skills_used?: { shared?: string[]; director?: string[] };
};
export type ChatMessage = {
  role: "user" | "assistant";
  text: string;
  stage: Stage;
  time: number;
  run: string;
  at_s?: number;
};
export type Proposal = {
  id: string;
  action: string;
  label: string;
  summary: string;
  changes: string[];
  online: boolean;
  stage: Stage;
  run: string;
};
export type Conversation = {
  messages: ChatMessage[];
  brief: string;
  proposals: Proposal[];
  pending: boolean;
  outstanding?: string[];
};
export type Summary = {
  archived?: boolean;
  hasCover?: boolean;
  id: string;
  name: string;
  mode: Mode | "";
  stage: Stage;
  run: string;
  time: number;
  busy: string;
  error?: string;
  export?: string;
  delivery?: string;
};
export type Options = { limit_cny: number; voice: boolean; asr: boolean };
export type QuickCutOptions = {
  original: boolean;
  aspect: string;
  music: string;
  music_file?: string;
  title: string;
  still_seconds: number;
};
export type VisualEstimate = {
  target?: number;
  amount: number;
  videos: number;
  seconds: number;
  images: number;
  searches: number;
};
export type EditorQuestion = {
  id?: string;
  question: string;
  why: string;
  options: string[];
};
export type Activity = {
  question?: string;
  elapsed: number;
  waiting: boolean;
  steps: { code: string; at: number; done: number; total: number }[];
};
export type Project = Summary & {
  activity?: Activity;
  missingImports?: string[];
  suggestion?: {
    name: string;
    logline: string;
    duration_s?: number;
    answers: Record<string, unknown> | null;
  } | null;
  conversation: Conversation;
  options?: Options;
  needsBudgetReview?: boolean;
  files: Material[];
  cards: Card[];
  versions: string[];
  boards: string[];
  exports: string[];
  progress?: string;
  hasReport: boolean;
  hasPreview: boolean;
  plan?: Plan | null;
  creativeNote?: string;
  openQuestions: number;
  review?: { status: string; summary?: string };
  revision?: boolean;
  qcStatus?: string;
  reviewQuestions?: EditorQuestion[];
  estimate?: VisualEstimate;
  productionIssue?: {
    question?: EditorQuestion;
    code:
      | "decision"
      | "budget"
      | "recording"
      | "footage"
      | "illustration"
      | "motion"
      | "sound";
    title: string;
    message: string;
    shots?: string[];
    adapt?: { seconds: number; budget: number };
  };
  repairedShots?: string[];
  redrawableShots?: string[];
  redrawFailed?: boolean;
  gaps: { id: string; needed_seconds?: number }[];
  warnings: string[];
};
export type Library = {
  projects: Summary[];
  unavailableCount?: number;
  configured: boolean;
  root: string;
  examples: string[];
};
export type Settings = Options & {
  provider: "minimax" | "compatible";
  region: "cn" | "global";
  base_url: string;
  model: string;
  fast_model: string;
  voice_id: string;
  has_api_key: boolean;
  has_minimax_key: boolean;
  configured: boolean;
  source: "saved" | "session" | "environment" | "none";
  warning: string;
};
export type Feedback = Record<string, unknown>;
export type Act = (action: string, extra?: Record<string, unknown>) => void;
