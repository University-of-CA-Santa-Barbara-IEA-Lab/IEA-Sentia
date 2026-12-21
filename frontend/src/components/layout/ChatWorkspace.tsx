import { ChatStream } from "../chat/ChatStream";
import { Composer } from "../composer/Composer";
import { ResultsPanel } from "./ResultsPanel";
import { useAppState } from "../../store/appStore";
import { useState } from "react";

export function ChatWorkspace() {
  const { state, actions } = useAppState();
  const { session, run, ui, voice, config } = state;
  const [showSettings, setShowSettings] = useState(false);
  const [apiKeyDraft, setApiKeyDraft] = useState("");
  const closeSettings = () => {
    setApiKeyDraft("");
    setShowSettings(false);
  };
  const submitApiKey = async () => {
    const saved = await actions.saveOpenAiApiKey(apiKeyDraft);
    if (saved) {
      setApiKeyDraft("");
      setShowSettings(false);
    }
  };

  return (
    <section className="chat-section">
      <header className="chat-header">
        <h1>IEA-Sentia: Semiconductor Analytics Copilot</h1>
        <div className="chat-header-actions">
          <button
            type="button"
            className={`settings-button ${config.openaiApiKeyConfigured ? "" : "needs-key"}`}
            onClick={() => setShowSettings(true)}
          >
            {config.openaiApiKeyConfigured ? "API Key Set" : "Add API Key"}
          </button>
          <button
            type="button"
            className={`voice-mode-button ${voice.enabled ? "active" : ""}`}
            onClick={actions.toggleVoiceMode}
          >
            {voice.enabled ? "Voice On" : "Voice Off"}
          </button>
          <button
            type="button"
            className="export-button"
            onClick={() => void actions.exportSession("markdown")}
            disabled={!session.sessionId || run.isLoading}
          >
            Export Markdown
          </button>
          <button
            type="button"
            className="export-button"
            onClick={() => void actions.exportSession("json")}
            disabled={!session.sessionId || run.isLoading}
          >
            Export JSON
          </button>
        </div>
      </header>

      {!config.openaiApiKeyConfigured ? (
        <div className="setup-banner">
          <div>
            <p className="setup-banner-title">OpenAI API key required</p>
            <p className="setup-banner-text">
              Add your own key to use chat, voice, and agent analysis on this computer.
            </p>
          </div>
          <button type="button" className="setup-banner-button" onClick={() => setShowSettings(true)}>
            Add key
          </button>
        </div>
      ) : null}

      {ui.errorMessage ? <div className="error-banner">{ui.errorMessage}</div> : null}

      <ChatStream />
      {run.statusText ? (
        <div className="status-card">
          <div className="spinner" aria-hidden="true"></div>
          <div>
            <p className="status-label">Agent running</p>
            <p className="status-text">{run.statusText}</p>
          </div>
        </div>
      ) : null}
      <ResultsPanel />
      <Composer />
      {showSettings ? (
        <div className="modal-backdrop" role="presentation" onMouseDown={closeSettings}>
          <div
            className="settings-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="settings-title"
            onMouseDown={(event) => event.stopPropagation()}
          >
            <div className="settings-modal-header">
              <div>
                <h2 id="settings-title">OpenAI API Key</h2>
                <p>
                  {config.openaiApiKeyConfigured
                    ? `Current key: ${config.openaiApiKeyHint || "configured"}`
                    : "Each user needs to provide their own key before using the app."}
                </p>
              </div>
              <button type="button" className="settings-close-button" onClick={closeSettings} aria-label="Close settings">
                x
              </button>
            </div>
            <label className="settings-field">
              <span>API key</span>
              <input
                type="password"
                value={apiKeyDraft}
                onChange={(event) => setApiKeyDraft(event.target.value)}
                placeholder="sk-..."
                autoFocus
              />
            </label>
            <div className="settings-modal-actions">
              <button type="button" className="export-button" onClick={closeSettings}>
                Cancel
              </button>
              <button
                type="button"
                id="submit-button"
                onClick={() => void submitApiKey()}
                disabled={config.isSaving || !apiKeyDraft.trim()}
              >
                {config.isSaving ? "Saving..." : "Save Key"}
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </section>
  );
}
