export type ApiConversationMessage = {
  role: "user" | "assistant";
  content: string;
  plots?: Array<Record<string, unknown>>;
  plot_json?: Record<string, unknown>;
};

export type ApiArtifactItem = {
  artifact_id: string;
  label: string;
  kind: string;
  filename: string;
  source: string;
  size_bytes: number;
  download_url: string;
};

export type ApiTimelineEvent = {
  timestamp: string;
  node: string;
  message: string;
  event_type: string;
};

export type ApiChatResult = {
  final_answer: string;
  answer_plots: Array<Record<string, unknown>>;
  conversation_history: ApiConversationMessage[];
  artifacts: ApiArtifactItem[];
  timeline: ApiTimelineEvent[];
  provenance: Record<string, unknown>;
};

export type ApiSessionSnapshot = {
  session_id: string;
  busy: boolean;
  created_at: string;
  updated_at: string;
  title: string;
  pinned: boolean;
  can_retry_failed_step: boolean;
  uploaded_inputs: ApiUploadedInputItem[];
  conversation_history: ApiConversationMessage[];
  last_result: ApiChatResult | null;
};

export type ApiSessionListItem = {
  session_id: string;
  busy: boolean;
  created_at: string;
  title: string;
  preview: string;
  pinned: boolean;
  can_retry_failed_step: boolean;
  updated_at: string;
  message_count: number;
};

export type ApiStopResponse = {
  status: "idle" | "stopping";
  session_id: string;
};

export type ApiDeleteSessionResponse = {
  status: "deleted";
  session_id: string;
};

export type ApiAppConfigStatus = {
  openai_api_key_configured: boolean;
  openai_api_key_hint: string;
  env_path: string;
  sandbox_warmup_status: ApiSandboxWarmupStatus["status"];
  sandbox_warmup_message: string;
};

export type ApiSandboxWarmupStatus = {
  status: "pending" | "warming" | "ready" | "failed" | "disabled";
  message: string;
  updated_at: string;
};

export type PromptTemplatePayload = {
  id: string;
  label: string;
  prompt: string;
};

export type ApiUploadedInputItem = {
  path: string;
  filename: string;
  original_filename: string;
  size_bytes: number;
  media_type: string;
  uploaded_at: string;
};

export type SocketSessionPayload = {
  type: "session";
  session: ApiSessionSnapshot;
};

export type SocketStatusPayload = {
  type: "status";
  session_id: string;
  node: string;
  message: string;
  timestamp: string;
};

export type SocketReasoningPayload = {
  type: "reasoning_delta";
  session_id: string;
  node: string;
  item_id?: string;
  delta: string;
  timestamp: string;
};

export type SocketAnswerDeltaPayload = {
  type: "answer_delta";
  session_id: string;
  node: string;
  item_id?: string;
  delta: string;
  timestamp: string;
};

export type SocketLogsPayload = {
  type: "logs";
  session_id: string;
  node: string;
  item_id?: string;
  content: string;
  timestamp: string;
};

export type SocketCodeDeltaPayload = {
  type: "code_delta";
  session_id: string;
  node: string;
  item_id?: string;
  delta: string;
  timestamp: string;
};

export type SocketArtifactPayload = {
  type: "artifact";
  session_id: string;
  node: string;
  image_url?: string;
  timestamp: string;
};

export type SocketPhasePayload = {
  type: "phase";
  session_id: string;
  node: string;
  message: string;
  timestamp: string;
};

export type SocketResultPayload = {
  type: "result";
  session_id: string;
  result: ApiChatResult;
};

export type SocketErrorPayload = {
  type: "error";
  session_id: string;
  message: string;
};

export type SocketPayload =
  | SocketSessionPayload
  | SocketStatusPayload
  | SocketReasoningPayload
  | SocketAnswerDeltaPayload
  | SocketLogsPayload
  | SocketCodeDeltaPayload
  | SocketArtifactPayload
  | SocketPhasePayload
  | SocketResultPayload
  | SocketErrorPayload;
