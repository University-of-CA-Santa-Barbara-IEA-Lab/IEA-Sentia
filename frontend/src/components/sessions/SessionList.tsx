import { useEffect, useRef, useState } from "react";
import { useAppState } from "../../store/appStore";
import { formatRelativeTime } from "../../lib/constants";
import type { SessionSummary } from "../../types/models";

type SessionListProps = {
  sessions: SessionSummary[];
  activeSessionId: string;
};

export function SessionList({ sessions, activeSessionId }: SessionListProps) {
  const { state, actions } = useAppState();
  const { run } = state;
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const openMenuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    function handlePointerDown(event: MouseEvent) {
      if (!openMenuRef.current?.contains(event.target as Node)) {
        setOpenMenuId(null);
      }
    }

    function handleEscape(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setOpenMenuId(null);
      }
    }

    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleEscape);

    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleEscape);
    };
  }, []);

  return (
    <div className="session-list">
      {sessions.map((session) => {
        const isActive = session.sessionId === activeSessionId;
        const openDisabled = run.isLoading && !isActive;
        const actionDisabled = run.isLoading || session.busy;

        return (
          <div key={session.sessionId} className="session-row">
            <button
              type="button"
              className={`session-item-main ${isActive ? "active" : ""}`}
              onClick={() => void actions.selectSession(session.sessionId)}
              disabled={openDisabled}
            >
              <span className="session-item-title-row">
                <span className="session-item-title">{session.title}</span>
                {session.pinned ? <span className="session-flag">Pinned</span> : null}
              </span>
              <span className="session-item-preview">{session.preview}</span>
              <span className="session-item-meta">
                {[
                  formatRelativeTime(session.updatedAt || session.createdAt),
                  session.messageCount > 0 ? `${session.messageCount} msgs` : "",
                  session.busy ? "running" : "",
                  session.canRetryFailedStep ? "retry ready" : "",
                ].filter(Boolean).join(" - ") || "idle"}
              </span>
            </button>
            <div
              className="session-item-actions"
              ref={openMenuId === session.sessionId ? openMenuRef : null}
            >
              <button
                type="button"
                className={`session-menu-trigger ${openMenuId === session.sessionId ? "open" : ""}`}
                aria-label="Chat actions"
                aria-haspopup="menu"
                aria-expanded={openMenuId === session.sessionId}
                onClick={() =>
                  setOpenMenuId((current) =>
                    current === session.sessionId ? null : session.sessionId,
                  )
                }
                disabled={actionDisabled}
              >
                ⋯
              </button>
              {openMenuId === session.sessionId ? (
                <div className="session-actions-menu" role="menu" aria-label={`Actions for ${session.title}`}>
                  <button
                    type="button"
                    className="session-menu-item"
                    onClick={() => {
                      setOpenMenuId(null);
                      void actions.togglePinSession(session.sessionId, session.pinned);
                    }}
                    disabled={actionDisabled}
                    role="menuitem"
                  >
                    <span className="session-menu-item-icon" aria-hidden="true">
                      {session.pinned ? "★" : "☆"}
                    </span>
                    {session.pinned ? "Unpin" : "Pin"}
                  </button>
                  <button
                    type="button"
                    className="session-menu-item"
                    onClick={() => {
                      setOpenMenuId(null);
                      void actions.renameSession(session.sessionId);
                    }}
                    disabled={actionDisabled}
                    role="menuitem"
                  >
                    <span className="session-menu-item-icon" aria-hidden="true">
                      ✎
                    </span>
                    Rename
                  </button>
                  <button
                    type="button"
                    className="session-menu-item delete"
                    onClick={() => {
                      setOpenMenuId(null);
                      void actions.deleteSessionById(session.sessionId);
                    }}
                    disabled={actionDisabled}
                    role="menuitem"
                  >
                    <span className="session-menu-item-icon" aria-hidden="true">
                      ×
                    </span>
                    Delete
                  </button>
                </div>
              ) : null}
            </div>
          </div>
        );
      })}
    </div>
  );
}
