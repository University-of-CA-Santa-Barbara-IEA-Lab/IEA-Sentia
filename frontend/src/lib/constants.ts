import type {
  AppState,
  ChatResultRecord,
  MessageRecord,
  PlotRecord,
  ResultProvenanceRecord,
  SessionSummary,
  TimelineEventRecord,
  UploadedInputRecord,
} from "../types/models";
import type {
  ApiChatResult,
  ApiSessionListItem,
  ApiSessionSnapshot,
  ApiTimelineEvent,
  ApiUploadedInputItem,
} from "../types/api";

export const STORAGE_KEY = "analytics-agent-session-id";
export const VOICE_MODE_KEY = "analytics-agent-voice-mode";
export const DEFAULT_PROMPT_TEMPLATES = [
  {
    "id": "daily_trend_tp",
    "label": "Daily yield",
    "prompt": "Plot daily FT1 yield by test program using pass_count divided by tested_count."
  },
  {
    "id": "retest_rate",
    "label": "Retest rate",
    "prompt": "Which WS1 test program had the highest overall retest rate? Use total retested units divided by total tested units."
  },
  {
    "id": "pareto_softbins",
    "label": "Softbin Pareto",
    "prompt": "Compare the most common failing softbins for RMA and non-RMA SLT1 lots. Exclude Passed."
  }
];

export const DEFAULT_APP_STATE: AppState = {
  session: {
    sessionId: "",
    sessionSummaries: [],
    searchQuery: "",
    title: "Loading session...",
    bootstrapping: true,
    uploadedInputs: [],
    pendingUploads: [],
  },
  chat: {
    messages: [],
    draft: "",
    promptTemplates: DEFAULT_PROMPT_TEMPLATES.map((template) => ({ ...template })),
    pendingQuestion: "",
    liveAnswer: "",
    livePhases: [],
    streamingReasoning: "",
    liveCode: "",
    liveLogs: "",
    liveArtifacts: [],
    liveWorkTab: "reasoning",
  },
  run: {
    isLoading: false,
    stopRequested: false,
    statusText: "",
    socketConnected: false,
    timeline: [],
  },
  voice: {
    enabled: false,
    supported: false,
    isRecording: false,
  },
  config: {
    openaiApiKeyConfigured: false,
    openaiApiKeyHint: "",
    envPath: "",
    isSaving: false,
    sandboxWarmupStatus: "pending",
    sandboxWarmupMessage: "",
  },
  results: {
    lastResult: null,
  },
  ui: {
    errorMessage: "",
  },
};

export function mapSessionListItem(item: ApiSessionListItem): SessionSummary {
  return {
    sessionId: item.session_id,
    title: item.title || "New chat",
    preview: item.preview || "No messages yet.",
    busy: Boolean(item.busy),
    pinned: Boolean(item.pinned),
    canRetryFailedStep: Boolean(item.can_retry_failed_step),
    createdAt: item.created_at || "",
    updatedAt: item.updated_at || "",
    messageCount: Number(item.message_count || 0),
  };
}

export function formatRelativeTime(value: string) {
  if (!value) {
    return "";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "";
  }
  const seconds = Math.floor((Date.now() - date.getTime()) / 1000);
  if (seconds < 60) {
    return "just now";
  }
  if (seconds < 3600) {
    return `${Math.floor(seconds / 60)}m ago`;
  }
  if (seconds < 86400) {
    return `${Math.floor(seconds / 3600)}h ago`;
  }
  return date.toLocaleDateString([], { month: "short", day: "numeric" });
}

export function formatTimestamp(value: string) {
  if (!value) {
    return "";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "";
  }
  return date.toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function mapConversationHistory(
  history: ApiSessionSnapshot["conversation_history"] | ApiChatResult["conversation_history"]
): MessageRecord[] {
  return (history || []).map((message, index) => ({
    id: `${message.role}-${index}-${String(message.content || "").slice(0, 24)}`,
    role: message.role,
    content: message.content || "",
    plots: mapPlotRecords(message.plots, message.plot_json),
  }));
}

function mapPlotRecords(
  plots: Array<Record<string, unknown>> | null | undefined,
  fallbackPlotlyJson?: Record<string, unknown> | null
): PlotRecord[] {
  const mappedPlots = Array.isArray(plots)
    ? plots
        .map((plot) => ({
          title: String(plot?.title || ""),
          tool: String(plot?.tool || ""),
          plotlyJson:
            plot?.plotly_json && typeof plot.plotly_json === "object"
              ? (plot.plotly_json as Record<string, unknown>)
              : {},
        }))
        .filter((plot) => Object.keys(plot.plotlyJson).length > 0)
    : [];

  if (mappedPlots.length) {
    return mappedPlots;
  }

  return fallbackPlotlyJson && Object.keys(fallbackPlotlyJson).length
    ? [
        {
          title: "",
          tool: "",
          plotlyJson: fallbackPlotlyJson,
        },
      ]
    : [];
}

export function mapTimeline(timeline: ApiTimelineEvent[] | null | undefined): TimelineEventRecord[] {
  return (timeline || []).map((event, index) => ({
    id: `${event.timestamp || "time"}-${event.node || "node"}-${index}`,
    node: event.node || "agent",
    message: event.message || "",
    eventType: event.event_type || "status",
    timestamp: event.timestamp || "",
  }));
}

export function isReadableTimelineEvent(event: TimelineEventRecord) {
  return Boolean(event.message.trim());
}

export function mapUploadedInputs(uploadedInputs: ApiUploadedInputItem[] | null | undefined): UploadedInputRecord[] {
  return (uploadedInputs || []).map((item) => ({
    filename: item.filename || "",
    originalFilename: item.original_filename || item.filename || "upload",
    sizeBytes: Number(item.size_bytes || 0),
    uploadedAt: item.uploaded_at || "",
  }));
}

export function mapLastResult(result: ApiSessionSnapshot["last_result"] | ApiChatResult | null): ChatResultRecord | null {
  if (!result) {
    return null;
  }

  const rawResult = result as unknown as Record<string, unknown>;
  const rawAnswerPlots = Array.isArray(result.answer_plots) && result.answer_plots.length
    ? result.answer_plots
    : (Array.isArray(rawResult.plots) ? rawResult.plots as Array<Record<string, unknown>> : []);

  const provenance = (result.provenance || {}) as Record<string, unknown>;
  const interpretationTool = (provenance.interpretation_tool || {}) as Record<string, unknown>;
  const route = (provenance.route || {}) as Record<string, unknown>;
  const selectedTables = Array.isArray(provenance.selected_tables) ? provenance.selected_tables : [];
  const interpretationTools = Array.isArray(interpretationTool.tools) ? interpretationTool.tools : [];

  const rawDiagnostics = provenance.diagnostics;
  const mappedProvenance: ResultProvenanceRecord = {
    decision: String(provenance.decision || ""),
    decisionReason: String(provenance.decision_reason || ""),
    diagnostics: Array.isArray(rawDiagnostics) ? rawDiagnostics.map((d) => String(d || "")).filter(Boolean) : [],
    catalogReasoning: String(provenance.catalog_reasoning || ""),
    requestedSemantic: String(provenance.requested_semantic || ""),
    requestedScope:
      provenance.requested_scope && typeof provenance.requested_scope === "object"
        ? (provenance.requested_scope as Record<string, unknown>)
        : {},
    routeMode: String(route.mode || ""),
    routeOverride: String(route.override || ""),
    routeConfidence:
      route.confidence || route.confidence === 0 ? String(route.confidence) : "",
    routeReasoning: String(route.reasoning || ""),
    selectedTables: selectedTables.map((item) => {
      const table = item as Record<string, unknown>;
      const cols = table.columns;
      return {
        tableId: String(table.table_id || ""),
        path: String(table.path || ""),
        source: String(table.source || ""),
        score: Number.isFinite(Number(table.score)) ? Number(table.score) : 0,
        reason: String(table.reason || ""),
        semanticDescription: String(table.semantic_description || ""),
        columns: Array.isArray(cols) ? cols.map((c) => String(c || "")).filter(Boolean) : [],
      };
    }),
    interpretationToolName: String(interpretationTool.name || ""),
    interpretationTools: interpretationTools
      .map((item) => {
        const tool = item as Record<string, unknown>;
        return {
          name: String(tool.name || ""),
          parameters:
            tool.parameters && typeof tool.parameters === "object"
              ? (tool.parameters as Record<string, unknown>)
              : {},
        };
      })
      .filter((tool) => tool.name),
    interpretationParameters:
      interpretationTool.parameters && typeof interpretationTool.parameters === "object"
        ? (interpretationTool.parameters as Record<string, unknown>)
        : {},
  };

  return {
    finalAnswer: result.final_answer || "",
    plots: mapPlotRecords(rawAnswerPlots),
    artifacts: (result.artifacts || []).map((artifact) => ({
      artifactId: artifact.artifact_id,
      label: artifact.label,
      kind: artifact.kind,
      filename: artifact.filename,
      source: artifact.source || "",
      sizeBytes: Number(artifact.size_bytes || 0),
      downloadUrl: artifact.download_url,
    })),
    timelineCount: Array.isArray(result.timeline) ? result.timeline.length : 0,
    provenance: mappedProvenance,
  };
}

export function formatBytes(sizeBytes: number) {
  const bytes = Number(sizeBytes || 0);
  if (!Number.isFinite(bytes) || bytes <= 0) {
    return "";
  }
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  if (bytes < 1024 * 1024) {
    return `${Math.round(bytes / 1024)} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function mergeStreamingText(existingValue: string, incomingValue: string) {
  const existing = String(existingValue || "");
  const incoming = String(incomingValue || "");
  if (!incoming) {
    return existing;
  }
  if (!existing) {
    return incoming;
  }
  if (incoming === existing) {
    return existing;
  }
  if (incoming.startsWith(existing)) {
    return incoming;
  }
  if (existing.endsWith(incoming)) {
    return existing;
  }

  const maxOverlap = Math.min(existing.length, incoming.length);
  for (let overlapLength = maxOverlap; overlapLength > 0; overlapLength -= 1) {
    if (existing.slice(-overlapLength) === incoming.slice(0, overlapLength)) {
      return `${existing}${incoming.slice(overlapLength)}`;
    }
  }

  return `${existing}${incoming}`;
}
