import { SessionList } from "../sessions/SessionList";
import { SessionSearch } from "../sessions/SessionSearch";
import { useAppState } from "../../store/appStore";

export function SessionSidebar() {
  const { state, actions } = useAppState();
  const { session, run } = state;

  return (
    <aside className="sidebar">
      <div className="sidebar-top">
        <p className="sidebar-title">Analytics Agent</p>
        <button
          className="new-chat-button"
          type="button"
          onClick={() => void actions.createNewChat()}
          disabled={run.isLoading}
        >
          + New chat
        </button>
      </div>

      <SessionSearch />
      <p className="sidebar-label">Conversations</p>
      <SessionList sessions={session.sessionSummaries} activeSessionId={session.sessionId} />
    </aside>
  );
}
