import type { ApiSessionSnapshot, SocketPayload } from "../../types/api";

function buildSocketUrl(sessionId: string) {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${protocol}//${window.location.host}/api/chat/ws?session_id=${encodeURIComponent(sessionId)}`;
}

export function connectChatSocket(
  sessionId: string,
  handlers: {
    onOpen: () => void;
    onMessage: (payload: SocketPayload) => void;
    onClose: () => void;
    onError: () => void;
  }
) {
  const socket = new WebSocket(buildSocketUrl(sessionId));

  socket.addEventListener("open", handlers.onOpen);
  socket.addEventListener("close", handlers.onClose);
  socket.addEventListener("error", handlers.onError);
  socket.addEventListener("message", (event) => {
    try {
      const payload = JSON.parse(event.data) as SocketPayload;
      handlers.onMessage(payload);
    } catch {
      // Ignore malformed payloads from the stream.
    }
  });

  return socket;
}

export function extractSessionSnapshot(payload: SocketPayload): ApiSessionSnapshot | null {
  if (payload.type !== "session") {
    return null;
  }
  return payload.session;
}
