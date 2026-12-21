import { ChatWorkspace } from "../components/layout/ChatWorkspace";
import { SessionSidebar } from "../components/layout/SessionSidebar";

export function AppShell() {
  return (
    <div className="app-shell">
      <SessionSidebar />
      <main className="main-shell">
        <ChatWorkspace />
      </main>
    </div>
  );
}
