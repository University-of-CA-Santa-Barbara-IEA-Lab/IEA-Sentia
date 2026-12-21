import {
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type PropsWithChildren,
} from "react";

import { connectChatSocket, extractSessionSnapshot } from "../features/chat/socket";
import {
  createSession,
  deleteSession,
  deleteSessionUpload,
  getAppConfig,
  getSession,
  getSandboxStatus,
  listSessions,
  listPromptTemplates,
  saveOpenAiApiKey,
  startSandboxWarmup,
  stopSessionRun,
  uploadSessionFiles,
  updateSession,
} from "../features/sessions/api";
import {
  DEFAULT_PROMPT_TEMPLATES,
  DEFAULT_APP_STATE,
  mapConversationHistory,
  mapLastResult,
  mapSessionListItem,
  mapTimeline,
  mapUploadedInputs,
  mergeStreamingText,
  STORAGE_KEY,
  VOICE_MODE_KEY,
} from "../lib/constants";
import type { AppState, LivePhaseRecord, PendingUploadRecord, TimelineEventRecord } from "../types/models";
import type { ApiChatResult, ApiSandboxWarmupStatus, ApiSessionSnapshot, SocketPayload } from "../types/api";

type AppStoreValue = {
  state: AppState;
  actions: {
    createNewChat: () => Promise<void>;
    selectSession: (sessionId: string) => Promise<void>;
    setSearchQuery: (event: ChangeEvent<HTMLInputElement>) => void;
    setDraft: (event: ChangeEvent<HTMLTextAreaElement>) => void;
    editUserMessage: (content: string) => void;
    setLiveWorkTab: (tab: "reasoning" | "code" | "logs") => void;
    toggleVoiceMode: () => void;
    toggleVoiceRecording: () => Promise<void>;
    stopVoicePlayback: () => void;
    sendQuestion: () => Promise<void>;
    rerunQuestion: (question: string) => Promise<void>;
    stopActiveRun: () => Promise<void>;
    uploadFiles: (files: FileList | null) => Promise<void>;
    removeUploadedInput: (uploadIndex: number) => Promise<void>;
    removePendingUpload: (pendingUploadId: string) => void;
    exportSession: (format: "markdown" | "json") => Promise<void>;
    renameSession: (sessionId: string) => Promise<void>;
    togglePinSession: (sessionId: string, currentlyPinned: boolean) => Promise<void>;
    deleteSessionById: (sessionId: string) => Promise<void>;
    applyPromptTemplate: (prompt: string) => void;
    saveOpenAiApiKey: (openaiApiKey: string) => Promise<boolean>;
  };
};

const AppStateContext = createContext<AppStoreValue | null>(null);
const MAX_VOICE_STATUS_UPDATES_PER_RUN = 6;
const MAX_VOICE_REASONING_UPDATES_PER_RUN = 12;
const MAX_VOICE_FINAL_ANSWER_UPDATES_PER_RUN = 12;
const VOICE_REASONING_IDLE_FLUSH_MS = 450;
const VOICE_FINAL_ANSWER_IDLE_FLUSH_MS = 450;
const SPEECH_VOICE = "sage";

function isPlaybackAbort(error: unknown) {
  return error instanceof DOMException && error.name === "AbortError";
}

function buildTimelineEvent(
  partial: Partial<TimelineEventRecord> & Pick<TimelineEventRecord, "message">
): TimelineEventRecord {
  const timestamp = partial.timestamp || new Date().toISOString();
  const node = partial.node || "agent";
  const eventType = partial.eventType || "status";
  return {
    id: `${timestamp}-${node}-${eventType}-${partial.message}`,
    node,
    message: partial.message,
    eventType,
    timestamp,
  };
}

function appendTimeline(previous: TimelineEventRecord[], event: TimelineEventRecord) {
  if (previous.some((item) => item.id === event.id)) {
    return previous;
  }
  return [...previous, event];
}

function appendLivePhase(previous: LivePhaseRecord[], phase: LivePhaseRecord) {
  if (previous.some((item) => item.id === phase.id || (item.kind === phase.kind && item.text === phase.text))) {
    return previous;
  }
  return [...previous, phase];
}

function applySnapshotToState(previous: AppState, snapshot: ApiSessionSnapshot): AppState {
  return {
    ...previous,
    session: {
      ...previous.session,
      sessionId: snapshot.session_id,
      title: snapshot.title || "New chat",
      bootstrapping: false,
      uploadedInputs: mapUploadedInputs(snapshot.uploaded_inputs),
      pendingUploads: previous.session.pendingUploads,
    },
    chat: {
      ...previous.chat,
      messages: mapConversationHistory(snapshot.conversation_history),
      promptTemplates: previous.chat.promptTemplates,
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
      ...previous.run,
      isLoading: Boolean(snapshot.busy),
      stopRequested: false,
      statusText: snapshot.busy ? "Session is processing..." : "",
      timeline: mapTimeline(snapshot.last_result?.timeline),
    },
    results: {
      lastResult: mapLastResult(snapshot.last_result),
    },
  };
}

function applyChatResultToState(previous: AppState, result: ApiChatResult): AppState {
  return {
    ...previous,
    chat: {
      ...previous.chat,
      draft: "",
      promptTemplates: previous.chat.promptTemplates,
      pendingQuestion: "",
      liveAnswer: "",
      livePhases: [],
      streamingReasoning: "",
      liveCode: "",
      liveLogs: "",
      liveArtifacts: [],
      liveWorkTab: "reasoning",
      messages: mapConversationHistory(result.conversation_history),
    },
    run: {
      ...previous.run,
      isLoading: false,
      stopRequested: false,
      statusText: "",
      timeline: mapTimeline(result.timeline),
    },
    results: {
      lastResult: mapLastResult(result),
    },
  };
}

function applyConfigToState(
  previous: AppState,
  config: {
    openai_api_key_configured: boolean;
    openai_api_key_hint: string;
    env_path: string;
    sandbox_warmup_status?: ApiSandboxWarmupStatus["status"];
    sandbox_warmup_message?: string;
  }
): AppState {
  return {
    ...previous,
    config: {
      ...previous.config,
      openaiApiKeyConfigured: Boolean(config.openai_api_key_configured),
      openaiApiKeyHint: config.openai_api_key_hint || "",
      envPath: config.env_path || "",
      isSaving: false,
      sandboxWarmupStatus: config.sandbox_warmup_status || previous.config.sandboxWarmupStatus,
      sandboxWarmupMessage: config.sandbox_warmup_message || previous.config.sandboxWarmupMessage,
    },
  };
}

function sandboxStatusText(status: ApiSandboxWarmupStatus["status"], message = "") {
  if (status === "ready" || status === "disabled") {
    return "";
  }
  if (status === "failed") {
    return "";
  }
  return message || "Preparing Docker sandbox.";
}

export function AppStoreProvider({ children }: PropsWithChildren) {
  const [state, setState] = useState<AppState>(DEFAULT_APP_STATE);
  const searchTimeoutRef = useRef<number | null>(null);
  const socketRef = useRef<WebSocket | null>(null);
  const socketConnectPromiseRef = useRef<Promise<void> | null>(null);
  const socketRecoveryTimerRef = useRef<number | null>(null);
  const runLoadingRef = useRef(false);
  const activeSessionIdRef = useRef("");
  const sandboxWarmupStatusRef = useRef<ApiSandboxWarmupStatus["status"]>("pending");
  const searchQueryRef = useRef("");
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const recordingStreamRef = useRef<MediaStream | null>(null);
  const recordingChunksRef = useRef<Blob[]>([]);
  const activeAudioRef = useRef<HTMLAudioElement | null>(null);
  const activeAudioUrlRef = useRef("");
  const voiceEnabledRef = useRef(false);
  const voiceQueueRef = useRef<Array<{ text: string; category: "status" | "reasoning" | "final_answer" }>>([]);
  const voiceQueueRunningRef = useRef(false);
  const voiceCurrentItemCategoryRef = useRef<"status" | "reasoning" | "final_answer" | "">("");
  const voicePlaybackGenerationRef = useRef(0);
  const voiceReasoningBufferRef = useRef("");
  const voiceReasoningItemIdRef = useRef("");
  const voiceReasoningFlushTimerRef = useRef<number | null>(null);
  const voiceAnalysisWorkStartedRef = useRef(false);
  const voiceReasoningSeenRef = useRef(false);
  const voiceReasoningClosedRef = useRef(false);
  const voiceFinalAnswerBufferRef = useRef("");
  const voiceFinalAnswerItemIdRef = useRef("");
  const voiceFinalAnswerFlushTimerRef = useRef<number | null>(null);
  const voiceFinalAnswerStartedRef = useRef(false);
  const voiceFinalSummaryQueuedRef = useRef(false);
  const spokenStatusKeysRef = useRef<Set<string>>(new Set());
  const spokenReasoningChunksRef = useRef<Set<string>>(new Set());
  const spokenFinalAnswerChunksRef = useRef<Set<string>>(new Set());
  const voiceStatusCountRef = useRef(0);
  const voiceReasoningCountRef = useRef(0);
  const voiceFinalAnswerCountRef = useRef(0);
  const liveReasoningItemIdRef = useRef("");
  const liveCodeItemIdRef = useRef("");
  const liveLogsItemIdRef = useRef("");

  useEffect(() => {
    runLoadingRef.current = state.run.isLoading;
  }, [state.run.isLoading]);

  function supportsVoiceFeatures() {
    return Boolean(
      window.isSecureContext
      && typeof navigator.mediaDevices !== "undefined"
      && typeof navigator.mediaDevices.getUserMedia === "function"
      && typeof MediaRecorder !== "undefined"
    );
  }

  function stopVoicePlayback() {
    if (voiceReasoningFlushTimerRef.current) {
      window.clearTimeout(voiceReasoningFlushTimerRef.current);
      voiceReasoningFlushTimerRef.current = null;
    }
    if (voiceFinalAnswerFlushTimerRef.current) {
      window.clearTimeout(voiceFinalAnswerFlushTimerRef.current);
      voiceFinalAnswerFlushTimerRef.current = null;
    }
    voicePlaybackGenerationRef.current += 1;
    voiceQueueRef.current = [];
    voiceQueueRunningRef.current = false;
    voiceCurrentItemCategoryRef.current = "";
    if (activeAudioRef.current) {
      try {
        activeAudioRef.current.pause();
        activeAudioRef.current.currentTime = 0;
      } catch {
        // no-op
      }
      activeAudioRef.current = null;
    }
    if (activeAudioUrlRef.current) {
      URL.revokeObjectURL(activeAudioUrlRef.current);
      activeAudioUrlRef.current = "";
    }
  }

  function stripMarkdownForSpeech(value: string) {
    const withoutCodeBlocks = String(value || "").replace(/```[\s\S]*?```/g, " ");
    return withoutCodeBlocks
      .replace(/\r\n/g, "\n")
      .replace(/^[ \t]*#{1,6}[ \t]*(.+)$/gm, "$1.\n")
      // A bare `1.` looks like a complete sentence to the streaming chunker. Use a
      // comma for speech so the number stays connected to the list item and the
      // preceding introduction can be synthesized in the same audio request.
      .replace(/^[ \t]*(\d+)[.)][ \t]+/gm, "$1, ")
      .replace(/^[ \t]*[-*+][ \t]+/gm, "")
      .replace(/`([^`]+)`/g, "$1")
      .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
      .replace(/\*\*([^*]+)\*\*/g, "$1")
      .replace(/__([^_]+)__/g, "$1")
      .replace(/(^|\n)([A-Z][A-Za-z0-9 /&-]{2,})(?=\n)/g, "$1$2.")
      .replace(/[* >]+/g, " ")
      .replace(/[ \t]*\n+[ \t]*/g, ". ")
      .replace(/([:;!?])\./g, "$1")
      .replace(/\s+([.,:;!?])/g, "$1")
      .replace(/\.{2,}/g, ".")
      .replace(/\s+/g, " ")
      .trim();
  }

  function makeFinalAnswerSpeakable(value: string) {
    return stripMarkdownForSpeech(value)
      .replace(
        /\b(\d{4})-(\d{2})-(\d{2})\s+to\s+(\d{4})-(\d{2})-(\d{2})\b/g,
        (_match, startYear: string, startMonth: string, startDay: string, endYear: string, endMonth: string, endDay: string) => (
          `${formatDateForSpeech(startYear, startMonth, startDay)} to ${formatDateForSpeech(endYear, endMonth, endDay)}`
        )
      )
      .replace(/\b(\d{4})-(\d{2})-(\d{2})\b/g, (_match, year: string, month: string, day: string) => (
        formatDateForSpeech(year, month, day)
      ))
      .replace(/\(([\d,]+)\s*\/\s*([\d,]+)\)/g, "($1 out of $2)")
      .replace(/\b(\d+)\.(\d+)\b/g, "$1 point $2")
      .replace(/\b(\d+)\s+point\s+(\d+)\s*%/gi, "$1 point $2 percent")
      .replace(/\b(\d+)\s+point\s+(\d+)\s+percent\b/gi, "$1 point $2 percent")
      .replace(/\b(\d+)\.(\d+)\s*%/g, "$1 point $2 percent")
      .replace(/\b(\d+)\.(\d+)\s+percent\b/g, "$1 point $2 percent")
      .replace(/\b(\d+(?:\.\d+)?)%/g, "$1 percent")
      .replace(/\bpass[_ ]count\s*\/\s*tested[_ ]count\b/gi, "pass count divided by tested count")
      .replace(/\b([A-Za-z0-9_-]+)\.csv\b/gi, (_match, filename: string) => `${filename.replace(/[_-]+/g, " ")} CSV file`)
      .replace(/\bUI\b/g, "app")
      .replace(/\s+/g, " ")
      .trim();
  }

  function formatDateForSpeech(year: string, month: string, day: string) {
    const date = new Date(Number(year), Number(month) - 1, Number(day));
    if (Number.isNaN(date.getTime())) {
      return `${year}-${month}-${day}`;
    }
    return date.toLocaleDateString([], {
      month: "long",
      day: "numeric",
      year: "numeric",
    });
  }

  function normalizeSpeakableText(value: string, maxLength = 280) {
    const cleaned = makeFinalAnswerSpeakable(value)
      .replace(/\bhttps?:\/\/\S+/gi, " ")
      .replace(/\s+/g, " ")
      .trim();
    if (!cleaned) {
      return "";
    }
    if (cleaned.length <= maxLength) {
      return cleaned;
    }
    return `${cleaned.slice(0, maxLength).trimEnd()}...`;
  }

  function takeSpeakableSentences(value: string) {
    const text = String(value || "");
    const sentences: string[] = [];
    const matcher = /.+?[.!?]+(?=\s+|$)/gs;
    let lastIndex = 0;
    let match: RegExpExecArray | null;

    while ((match = matcher.exec(text)) !== null) {
      const sentence = match[0].trim();
      if (sentence) {
        sentences.push(sentence);
      }
      lastIndex = matcher.lastIndex;
    }

    return {
      sentences,
      remainder: text.slice(lastIndex),
    };
  }

  function groupSpeakableSentences(sentences: string[], maxLength: number) {
    const chunks: string[] = [];
    let current = "";

    sentences.forEach((sentence) => {
      const candidate = current ? `${current} ${sentence}` : sentence;
      if (current && candidate.length > maxLength) {
        chunks.push(current);
        current = sentence;
      } else {
        current = candidate;
      }
    });

    if (current) {
      chunks.push(current);
    }
    return chunks;
  }

  function buildVoiceStatusMessage(payload: { node?: string; message?: string }) {
    const node = String(payload?.node || "").trim();
    const message = String(payload?.message || "").trim();

    if (!message || message.startsWith("Question received:")) {
      return "";
    }

    if (node === "analytics") {
      if (message.includes("Starting analytics run")) {
        return "I'll run the agent and check the available data.";
      }
      if (message.startsWith("Running analytics")) {
        return "I'll read the table catalog and run the sandboxed analysis.";
      }
      if (message.startsWith("Generating")) {
        return "I'm preparing the visualization artifacts.";
      }
      if (message.includes("Run completed")) {
        return "The analysis is complete.";
      }
      return "";
    }

    if (node === "route_question" && message.includes("detected follow-up against prior result")) {
      return "This looks like a follow-up to the previous result, so I'm checking whether that context is enough or if I need more tables.";
    }
    if (node === "route_question") {
      return "Let me think about the best way to approach this.";
    }
    if (node === "retrieve_candidate_tables") {
      return "First, I'll look for the most relevant tables.";
    }
    if (node === "assess_table_fit") {
      return "I found candidate tables, so now I'm checking how well they match.";
    }
    if (node === "prepare_interpretation_inputs") {
      return "The tables are ready, so I'm preparing them for interpretation.";
    }
    if (node === "select_interpretation_tool") {
      return "Now I'm choosing the clearest way to summarize the findings.";
    }
    return "";
  }

  function buildVoiceFinalSummary(value: string) {
    const cleaned = makeFinalAnswerSpeakable(value)
      .replace(/\bhttps?:\/\/\S+/gi, " ")
      .replace(/\s+/g, " ")
      .trim();
    if (!cleaned) {
      return "The analysis is complete.";
    }

    const hasSummaryHeading = /^summary[.:]?\s+/i.test(cleaned) || /^summary[.:]?$/i.test(cleaned);
    const keyFindingsIndex = cleaned.search(/\bkey findings\b/i);
    const summarySection = keyFindingsIndex > 0 ? cleaned.slice(0, keyFindingsIndex).trim() : cleaned;
    const summaryBody = summarySection
      .replace(/^summary[.:]?\s*/i, "")
      .trim();
    const detailsPrompt = "Please check the UI for more details.";
    let summary = `${hasSummaryHeading ? "Here is the summary. " : ""}${summaryBody || summarySection}`.trim();
    if (summary && !/[.!?]$/.test(summary)) {
      summary = `${summary}.`;
    }
    summary = `${summary} ${detailsPrompt}`.trim();
    return normalizeSpeakableText(summary, 520);
  }

  function discardQueuedVoiceItems(categories: Array<"status" | "reasoning" | "final_answer">) {
    if (!voiceQueueRef.current.length) {
      return;
    }
    const blockedCategories = new Set(categories);
    voiceQueueRef.current = voiceQueueRef.current.filter((item) => !blockedCategories.has(item.category));
  }

  function resetVoiceRunState() {
    if (voiceReasoningFlushTimerRef.current) {
      window.clearTimeout(voiceReasoningFlushTimerRef.current);
      voiceReasoningFlushTimerRef.current = null;
    }
    if (voiceFinalAnswerFlushTimerRef.current) {
      window.clearTimeout(voiceFinalAnswerFlushTimerRef.current);
      voiceFinalAnswerFlushTimerRef.current = null;
    }
    voiceReasoningBufferRef.current = "";
    voiceReasoningItemIdRef.current = "";
    voiceAnalysisWorkStartedRef.current = false;
    voiceReasoningSeenRef.current = false;
    voiceReasoningClosedRef.current = false;
    voiceFinalAnswerBufferRef.current = "";
    voiceFinalAnswerItemIdRef.current = "";
    voiceFinalAnswerStartedRef.current = false;
    voiceFinalSummaryQueuedRef.current = false;
    spokenStatusKeysRef.current = new Set();
    spokenReasoningChunksRef.current = new Set();
    spokenFinalAnswerChunksRef.current = new Set();
    voiceStatusCountRef.current = 0;
    voiceReasoningCountRef.current = 0;
    voiceFinalAnswerCountRef.current = 0;
  }

  function resetLiveWorkItemIds() {
    liveReasoningItemIdRef.current = "";
    liveCodeItemIdRef.current = "";
    liveLogsItemIdRef.current = "";
  }

  function mergeLiveWorkDelta(
    previousValue: string,
    nextChunk: string,
    nextItemId: string | undefined,
    itemIdRef: { current: string }
  ) {
    const normalizedItemId = String(nextItemId || "").trim();
    if (normalizedItemId) {
      if (itemIdRef.current !== normalizedItemId) {
        itemIdRef.current = normalizedItemId;
        return mergeStreamingText("", nextChunk);
      }
      return mergeStreamingText(previousValue, nextChunk);
    }
    return mergeStreamingText(previousValue, nextChunk);
  }

  async function fetchSpeechAudioBlob(text: string) {
    const response = await fetch("/api/audio/speech", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        text,
        voice: SPEECH_VOICE,
      }),
    });

    if (!response.ok) {
      const detail = await response.text();
      throw new Error(detail || `Speech request failed (${response.status})`);
    }

    return response.blob();
  }

  async function playSpeechBlob(blob: Blob) {
    const objectUrl = URL.createObjectURL(blob);
    const audio = new Audio(objectUrl);
    activeAudioRef.current = audio;
    activeAudioUrlRef.current = objectUrl;

    try {
      await new Promise<void>((resolve, reject) => {
        let settled = false;
        const finish = () => {
          if (settled) {
            return;
          }
          settled = true;
          cleanup();
          resolve();
        };
        const handleError = () => {
          if (settled) {
            return;
          }
          settled = true;
          cleanup();
          reject(new Error("Audio playback failed."));
        };
        const cleanup = () => {
          audio.removeEventListener("ended", finish);
          audio.removeEventListener("pause", finish);
          audio.removeEventListener("error", handleError);
        };
        audio.addEventListener("ended", finish);
        audio.addEventListener("pause", finish);
        audio.addEventListener("error", handleError);
        audio.play().catch((error: unknown) => {
          if (isPlaybackAbort(error)) {
            finish();
            return;
          }
          if (!settled) {
            settled = true;
            cleanup();
            reject(error);
          }
        });
      });
    } finally {
      if (activeAudioRef.current === audio) {
        activeAudioRef.current = null;
      }
      if (activeAudioUrlRef.current === objectUrl) {
        activeAudioUrlRef.current = "";
      }
      URL.revokeObjectURL(objectUrl);
    }
  }

  async function drainVoiceQueue() {
    if (voiceQueueRunningRef.current) {
      return;
    }
    voiceQueueRunningRef.current = true;

    try {
      while (voiceEnabledRef.current && voiceQueueRef.current.length) {
        const playbackGeneration = voicePlaybackGenerationRef.current;
        const nextItem = voiceQueueRef.current.shift();
        if (!nextItem?.text) {
          continue;
        }
        voiceCurrentItemCategoryRef.current = nextItem.category;
        try {
          const audioBlob = await fetchSpeechAudioBlob(nextItem.text);
          if (!voiceEnabledRef.current || playbackGeneration !== voicePlaybackGenerationRef.current) {
            break;
          }
          await playSpeechBlob(audioBlob);
        } finally {
          if (voiceCurrentItemCategoryRef.current === nextItem.category) {
            voiceCurrentItemCategoryRef.current = "";
          }
        }
      }
    } catch (error) {
      setState((previous) => ({
        ...previous,
        ui: {
          errorMessage: error instanceof Error ? error.message : "Voice playback failed.",
        },
      }));
    } finally {
      voiceQueueRunningRef.current = false;
      if (voiceEnabledRef.current && voiceQueueRef.current.length) {
        void drainVoiceQueue();
      }
    }
  }

  function enqueueVoiceText(
    text: string,
    {
      allowBeyondRunLimit = false,
      category = "status",
      prioritize = false,
      interruptMode = "immediate",
      maxLength = 280,
    }: {
      allowBeyondRunLimit?: boolean;
      category?: "status" | "reasoning" | "final_answer";
      prioritize?: boolean;
      interruptMode?: "immediate" | "after_current";
      maxLength?: number;
    } = {}
  ) {
    if (!voiceEnabledRef.current) {
      return;
    }

    const normalized = normalizeSpeakableText(text, maxLength);
    if (!normalized) {
      return;
    }

    if (!allowBeyondRunLimit) {
      if (category === "reasoning") {
        if (voiceReasoningCountRef.current >= MAX_VOICE_REASONING_UPDATES_PER_RUN) {
          return;
        }
        voiceReasoningCountRef.current += 1;
      } else if (category === "final_answer") {
        if (voiceFinalAnswerCountRef.current >= MAX_VOICE_FINAL_ANSWER_UPDATES_PER_RUN) {
          return;
        }
        voiceFinalAnswerCountRef.current += 1;
      } else {
        if (voiceStatusCountRef.current >= MAX_VOICE_STATUS_UPDATES_PER_RUN) {
          return;
        }
        voiceStatusCountRef.current += 1;
      }
    }

    if (prioritize) {
      voiceQueueRef.current = [{ text: normalized, category }];
      if (interruptMode === "immediate") {
        voicePlaybackGenerationRef.current += 1;
      }
      if (interruptMode === "immediate" && activeAudioRef.current) {
        try {
          activeAudioRef.current.pause();
          activeAudioRef.current.currentTime = 0;
        } catch {
          // no-op
        }
      }
    } else {
      voiceQueueRef.current.push({ text: normalized, category });
    }
    void drainVoiceQueue();
  }

  function maybeSpeakStatus(payload: { node?: string; message?: string }) {
    const message = buildVoiceStatusMessage(payload);
    if (!message) {
      return;
    }
    const dedupeKey = `${String(payload?.node || "")}:${message}`;
    if (spokenStatusKeysRef.current.has(dedupeKey)) {
      return;
    }
    spokenStatusKeysRef.current.add(dedupeKey);
    discardQueuedVoiceItems(["reasoning"]);
    enqueueVoiceText(message, {
      category: "status",
      prioritize: true,
      interruptMode: activeAudioRef.current || voiceCurrentItemCategoryRef.current ? "after_current" : "immediate",
    });
  }

  function maybeSpeakReasoning(content: string, itemId?: string) {
    if (!voiceEnabledRef.current || !content || voiceReasoningClosedRef.current) {
      return;
    }

    const normalizedItemId = String(itemId || "").trim();
    if (normalizedItemId && voiceReasoningItemIdRef.current !== normalizedItemId) {
      flushVoiceReasoningBuffer(true);
      voiceReasoningItemIdRef.current = normalizedItemId;
      voiceReasoningBufferRef.current = "";
    }

    voiceReasoningBufferRef.current = mergeStreamingText(voiceReasoningBufferRef.current, content);
    if (voiceReasoningFlushTimerRef.current) {
      window.clearTimeout(voiceReasoningFlushTimerRef.current);
    }
    voiceReasoningFlushTimerRef.current = window.setTimeout(() => {
      voiceReasoningFlushTimerRef.current = null;
      flushVoiceReasoningBuffer(false);
    }, VOICE_REASONING_IDLE_FLUSH_MS);
  }

  function maybeSpeakAnalysisWorkStarted() {
    if (
      !voiceEnabledRef.current ||
      voiceAnalysisWorkStartedRef.current ||
      voiceReasoningSeenRef.current ||
      voiceReasoningBufferRef.current.trim() ||
      voiceReasoningItemIdRef.current ||
      spokenReasoningChunksRef.current.size > 0 ||
      voiceReasoningClosedRef.current
    ) {
      return;
    }

    voiceAnalysisWorkStartedRef.current = true;
    discardQueuedVoiceItems(["reasoning"]);
    enqueueVoiceText(
      "Let me take a moment to go through the data and understand what's there. I'll identify the key elements and how they relate, then run an analysis to explore the results. After that, I'll double-check the outputs to make sure everything looks reasonable, look for any meaningful patterns or gaps, and create a visualization if it helps make the results easier to interpret.",
      {
        category: "status",
        allowBeyondRunLimit: true,
        prioritize: true,
        interruptMode: activeAudioRef.current || voiceCurrentItemCategoryRef.current ? "after_current" : "immediate",
        maxLength: 520,
      }
    );
  }

  function flushVoiceReasoningBuffer(force = false) {
    if (voiceReasoningFlushTimerRef.current) {
      window.clearTimeout(voiceReasoningFlushTimerRef.current);
      voiceReasoningFlushTimerRef.current = null;
    }
    if (voiceReasoningClosedRef.current) {
      voiceReasoningBufferRef.current = "";
      return;
    }
    const cleaned = makeFinalAnswerSpeakable(voiceReasoningBufferRef.current);
    if (!cleaned) {
      voiceReasoningBufferRef.current = "";
      return;
    }
    const extracted = takeSpeakableSentences(cleaned);
    if (!extracted.sentences.length && !force) {
      return;
    }
    const speakableChunks = extracted.sentences.length
      ? groupSpeakableSentences(extracted.sentences, 520)
      : [cleaned];
    voiceReasoningBufferRef.current = extracted.remainder;
    speakableChunks.forEach((chunk) => {
      const normalized = normalizeSpeakableText(chunk, 520);
      if (!normalized || spokenReasoningChunksRef.current.has(normalized)) {
        return;
      }
      spokenReasoningChunksRef.current.add(normalized);
      enqueueVoiceText(normalized, {
        category: "reasoning",
        allowBeyondRunLimit: true,
        maxLength: 520,
      });
    });
  }

  function maybeSpeakFinalAnswer(content: string, itemId?: string) {
    if (!voiceEnabledRef.current || !content) {
      return;
    }

    const normalizedItemId = String(itemId || "").trim();
    if (normalizedItemId && voiceFinalAnswerItemIdRef.current !== normalizedItemId) {
      flushVoiceFinalAnswerBuffer(true);
      voiceFinalAnswerItemIdRef.current = normalizedItemId;
      voiceFinalAnswerBufferRef.current = "";
    }

    if (!voiceFinalAnswerStartedRef.current) {
      voiceFinalAnswerStartedRef.current = true;
      voiceReasoningClosedRef.current = true;
      voiceReasoningBufferRef.current = "";
      discardQueuedVoiceItems(["status", "reasoning", "final_answer"]);
    }

    voiceFinalAnswerBufferRef.current = mergeStreamingText(voiceFinalAnswerBufferRef.current, content);
    if (voiceFinalAnswerFlushTimerRef.current) {
      window.clearTimeout(voiceFinalAnswerFlushTimerRef.current);
    }
    voiceFinalAnswerFlushTimerRef.current = window.setTimeout(() => {
      voiceFinalAnswerFlushTimerRef.current = null;
      flushVoiceFinalAnswerBuffer(false);
    }, VOICE_FINAL_ANSWER_IDLE_FLUSH_MS);
  }

  function flushVoiceFinalAnswerBuffer(force = false) {
    if (voiceFinalAnswerFlushTimerRef.current) {
      window.clearTimeout(voiceFinalAnswerFlushTimerRef.current);
      voiceFinalAnswerFlushTimerRef.current = null;
    }
    const cleaned = makeFinalAnswerSpeakable(voiceFinalAnswerBufferRef.current);
    if (!cleaned) {
      voiceFinalAnswerBufferRef.current = "";
      return;
    }
    const extracted = takeSpeakableSentences(cleaned);
    if (!extracted.sentences.length && !force) {
      return;
    }
    const speakableChunks = extracted.sentences.length
      ? groupSpeakableSentences(extracted.sentences, 700)
      : [cleaned];
    voiceFinalAnswerBufferRef.current = extracted.remainder;
    speakableChunks.forEach((chunk) => {
      const normalized = normalizeSpeakableText(chunk, 700);
      if (!normalized || spokenFinalAnswerChunksRef.current.has(normalized)) {
        return;
      }
      spokenFinalAnswerChunksRef.current.add(normalized);
      enqueueVoiceText(normalized, {
        category: "final_answer",
        allowBeyondRunLimit: true,
        maxLength: 700,
      });
    });
  }

  function prioritizeFinalVoiceSummary(text: string) {
    const normalized = buildVoiceFinalSummary(text);
    if (!voiceEnabledRef.current || !normalized) {
      return;
    }

    flushVoiceFinalAnswerBuffer(true);
    voiceReasoningClosedRef.current = true;
    voiceReasoningBufferRef.current = "";
    discardQueuedVoiceItems(["status", "reasoning", "final_answer"]);
    spokenFinalAnswerChunksRef.current.add(normalized);
    voiceFinalSummaryQueuedRef.current = true;
    enqueueVoiceText(normalized, {
      category: "final_answer",
      allowBeyondRunLimit: true,
      prioritize: true,
      interruptMode: activeAudioRef.current || voiceCurrentItemCategoryRef.current ? "after_current" : "immediate",
      maxLength: 700,
    });
  }

  function stopRecordingStream() {
    if (recordingStreamRef.current) {
      recordingStreamRef.current.getTracks().forEach((track) => track.stop());
      recordingStreamRef.current = null;
    }
  }

  async function transcribeAudioBlob(audioBlob: Blob) {
    const payload = new FormData();
    payload.append("file", audioBlob, "voice-input.webm");

    const response = await fetch("/api/audio/transcriptions", {
      method: "POST",
      body: payload,
    });

    if (!response.ok) {
      const detail = await response.text();
      throw new Error(detail || `Transcription failed (${response.status})`);
    }

    const transcriptionPayload = await response.json() as { text?: string };
    return String(transcriptionPayload.text || "").trim();
  }

  async function refreshSessionList(searchQuery: string) {
    const sessions = await listSessions(searchQuery);
    setState((previous) => ({
      ...previous,
      session: {
        ...previous.session,
      sessionSummaries: sessions.map(mapSessionListItem),
      },
    }));
  }

  async function downloadResponseFile(response: Response, fallbackName: string) {
    const blob = await response.blob();
    const objectUrl = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    const contentDisposition = response.headers.get("content-disposition") || "";
    const matchedFilename = contentDisposition.match(/filename="?([^"]+)"?/i)?.[1] || fallbackName;
    anchor.href = objectUrl;
    anchor.download = matchedFilename;
    document.body.appendChild(anchor);
    anchor.click();
    document.body.removeChild(anchor);
    window.setTimeout(() => URL.revokeObjectURL(objectUrl), 0);
  }

  function closeSocket() {
    socketConnectPromiseRef.current = null;
    if (socketRecoveryTimerRef.current !== null) {
      window.clearTimeout(socketRecoveryTimerRef.current);
      socketRecoveryTimerRef.current = null;
    }
    if (!socketRef.current) {
      return;
    }
    try {
      socketRef.current.close();
    } catch {
      // Ignore close failures during session switches.
    }
    socketRef.current = null;
  }

  function recoverAfterSocketClose(sessionId: string) {
    if (!sessionId || activeSessionIdRef.current !== sessionId || socketRecoveryTimerRef.current !== null) {
      return;
    }

    setState((previous) => ({
      ...previous,
      run: {
        ...previous.run,
        socketConnected: false,
        // The backend keeps the agent run alive after a client disconnects. Keep
        // the progress UI active while we retrieve the persisted result below.
        isLoading: true,
        statusText: "Live connection interrupted. Reconnecting...",
      },
      ui: {
        errorMessage: "",
      },
    }));

    const poll = async () => {
      socketRecoveryTimerRef.current = null;
      if (activeSessionIdRef.current !== sessionId) {
        return;
      }

      try {
        const snapshot = await getSession(sessionId);
        if (activeSessionIdRef.current !== sessionId) {
          return;
        }
        if (!snapshot.busy) {
          resetLiveWorkItemIds();
          setState((previous) => applySnapshotToState(previous, snapshot));
          void refreshSessionList(searchQueryRef.current);
          // Re-establish the socket for the next request after recovering this run.
          connectSocket(sessionId);
          return;
        }
      } catch {
        // Keep polling. A temporary HTTP failure should not turn a live run into
        // a failed run either.
      }

      if (activeSessionIdRef.current === sessionId) {
        socketRecoveryTimerRef.current = window.setTimeout(poll, 1500);
      }
    };

    socketRecoveryTimerRef.current = window.setTimeout(poll, 750);
  }

  async function ensureSocketReady(sessionId: string) {
    if (!sessionId) {
      return false;
    }

    const socket = socketRef.current;
    if (socket && activeSessionIdRef.current === sessionId && socket.readyState === WebSocket.OPEN) {
      return true;
    }

    if (
      !socket ||
      activeSessionIdRef.current !== sessionId ||
      socket.readyState === WebSocket.CLOSED ||
      socket.readyState === WebSocket.CLOSING
    ) {
      connectSocket(sessionId);
    }

    await socketConnectPromiseRef.current;
    return Boolean(
      socketRef.current &&
      activeSessionIdRef.current === sessionId &&
      socketRef.current.readyState === WebSocket.OPEN
    );
  }

  function handleSocketMessage(payload: SocketPayload) {
    const payloadSessionId =
      ("session_id" in payload && payload.session_id) ||
      (payload.type === "session" ? payload.session.session_id : "");
    if (payloadSessionId && payloadSessionId !== activeSessionIdRef.current) {
      return;
    }

    const sessionSnapshot = extractSessionSnapshot(payload);
    if (sessionSnapshot) {
      resetLiveWorkItemIds();
      setState((previous) => applySnapshotToState(previous, sessionSnapshot));
      return;
    }

    if (payload.type === "status") {
      const message = payload.message || "Working...";
      maybeSpeakStatus(payload);
      const event = buildTimelineEvent({
        node: payload.node,
        message,
        eventType: "status",
        timestamp: payload.timestamp,
      });
      setState((previous) => ({
        ...previous,
        run: {
          ...previous.run,
          isLoading: true,
          stopRequested: previous.run.stopRequested,
          statusText: message,
          timeline: appendTimeline(previous.run.timeline, event),
        },
      }));
      return;
    }

    if (payload.type === "reasoning_delta") {
      voiceReasoningSeenRef.current = true;
      maybeSpeakReasoning(payload.delta || "", payload.item_id);
      setState((previous) => ({
        ...previous,
        run: {
          ...previous.run,
          isLoading: true,
          stopRequested: previous.run.stopRequested,
          statusText: "Generating reasoning summary...",
        },
        chat: {
          ...previous.chat,
          streamingReasoning: mergeLiveWorkDelta(
            previous.chat.streamingReasoning,
            payload.delta || "",
            payload.item_id,
            liveReasoningItemIdRef
          ),
          liveWorkTab: "reasoning",
        },
      }));
      return;
    }

    if (payload.type === "code_delta") {
      maybeSpeakAnalysisWorkStarted();
      setState((previous) => ({
        ...previous,
        run: {
          ...previous.run,
          isLoading: true,
          stopRequested: previous.run.stopRequested,
          statusText: "Streaming tool input...",
        },
        chat: {
          ...previous.chat,
          liveCode: mergeLiveWorkDelta(
            previous.chat.liveCode,
            payload.delta || "",
            payload.item_id,
            liveCodeItemIdRef
          ),
          liveWorkTab: "code",
        },
      }));
      return;
    }

    if (payload.type === "logs") {
      maybeSpeakAnalysisWorkStarted();
      setState((previous) => ({
        ...previous,
        run: {
          ...previous.run,
          isLoading: true,
          stopRequested: previous.run.stopRequested,
          statusText: "Streaming tool output...",
        },
        chat: {
          ...previous.chat,
          liveLogs: payload.content || "",
          liveWorkTab: "logs",
        },
      }));
      return;
    }

    if (payload.type === "artifact") {
      maybeSpeakAnalysisWorkStarted();
      const imageUrl = payload.image_url || "";
      setState((previous) => ({
        ...previous,
        run: {
          ...previous.run,
          isLoading: true,
          stopRequested: previous.run.stopRequested,
          statusText: "Collecting generated artifacts...",
        },
        chat: {
          ...previous.chat,
          livePhases: appendLivePhase(previous.chat.livePhases, {
            id: `artifact:${imageUrl || previous.chat.livePhases.length}`,
            kind: "artifact",
            text: "Collected generated artifact.",
          }),
          liveArtifacts: !imageUrl || previous.chat.liveArtifacts.includes(imageUrl)
            ? previous.chat.liveArtifacts
            : [...previous.chat.liveArtifacts, imageUrl],
        },
      }));
      return;
    }

    if (payload.type === "phase") {
      maybeSpeakAnalysisWorkStarted();
      const event = buildTimelineEvent({
        node: payload.node,
        message: payload.message || "Running agent tool...",
        eventType: "phase",
        timestamp: payload.timestamp,
      });
      setState((previous) => ({
        ...previous,
        run: {
          ...previous.run,
          isLoading: true,
          stopRequested: previous.run.stopRequested,
          statusText: payload.message || "Running agent tool...",
          timeline: appendTimeline(previous.run.timeline, event),
        },
        chat: {
          ...previous.chat,
          livePhases: appendLivePhase(previous.chat.livePhases, {
            id: `${payload.timestamp || "phase"}:${payload.node || "agent"}:${payload.message || "Running agent tool..."}`,
            kind: "phase",
            text: payload.message || "Running agent tool...",
          }),
        },
      }));
      return;
    }

    if (payload.type === "answer_delta") {
      maybeSpeakFinalAnswer(payload.delta || "", payload.item_id);
      setState((previous) => ({
        ...previous,
        run: {
          ...previous.run,
          isLoading: true,
          stopRequested: previous.run.stopRequested,
          statusText: "Drafting final answer...",
        },
        chat: {
          ...previous.chat,
          liveAnswer: mergeStreamingText(previous.chat.liveAnswer, payload.delta || ""),
        },
      }));
      return;
    }

    if (payload.type === "result") {
      flushVoiceReasoningBuffer(true);
      flushVoiceFinalAnswerBuffer(true);
      resetLiveWorkItemIds();
      setState((previous) => applyChatResultToState(previous, payload.result));
      void refreshSessionList(searchQueryRef.current);
      if (voiceEnabledRef.current && spokenFinalAnswerChunksRef.current.size === 0) {
        prioritizeFinalVoiceSummary(payload.result.final_answer || "");
      }
      return;
    }

    if (payload.type === "error") {
      resetLiveWorkItemIds();
      const event = buildTimelineEvent({
        node: "error",
        message: payload.message || "Something went wrong.",
        eventType: "error",
      });
      setState((previous) => ({
        ...previous,
        run: {
          ...previous.run,
          isLoading: false,
          stopRequested: false,
          statusText: "",
          timeline: appendTimeline(previous.run.timeline, event),
        },
        ui: {
          errorMessage: payload.message || "Something went wrong.",
        },
      }));
    }
  }

  function connectSocket(sessionId: string) {
    closeSocket();
    activeSessionIdRef.current = sessionId;
    setState((previous) => ({
      ...previous,
      run: {
        ...previous.run,
        socketConnected: false,
      },
    }));
    let socket: WebSocket;
    socket = connectChatSocket(sessionId, {
      onOpen: () => {
        if (socketRef.current !== socket || activeSessionIdRef.current !== sessionId) {
          return;
        }
        setState((previous) => ({
          ...previous,
          run: {
            ...previous.run,
            socketConnected: true,
          },
        }));
      },
      onMessage: handleSocketMessage,
      onClose: () => {
        if (socketRef.current !== socket) {
          return;
        }
        socketRef.current = null;
        if (runLoadingRef.current && activeSessionIdRef.current === sessionId) {
          recoverAfterSocketClose(sessionId);
          return;
        }
        setState((previous) => ({
          ...previous,
          run: {
            ...previous.run,
            socketConnected: false,
          },
        }));
      },
      onError: () => {
        if (socketRef.current !== socket) {
          return;
        }
        setState((previous) => ({
          ...previous,
          run: {
            ...previous.run,
            socketConnected: false,
          },
        }));
      },
    });
    socketRef.current = socket;
    socketConnectPromiseRef.current = new Promise((resolve) => {
      const timeoutId = window.setTimeout(() => {
        if (socketConnectPromiseRef.current) {
          socketConnectPromiseRef.current = null;
        }
        resolve();
      }, 8000);

      const cleanup = () => {
        window.clearTimeout(timeoutId);
        if (socketConnectPromiseRef.current) {
          socketConnectPromiseRef.current = null;
        }
        resolve();
      };

      socket.addEventListener("open", cleanup, { once: true });
      socket.addEventListener("error", cleanup, { once: true });
      socket.addEventListener("close", cleanup, { once: true });
    });
  }

  useEffect(() => {
    voiceEnabledRef.current = state.voice.enabled;
  }, [state.voice.enabled]);

  useEffect(() => {
    sandboxWarmupStatusRef.current = state.config.sandboxWarmupStatus;
  }, [state.config.sandboxWarmupStatus]);

  function applySandboxWarmupStatus(status: ApiSandboxWarmupStatus) {
    sandboxWarmupStatusRef.current = status.status;
    setState((previous) => ({
      ...previous,
      config: {
        ...previous.config,
        sandboxWarmupStatus: status.status,
        sandboxWarmupMessage: status.message || "",
      },
      run: {
        ...previous.run,
        statusText: previous.run.isLoading ? previous.run.statusText : sandboxStatusText(status.status, status.message),
      },
      ui: {
        errorMessage:
          status.status === "failed"
            ? status.message || "Docker sandbox is not ready."
            : previous.ui.errorMessage,
      },
    }));
  }

  async function refreshSandboxWarmupStatus() {
    const status = await getSandboxStatus();
    applySandboxWarmupStatus(status);
    return status;
  }

  async function waitForSandboxReady(timeoutMs = 45000) {
    try {
      let status =
        sandboxWarmupStatusRef.current === "ready" || sandboxWarmupStatusRef.current === "disabled"
          ? await refreshSandboxWarmupStatus()
          : await startSandboxWarmup();
      applySandboxWarmupStatus(status);

      const startedAt = Date.now();
      while (status.status === "pending" || status.status === "warming") {
        if (Date.now() - startedAt > timeoutMs) {
          return false;
        }
        await new Promise((resolve) => window.setTimeout(resolve, 1000));
        status = await refreshSandboxWarmupStatus();
      }

      return status.status === "ready" || status.status === "disabled";
    } catch (error) {
      setState((previous) => ({
        ...previous,
        ui: {
          errorMessage: error instanceof Error ? error.message : "Unable to check Docker sandbox readiness.",
        },
      }));
      return false;
    }
  }

  useEffect(() => {
    let cancelled = false;

    async function bootstrap() {
      try {
        const voiceSupported = supportsVoiceFeatures();
        const voiceEnabled = voiceSupported && window.localStorage.getItem(VOICE_MODE_KEY) === "1";
        const [sessions, appConfig] = await Promise.all([listSessions(), getAppConfig()]);
        if (cancelled) {
          return;
        }
        sandboxWarmupStatusRef.current = appConfig.sandbox_warmup_status || "pending";

        const mappedSessions = sessions.map(mapSessionListItem);
        let promptTemplates = DEFAULT_PROMPT_TEMPLATES.map((template) => ({ ...template }));
        try {
          const templates = await listPromptTemplates();
          const normalizedTemplates = templates
            .map((template) => ({
              id: String(template.id || "").trim(),
              label: String(template.label || "").trim(),
              prompt: String(template.prompt || "").trim(),
            }))
            .filter((template) => template.id && template.label && template.prompt);
          promptTemplates = normalizedTemplates.length
            ? normalizedTemplates
            : DEFAULT_PROMPT_TEMPLATES.map((template) => ({ ...template }));
        } catch {
          promptTemplates = DEFAULT_PROMPT_TEMPLATES.map((template) => ({ ...template }));
        }
        setState((previous) => ({
          ...applyConfigToState(previous, appConfig),
          session: {
            ...previous.session,
            sessionSummaries: mappedSessions,
          },
          chat: {
            ...previous.chat,
            promptTemplates,
          },
          voice: {
            ...previous.voice,
            supported: voiceSupported,
            enabled: voiceEnabled,
          },
        }));

        const storedSessionId = window.localStorage.getItem(STORAGE_KEY) || "";
        const targetSessionId =
          mappedSessions.find((item) => item.sessionId === storedSessionId)?.sessionId ||
          mappedSessions[0]?.sessionId ||
          "";

        const snapshot = targetSessionId ? await getSession(targetSessionId) : await createSession();
        if (cancelled) {
          return;
        }

        window.localStorage.setItem(STORAGE_KEY, snapshot.session_id);
        activeSessionIdRef.current = snapshot.session_id;
        setState((previous) => applySnapshotToState(previous, snapshot));
        connectSocket(snapshot.session_id);

        const refreshedSessions = await listSessions();
        if (cancelled) {
          return;
        }
        setState((previous) => ({
          ...previous,
          session: {
            ...previous.session,
            sessionSummaries: refreshedSessions.map(mapSessionListItem),
          },
        }));

        void (async () => {
          try {
            let status = await startSandboxWarmup();
            if (cancelled) {
              return;
            }
            applySandboxWarmupStatus(status);
            while (!cancelled && (status.status === "pending" || status.status === "warming")) {
              await new Promise((resolve) => window.setTimeout(resolve, 1000));
              status = await refreshSandboxWarmupStatus();
            }
          } catch {
            // The first actual request will surface a detailed backend error if warm-up status cannot be fetched.
          }
        })();
      } catch (error) {
        if (cancelled) {
          return;
        }
        setState((previous) => ({
          ...previous,
          session: {
            ...previous.session,
            bootstrapping: false,
          },
          ui: {
            errorMessage: error instanceof Error ? error.message : "Failed to initialize the app.",
          },
        }));
      }
    }

    void bootstrap();

    return () => {
      cancelled = true;
      if (searchTimeoutRef.current) {
        window.clearTimeout(searchTimeoutRef.current);
      }
      stopVoicePlayback();
      stopRecordingStream();
      closeSocket();
    };
  }, []);

  async function selectSession(sessionId: string) {
    if (!sessionId) {
      return;
    }

    if (state.run.isLoading) {
      setState((previous) => ({
        ...previous,
        ui: {
          errorMessage: "Wait for the current run to finish before switching chats.",
        },
      }));
      return;
    }

    try {
      const snapshot = await getSession(sessionId);
      window.localStorage.setItem(STORAGE_KEY, snapshot.session_id);
      activeSessionIdRef.current = snapshot.session_id;
      resetLiveWorkItemIds();
      setState((previous) => ({
        ...applySnapshotToState(previous, snapshot),
        ui: {
          errorMessage: "",
        },
      }));
      connectSocket(snapshot.session_id);
      await refreshSessionList(searchQueryRef.current);
    } catch (error) {
      setState((previous) => ({
        ...previous,
        ui: {
          errorMessage: error instanceof Error ? error.message : "Unable to switch sessions.",
        },
      }));
    }
  }

  async function createNewChat() {
    if (state.run.isLoading) {
      setState((previous) => ({
        ...previous,
        ui: {
          errorMessage: "Wait for the current run to finish before starting a new chat.",
        },
      }));
      return;
    }

    try {
      searchQueryRef.current = "";
      const snapshot = await createSession();
      window.localStorage.setItem(STORAGE_KEY, snapshot.session_id);
      activeSessionIdRef.current = snapshot.session_id;
      resetLiveWorkItemIds();
      setState((previous) => ({
        ...applySnapshotToState(previous, snapshot),
        session: {
          ...applySnapshotToState(previous, snapshot).session,
          searchQuery: "",
        },
        ui: {
          errorMessage: "",
        },
      }));
      connectSocket(snapshot.session_id);
      await refreshSessionList("");
    } catch (error) {
      setState((previous) => ({
        ...previous,
        ui: {
          errorMessage: error instanceof Error ? error.message : "Unable to create a new chat.",
        },
      }));
    }
  }

  function setSearchQuery(event: ChangeEvent<HTMLInputElement>) {
    const nextValue = event.target.value;
    searchQueryRef.current = nextValue;
    setState((previous) => ({
      ...previous,
      session: {
        ...previous.session,
        searchQuery: nextValue,
      },
    }));

    if (searchTimeoutRef.current) {
      window.clearTimeout(searchTimeoutRef.current);
    }

    searchTimeoutRef.current = window.setTimeout(() => {
      void refreshSessionList(nextValue);
    }, 220);
  }

  function setDraft(event: ChangeEvent<HTMLTextAreaElement>) {
    const nextValue = event.target.value;
    setState((previous) => ({
      ...previous,
      chat: {
        ...previous.chat,
        draft: nextValue,
      },
    }));
  }

  function editUserMessage(content: string) {
    setState((previous) => ({
      ...previous,
      chat: {
        ...previous.chat,
        draft: content,
      },
    }));
  }

  function setLiveWorkTab(tab: "reasoning" | "code" | "logs") {
    setState((previous) => ({
      ...previous,
      chat: {
        ...previous.chat,
        liveWorkTab: tab,
      },
    }));
  }

  function toggleVoiceMode() {
    const supported = supportsVoiceFeatures();
    if (!supported) {
      setState((previous) => ({
        ...previous,
        ui: {
          errorMessage: "Voice mode requires HTTPS or localhost with browser microphone support.",
        },
        voice: {
          ...previous.voice,
          supported: false,
          enabled: false,
        },
      }));
      return;
    }

    setState((previous) => {
      const nextEnabled = !previous.voice.enabled;
      window.localStorage.setItem(VOICE_MODE_KEY, nextEnabled ? "1" : "0");
      if (!nextEnabled) {
        stopVoicePlayback();
        resetVoiceRunState();
        if (mediaRecorderRef.current && mediaRecorderRef.current.state !== "inactive") {
          mediaRecorderRef.current.stop();
        } else {
          stopRecordingStream();
        }
      }
      return {
        ...previous,
        ui: {
          errorMessage: "",
        },
        voice: {
          ...previous.voice,
          supported: true,
          enabled: nextEnabled,
          isRecording: nextEnabled ? previous.voice.isRecording : false,
        },
      };
    });
  }

  async function toggleVoiceRecording() {
    if (!state.voice.enabled || !supportsVoiceFeatures() || state.run.isLoading) {
      return;
    }

    if (mediaRecorderRef.current && mediaRecorderRef.current.state !== "inactive") {
      mediaRecorderRef.current.stop();
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const recorder = new MediaRecorder(stream);
      recordingStreamRef.current = stream;
      mediaRecorderRef.current = recorder;
      recordingChunksRef.current = [];

      recorder.addEventListener("dataavailable", (event) => {
        if (event.data.size > 0) {
          recordingChunksRef.current.push(event.data);
        }
      });

      recorder.addEventListener("stop", () => {
        const audioBlob = new Blob(recordingChunksRef.current, {
          type: recorder.mimeType || "audio/webm",
        });
        recordingChunksRef.current = [];
        mediaRecorderRef.current = null;
        stopRecordingStream();
        setState((previous) => ({
          ...previous,
          voice: {
            ...previous.voice,
            isRecording: false,
          },
        }));
        void transcribeAudioBlob(audioBlob)
          .then((text) => {
            if (!text) {
              setState((previous) => ({
                ...previous,
                ui: {
                  errorMessage: "No voice input was captured.",
                },
              }));
              return;
            }
            return submitQuestion(text);
          })
          .catch((error) => {
            setState((previous) => ({
              ...previous,
              ui: {
                errorMessage: error instanceof Error ? error.message : "Unable to transcribe voice input.",
              },
            }));
          });
      });

      recorder.start();
      setState((previous) => ({
        ...previous,
        ui: {
          errorMessage: "",
        },
        voice: {
          ...previous.voice,
          supported: true,
          isRecording: true,
        },
      }));
    } catch (error) {
      stopRecordingStream();
      mediaRecorderRef.current = null;
      setState((previous) => ({
        ...previous,
        voice: {
          ...previous.voice,
          isRecording: false,
        },
        ui: {
          errorMessage: error instanceof Error ? error.message : "Unable to capture voice input.",
        },
      }));
    }
  }

  function applyPromptTemplate(prompt: string) {
    setState((previous) => ({
      ...previous,
      chat: {
        ...previous.chat,
        draft: prompt,
      },
    }));
  }

  async function saveOpenAiApiKeyAction(openaiApiKey: string) {
    const trimmed = openaiApiKey.trim();
    if (!trimmed) {
      setState((previous) => ({
        ...previous,
        ui: {
          errorMessage: "OpenAI API key must not be empty.",
        },
      }));
      return false;
    }

    setState((previous) => ({
      ...previous,
      config: {
        ...previous.config,
        isSaving: true,
      },
      ui: {
        errorMessage: "",
      },
    }));

    try {
      const config = await saveOpenAiApiKey(trimmed);
      setState((previous) => ({
        ...applyConfigToState(previous, config),
        ui: {
          errorMessage: "",
        },
      }));
      return true;
    } catch (error) {
      setState((previous) => ({
        ...previous,
        config: {
          ...previous.config,
          isSaving: false,
        },
        ui: {
          errorMessage: error instanceof Error ? error.message : "Unable to save OpenAI API key.",
        },
      }));
      return false;
    }
  }

  async function submitQuestion(question: string) {
    const sessionId = activeSessionIdRef.current;
    if (!state.config.openaiApiKeyConfigured) {
      setState((previous) => ({
        ...previous,
        ui: {
          errorMessage: "Add your OpenAI API key before sending a question.",
        },
      }));
      return;
    }
    const sandboxReady = await waitForSandboxReady();
    if (!sandboxReady) {
      setState((previous) => ({
        ...previous,
        ui: {
          errorMessage:
            previous.config.sandboxWarmupStatus === "failed"
              ? previous.config.sandboxWarmupMessage || "Docker sandbox is not ready."
              : "Docker sandbox is still starting. Please try again in a moment.",
        },
      }));
      return;
    }
    const socketReady = await ensureSocketReady(sessionId);
    if (!sessionId || !question || !socketReady || !socketRef.current) {
      setState((previous) => ({
        ...previous,
        ui: {
          errorMessage: !sessionId
            ? "No active session is available."
            : "The live connection is not ready yet. Please try again in a moment.",
        },
      }));
      return;
    }

    resetVoiceRunState();
    resetLiveWorkItemIds();
    const pendingUserMessage = {
      id: `pending-user-${Date.now()}`,
      role: "user" as const,
      content: question,
      plots: [],
    };

    setState((previous) => ({
      ...previous,
      chat: {
        ...previous.chat,
        draft: "",
        pendingQuestion: question,
        liveAnswer: "",
        livePhases: [],
        streamingReasoning: "",
        liveCode: "",
        liveLogs: "",
        liveArtifacts: [],
        liveWorkTab: "reasoning",
        messages: [...previous.chat.messages, pendingUserMessage],
      },
        run: {
          ...previous.run,
          isLoading: true,
          stopRequested: false,
          statusText: "Submitting question...",
          timeline: [],
        },
      results: {
        lastResult: null,
      },
      ui: {
        errorMessage: "",
      },
    }));

    socketRef.current.send(
      JSON.stringify({
        type: "ask",
        question,
      })
    );
  }

  async function sendQuestion() {
    await submitQuestion(state.chat.draft.trim());
  }

  async function rerunQuestion(question: string) {
    if (state.run.isLoading) {
      return;
    }
    await submitQuestion(String(question || "").trim());
  }

  async function stopActiveRun() {
    const sessionId = activeSessionIdRef.current;
    if (!sessionId || !state.run.isLoading || state.run.stopRequested) {
      return;
    }

    try {
      const response = await stopSessionRun(sessionId);
      setState((previous) => ({
        ...previous,
        run: {
          ...previous.run,
          stopRequested: response.status === "stopping",
          statusText: response.status === "stopping" ? "Stop requested..." : previous.run.statusText,
        },
        ui: {
          errorMessage: "",
        },
      }));
      if (response.status === "stopping") {
        enqueueVoiceText("Stopped at the user's request. Please check the UI for more details.", {
          category: "status",
          allowBeyondRunLimit: true,
          prioritize: true,
          interruptMode: activeAudioRef.current ? "after_current" : "immediate",
        });
      }
    } catch (error) {
      setState((previous) => ({
        ...previous,
        ui: {
          errorMessage: error instanceof Error ? error.message : "Unable to request stop.",
        },
      }));
    }
  }

  async function uploadFiles(files: FileList | null) {
    const sessionId = activeSessionIdRef.current;
    if (!sessionId || !files?.length || state.run.isLoading) {
      return;
    }

    const uploadFilesList = Array.from(files).filter((file) => file instanceof File);
    if (!uploadFilesList.length) {
      return;
    }

    const pendingEntries: PendingUploadRecord[] = uploadFilesList.map((file, index) => ({
      id: `${Date.now()}-${index}-${Math.random().toString(36).slice(2, 8)}`,
      filename: file.name,
      originalFilename: file.name,
      sizeBytes: file.size,
      status: "queued",
    }));

    setState((previous) => ({
      ...previous,
      session: {
        ...previous.session,
        pendingUploads: [...previous.session.pendingUploads, ...pendingEntries],
      },
      ui: {
        errorMessage: "",
      },
    }));

    const failedUploadSummaries: string[] = [];

    try {
      for (let index = 0; index < uploadFilesList.length; index += 1) {
        const file = uploadFilesList[index];
        const pendingEntry = pendingEntries[index];

        setState((previous) => ({
          ...previous,
          session: {
            ...previous.session,
            pendingUploads: previous.session.pendingUploads.map((item) =>
              item.id === pendingEntry.id
                ? { ...item, status: "uploading", errorMessage: "" }
                : item
            ),
          },
        }));

        try {
          const snapshot = await uploadSessionFiles(sessionId, file);
          setState((previous) => ({
            ...applySnapshotToState(previous, snapshot),
            session: {
              ...applySnapshotToState(previous, snapshot).session,
              pendingUploads: previous.session.pendingUploads.filter((item) => item.id !== pendingEntry.id),
            },
            ui: {
              errorMessage: "",
            },
          }));
        } catch (error) {
          const uploadLabel = pendingEntry.originalFilename || pendingEntry.filename || "upload";
          const uploadErrorMessage = error instanceof Error ? error.message : "Upload failed";
          failedUploadSummaries.push(`${uploadLabel} (${uploadErrorMessage})`);
          setState((previous) => ({
            ...previous,
            session: {
              ...previous.session,
              pendingUploads: previous.session.pendingUploads.map((item) =>
                item.id === pendingEntry.id
                  ? {
                    ...item,
                    status: "failed",
                    errorMessage: uploadErrorMessage,
                  }
                  : item
              ),
            },
          }));
        }
      }

      await refreshSessionList(searchQueryRef.current);
      if (failedUploadSummaries.length) {
        setState((previous) => ({
          ...previous,
          ui: {
            errorMessage: `Some uploads failed: ${failedUploadSummaries.join(", ")}`,
          },
        }));
      }
    } catch (error) {
      setState((previous) => ({
        ...previous,
        ui: {
          errorMessage: error instanceof Error ? error.message : "Unable to upload file.",
        },
      }));
    }
  }

  function removePendingUpload(pendingUploadId: string) {
    if (!pendingUploadId) {
      return;
    }
    setState((previous) => ({
      ...previous,
      session: {
        ...previous.session,
        pendingUploads: previous.session.pendingUploads.filter((item) => item.id !== pendingUploadId),
      },
    }));
  }

  async function removeUploadedInput(uploadIndex: number) {
    const sessionId = activeSessionIdRef.current;
    if (!sessionId || state.run.isLoading || uploadIndex < 1) {
      return;
    }

    try {
      const snapshot = await deleteSessionUpload(sessionId, uploadIndex);
      setState((previous) => ({
        ...applySnapshotToState(previous, snapshot),
        ui: {
          errorMessage: "",
        },
      }));
      await refreshSessionList(searchQueryRef.current);
    } catch (error) {
      setState((previous) => ({
        ...previous,
        ui: {
          errorMessage: error instanceof Error ? error.message : "Unable to remove uploaded file.",
        },
      }));
    }
  }

  async function exportSession(format: "markdown" | "json") {
    const sessionId = activeSessionIdRef.current;
    if (!sessionId || state.run.isLoading) {
      return;
    }

    try {
      const response = await fetch(
        `/api/sessions/${encodeURIComponent(sessionId)}/export?format=${encodeURIComponent(format)}`
      );
      if (!response.ok) {
        const payload = await response.text();
        throw new Error(payload || `Export failed (${response.status})`);
      }
      const extension = format === "json" ? "json" : "md";
      await downloadResponseFile(response, `session_${sessionId.slice(0, 8)}.${extension}`);
      setState((previous) => ({
        ...previous,
        ui: {
          errorMessage: "",
        },
      }));
    } catch (error) {
      setState((previous) => ({
        ...previous,
        ui: {
          errorMessage: error instanceof Error ? error.message : "Unable to export this session.",
        },
      }));
    }
  }

  async function renameSession(sessionId: string) {
    const targetSummary = state.session.sessionSummaries.find((item) => item.sessionId === sessionId) || null;
    if (state.run.isLoading || targetSummary?.busy) {
      return;
    }

    const currentTitle = targetSummary?.title || "New chat";
    const input = window.prompt("Rename this chat:", currentTitle);
    if (input === null) {
      return;
    }

    try {
      const snapshot = await updateSession(sessionId, { title: input.trim() });
      if (sessionId === activeSessionIdRef.current) {
        setState((previous) => ({
          ...applySnapshotToState(previous, snapshot),
          ui: {
            errorMessage: "",
          },
        }));
      }
      await refreshSessionList(searchQueryRef.current);
    } catch (error) {
      setState((previous) => ({
        ...previous,
        ui: {
          errorMessage: error instanceof Error ? error.message : "Unable to rename this session.",
        },
      }));
    }
  }

  async function togglePinSession(sessionId: string, currentlyPinned: boolean) {
    const targetSummary = state.session.sessionSummaries.find((item) => item.sessionId === sessionId) || null;
    if (state.run.isLoading || targetSummary?.busy) {
      return;
    }

    try {
      const snapshot = await updateSession(sessionId, { pinned: !currentlyPinned });
      if (sessionId === activeSessionIdRef.current) {
        setState((previous) => ({
          ...applySnapshotToState(previous, snapshot),
          ui: {
            errorMessage: "",
          },
        }));
      }
      await refreshSessionList(searchQueryRef.current);
    } catch (error) {
      setState((previous) => ({
        ...previous,
        ui: {
          errorMessage: error instanceof Error ? error.message : "Unable to update pin status.",
        },
      }));
    }
  }

  async function deleteSessionById(sessionId: string) {
    const targetSummary = state.session.sessionSummaries.find((item) => item.sessionId === sessionId) || null;
    if (state.run.isLoading || targetSummary?.busy) {
      return;
    }

    const currentTitle = targetSummary?.title || "this chat";
    const confirmed = window.confirm(`Delete "${currentTitle}"? This cannot be undone.`);
    if (!confirmed) {
      return;
    }

    try {
      await deleteSession(sessionId);

      if (sessionId !== activeSessionIdRef.current) {
        await refreshSessionList(searchQueryRef.current);
        return;
      }

      const remainingSessions = (await listSessions(searchQueryRef.current)).map(mapSessionListItem);
      if (remainingSessions.length) {
        setState((previous) => ({
          ...previous,
          session: {
            ...previous.session,
            sessionSummaries: remainingSessions,
          },
        }));
        await selectSession(remainingSessions[0].sessionId);
        return;
      }

      await createNewChat();
    } catch (error) {
      setState((previous) => ({
        ...previous,
        ui: {
          errorMessage: error instanceof Error ? error.message : "Unable to delete this session.",
        },
      }));
    }
  }

  return (
    <AppStateContext.Provider
      value={{
        state,
        actions: {
          createNewChat,
          selectSession,
          setSearchQuery,
          setDraft,
          editUserMessage,
          setLiveWorkTab,
          toggleVoiceMode,
          toggleVoiceRecording,
          stopVoicePlayback,
          sendQuestion,
          rerunQuestion,
          stopActiveRun,
          uploadFiles,
          removeUploadedInput,
          removePendingUpload,
          exportSession,
          renameSession,
          togglePinSession,
          deleteSessionById,
          applyPromptTemplate,
          saveOpenAiApiKey: saveOpenAiApiKeyAction,
        },
      }}
    >
      {children}
    </AppStateContext.Provider>
  );
}

export function useAppState() {
  const value = useContext(AppStateContext);
  if (!value) {
    throw new Error("useAppState must be used inside AppStoreProvider.");
  }
  return value;
}
