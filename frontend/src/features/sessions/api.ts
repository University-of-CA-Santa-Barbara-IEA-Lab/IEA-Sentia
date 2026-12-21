import type {
  ApiDeleteSessionResponse,
  ApiAppConfigStatus,
  ApiChatResult,
  ApiSessionListItem,
  ApiSessionSnapshot,
  ApiStopResponse,
  PromptTemplatePayload,
  ApiSandboxWarmupStatus,
} from "../../types/api";

function describeErrorDetail(detail: unknown): string {
  if (typeof detail === "string") {
    return detail;
  }
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => describeErrorDetail(item))
      .filter((item) => item.trim());
    return messages.join("; ");
  }
  if (detail && typeof detail === "object") {
    if ("msg" in detail && typeof detail.msg === "string") {
      const detailRecord = detail as { loc?: unknown; msg: string };
      const location = Array.isArray(detailRecord.loc)
        ? detailRecord.loc.join(".")
        : "";
      return location ? `${location}: ${detailRecord.msg}` : detailRecord.msg;
    }
    try {
      return JSON.stringify(detail);
    } catch {
      return "Unexpected error response.";
    }
  }
  return "";
}

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  const payloadText = await response.text();
  let payload: T | { detail?: unknown } | null = null;

  if (payloadText) {
    try {
      payload = JSON.parse(payloadText) as T | { detail?: unknown };
    } catch {
      if (!response.ok) {
        const fallbackMessage = payloadText.trim() || `Request failed (${response.status})`;
        throw new Error(fallbackMessage);
      }
      throw new Error("Server returned invalid JSON.");
    }
  }

  if (!response.ok) {
    const detail =
      payload && typeof payload === "object" && "detail" in payload
        ? (describeErrorDetail(payload.detail) || `Request failed (${response.status})`)
        : `Request failed (${response.status})`;
    throw new Error(detail);
  }

  return payload as T;
}

export function listSessions(searchQuery = "") {
  const trimmed = searchQuery.trim();
  const url = trimmed ? `/api/sessions?q=${encodeURIComponent(trimmed)}` : "/api/sessions";
  return fetchJson<ApiSessionListItem[]>(url);
}

export function createSession() {
  return fetchJson<ApiSessionSnapshot>("/api/sessions", { method: "POST" });
}

export function getSession(sessionId: string) {
  return fetchJson<ApiSessionSnapshot>(`/api/sessions/${encodeURIComponent(sessionId)}`);
}

export function sendChatQuestion(sessionId: string, question: string) {
  return fetchJson<ApiChatResult>("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      session_id: sessionId,
      question,
    }),
  });
}

export function stopSessionRun(sessionId: string) {
  return fetchJson<ApiStopResponse>(`/api/sessions/${encodeURIComponent(sessionId)}/stop`, {
    method: "POST",
  });
}

export function uploadSessionFiles(sessionId: string, file: File) {
  const payload = new FormData();
  payload.append("file", file);

  return fetchJson<ApiSessionSnapshot>(`/api/sessions/${encodeURIComponent(sessionId)}/uploads`, {
    method: "POST",
    body: payload,
  });
}

export function deleteSessionUpload(sessionId: string, uploadIndex: number) {
  return fetchJson<ApiSessionSnapshot>(
    `/api/sessions/${encodeURIComponent(sessionId)}/uploads/${uploadIndex}`,
    {
      method: "DELETE",
    }
  );
}

export function updateSession(
  sessionId: string,
  payload: { title?: string; pinned?: boolean }
) {
  return fetchJson<ApiSessionSnapshot>(`/api/sessions/${encodeURIComponent(sessionId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function deleteSession(sessionId: string) {
  return fetchJson<ApiDeleteSessionResponse>(`/api/sessions/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
  });
}

export function getAppConfig() {
  return fetchJson<ApiAppConfigStatus>("/api/config");
}

export function getSandboxStatus() {
  return fetchJson<ApiSandboxWarmupStatus>("/api/sandbox/status");
}

export function startSandboxWarmup() {
  return fetchJson<ApiSandboxWarmupStatus>("/api/sandbox/warmup", { method: "POST" });
}

export function saveOpenAiApiKey(openaiApiKey: string) {
  return fetchJson<ApiAppConfigStatus>("/api/config", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ openai_api_key: openaiApiKey }),
  });
}

export async function listPromptTemplates() {
  const response = await fetch("/static/prompt_templates.json", { cache: "no-store" });
  if (!response.ok) {
    throw new Error(`Prompt template file unavailable (${response.status})`);
  }
  const payload = (await response.json()) as
    | PromptTemplatePayload[]
    | { templates?: PromptTemplatePayload[] };
  return Array.isArray(payload) ? payload : Array.isArray(payload.templates) ? payload.templates : [];
}
