export type MessageRole = "user" | "assistant";

export type MessageRecord = {
  id: string;
  role: MessageRole;
  content: string;
  plots: PlotRecord[];
};

export type SessionSummary = {
  sessionId: string;
  title: string;
  preview: string;
  busy: boolean;
  pinned: boolean;
  canRetryFailedStep: boolean;
  createdAt: string;
  updatedAt: string;
  messageCount: number;
};

export type ArtifactRecord = {
  artifactId: string;
  label: string;
  kind: string;
  filename: string;
  source: string;
  sizeBytes: number;
  downloadUrl: string;
};

export type PlotRecord = {
  title: string;
  tool: string;
  plotlyJson: Record<string, unknown>;
};

export type UploadedInputRecord = {
  filename: string;
  originalFilename: string;
  sizeBytes: number;
  uploadedAt: string;
};

export type PendingUploadRecord = {
  id: string;
  filename: string;
  originalFilename: string;
  sizeBytes: number;
  status: "queued" | "uploading" | "failed";
  errorMessage?: string;
};

export type PromptTemplateRecord = {
  id: string;
  label: string;
  prompt: string;
};

export type TimelineEventRecord = {
  id: string;
  node: string;
  message: string;
  eventType: string;
  timestamp: string;
};

export type LivePhaseRecord = {
  id: string;
  kind: string;
  text: string;
};

export type ChatResultRecord = {
  finalAnswer: string;
  plots: PlotRecord[];
  artifacts: ArtifactRecord[];
  timelineCount: number;
  provenance: ResultProvenanceRecord | null;
};

export type ResultProvenanceRecord = {
  decision: string;
  decisionReason: string;
  diagnostics: string[];
  catalogReasoning: string;
  requestedSemantic: string;
  requestedScope: Record<string, unknown>;
  routeMode: string;
  routeOverride: string;
  routeConfidence: string;
  routeReasoning: string;
  selectedTables: Array<{
    tableId: string;
    path: string;
    source: string;
    score: number;
    reason: string;
    semanticDescription: string;
    columns: string[];
  }>;
  interpretationToolName: string;
  interpretationTools: Array<{
    name: string;
    parameters: Record<string, unknown>;
  }>;
  interpretationParameters: Record<string, unknown>;
};

export type AppState = {
  session: {
    sessionId: string;
    sessionSummaries: SessionSummary[];
    searchQuery: string;
    title: string;
    bootstrapping: boolean;
    uploadedInputs: UploadedInputRecord[];
    pendingUploads: PendingUploadRecord[];
  };
  chat: {
    messages: MessageRecord[];
    draft: string;
    promptTemplates: PromptTemplateRecord[];
    pendingQuestion: string;
    liveAnswer: string;
    livePhases: LivePhaseRecord[];
    streamingReasoning: string;
    liveCode: string;
    liveLogs: string;
    liveArtifacts: string[];
    liveWorkTab: "reasoning" | "code" | "logs";
  };
  run: {
    isLoading: boolean;
    stopRequested: boolean;
    statusText: string;
    socketConnected: boolean;
    timeline: TimelineEventRecord[];
  };
  voice: {
    enabled: boolean;
    supported: boolean;
    isRecording: boolean;
  };
  config: {
    openaiApiKeyConfigured: boolean;
    openaiApiKeyHint: string;
    envPath: string;
    isSaving: boolean;
    sandboxWarmupStatus: "pending" | "warming" | "ready" | "failed" | "disabled";
    sandboxWarmupMessage: string;
  };
  results: {
    lastResult: ChatResultRecord | null;
  };
  ui: {
    errorMessage: string;
  };
};
