import { useEffect, useRef } from "react";
import { useAppState } from "../../store/appStore";
import { renderMarkdown } from "../../lib/markdown";
import { PlotView } from "../plots/PlotView";

function isFinalAnswerCompletionStatus(message: string) {
  return message.includes("Run completed")
    || message.includes("answer_user: generated streamed final answer with code interpreter");
}

function AssistantRoleLabel({
  showStopButton,
  onStop,
  disabled,
}: {
  showStopButton: boolean;
  onStop: () => void;
  disabled?: boolean;
}) {
  return (
    <div className="message-role-row">
      <div className="message-role">Assistant</div>
      {showStopButton ? (
        <button
          type="button"
          className="assistant-stop-button"
          onClick={onStop}
          disabled={disabled}
          aria-label="Stop reading"
          title="Stop reading"
        >
          Stop reading
        </button>
      ) : null}
    </div>
  );
}

export function ChatStream() {
  const { state, actions } = useAppState();
  const { chat, session, run, voice } = state;
  const messagesRef = useRef<HTMLElement | null>(null);
  const reasoningRef = useRef<HTMLDivElement | null>(null);
  const codeRef = useRef<HTMLDivElement | null>(null);
  const logsRef = useRef<HTMLDivElement | null>(null);
  const liveAssistantStatus =
    isFinalAnswerCompletionStatus(run.statusText) && chat.liveAnswer
      ? "Drafting final answer..."
      : (run.statusText || "Preparing request...");

  useEffect(() => {
    if (!run.isLoading || !messagesRef.current) {
      return;
    }
    messagesRef.current.scrollTop = messagesRef.current.scrollHeight;
  }, [
    run.isLoading,
    run.statusText,
    chat.liveAnswer,
    chat.livePhases,
    chat.streamingReasoning,
    chat.liveCode,
    chat.liveLogs,
  ]);

  useEffect(() => {
    if (chat.liveWorkTab === "reasoning" && reasoningRef.current) {
      reasoningRef.current.scrollTop = reasoningRef.current.scrollHeight;
    }
  }, [chat.liveWorkTab, chat.streamingReasoning]);

  useEffect(() => {
    if (chat.liveWorkTab === "code" && codeRef.current) {
      codeRef.current.scrollTop = codeRef.current.scrollHeight;
    }
  }, [chat.liveWorkTab, chat.liveCode]);

  useEffect(() => {
    if (chat.liveWorkTab === "logs" && logsRef.current) {
      logsRef.current.scrollTop = logsRef.current.scrollHeight;
    }
  }, [chat.liveWorkTab, chat.liveLogs]);

  if (session.bootstrapping) {
    return (
      <section className="messages">
        <article className="message assistant">
          <AssistantRoleLabel showStopButton={voice.enabled} onStop={actions.stopVoicePlayback} disabled />
          <div className="message-body">Loading conversation...</div>
        </article>
      </section>
    );
  }

  if (!chat.messages.length) {
    return (
      <section className="messages">
        <article className="message assistant">
          <AssistantRoleLabel showStopButton={voice.enabled} onStop={actions.stopVoicePlayback} />
          <div className="message-body">Start a new analytics conversation by asking a question.</div>
        </article>
      </section>
    );
  }

  return (
    <section className="messages" ref={messagesRef}>
      {chat.messages.map((message) => (
        <article key={message.id} className={`message ${message.role === "assistant" ? "assistant" : "user"}`}>
          {message.role === "assistant" ? (
            <AssistantRoleLabel showStopButton={voice.enabled} onStop={actions.stopVoicePlayback} />
          ) : (
            <div className="message-role">You</div>
          )}
          {message.role === "assistant" ? (
            <div
              className="message-body markdown-content"
              dangerouslySetInnerHTML={{ __html: renderMarkdown(message.content) }}
            />
          ) : (
            <div className="message-body">{message.content}</div>
          )}
          {message.role === "assistant" && message.plots.length ? (
            <div className="message-inline-plot-list">
              {message.plots.map((plot, index) => (
                <div key={`${plot.title || plot.tool || "plot"}-${index}`} className="message-inline-plot-card">
                  <div className="message-inline-plot">
                    <PlotView plotlyJson={plot.plotlyJson} />
                  </div>
                </div>
              ))}
            </div>
          ) : null}
          {message.role === "user" ? (
            <div className="message-actions">
              <button
                type="button"
                className="message-action-button"
                aria-label="Edit message"
                title="Edit message"
                onClick={() => actions.editUserMessage(message.content)}
                disabled={run.isLoading}
              >
                <span className="message-action-icon" aria-hidden="true">✎</span>
              </button>
              <button
                type="button"
                className="message-action-button"
                aria-label="Rerun message"
                title="Rerun message"
                onClick={() => void actions.rerunQuestion(message.content)}
                disabled={run.isLoading}
              >
                <span className="message-action-icon" aria-hidden="true">↻</span>
              </button>
            </div>
          ) : null}
        </article>
      ))}
      {run.isLoading ? (
        <article className="message assistant pending live-stream-message">
          <AssistantRoleLabel showStopButton={voice.enabled} onStop={actions.stopVoicePlayback} />
          <p className="live-assistant-status">{liveAssistantStatus}</p>
          {chat.liveAnswer ? (
            <div
              className="message-body markdown-content live-assistant-answer"
              dangerouslySetInnerHTML={{ __html: renderMarkdown(chat.liveAnswer) }}
            />
          ) : (
            <div className="message-body live-assistant-answer">Thinking...</div>
          )}
          {chat.livePhases.length ? (
            <div className="live-assistant-progress">
              {chat.livePhases.map((phase) => (
                <div key={phase.id} className="live-phase-row">
                  <span className="live-phase-dot" aria-hidden="true"></span>
                  <span className="live-phase-text">{phase.text}</span>
                </div>
              ))}
            </div>
          ) : null}
          <details className="live-work-card" open>
            <summary className="live-work-summary">
              <span className="live-work-summary-copy">
                <span className="live-work-title">Live Work</span>
                <span className="live-work-subtitle">Reasoning, code, and logs</span>
              </span>
            </summary>
            <div className="live-work-body">
              <div className="live-work-tabs">
                <button
                  type="button"
                  className={`live-work-tab ${chat.liveWorkTab === "reasoning" ? "active" : ""}`}
                  onClick={() => actions.setLiveWorkTab("reasoning")}
                >
                  Reasoning
                </button>
                <button
                  type="button"
                  className={`live-work-tab ${chat.liveWorkTab === "code" ? "active" : ""}`}
                  onClick={() => actions.setLiveWorkTab("code")}
                >
                  Code
                </button>
                <button
                  type="button"
                  className={`live-work-tab ${chat.liveWorkTab === "logs" ? "active" : ""}`}
                  onClick={() => actions.setLiveWorkTab("logs")}
                >
                  Logs
                </button>
              </div>
              <div className="live-work-panels">
                <section className={`live-work-section ${chat.liveWorkTab === "reasoning" ? "active" : ""}`}>
                  <div className="live-work-section-header">
                    <p className="live-work-section-title">Reasoning</p>
                    <span className="live-work-section-meta">Markdown</span>
                  </div>
                  {chat.streamingReasoning ? (
                    <div
                      ref={reasoningRef}
                      className="live-work-content markdown-content"
                      dangerouslySetInnerHTML={{ __html: renderMarkdown(chat.streamingReasoning) }}
                    />
                  ) : (
                    <div ref={reasoningRef} className="live-work-content markdown-content">
                      Reasoning will appear here as it streams.
                    </div>
                  )}
                </section>
                <section className={`live-work-section ${chat.liveWorkTab === "code" ? "active" : ""}`}>
                  <div className="live-work-section-header">
                    <p className="live-work-section-title">Code</p>
                    <span className="live-work-section-meta">Python</span>
                  </div>
                  <div ref={codeRef} className="live-work-content code">
                    {chat.liveCode
                      ? chat.liveCode.replace(/\\n/g, "\n").replace(/\\t/g, "\t").replace(/\\\\/g, "\\")
                      : "Code interpreter steps will appear here."}
                  </div>
                </section>
                <section className={`live-work-section ${chat.liveWorkTab === "logs" ? "active" : ""}`}>
                  <div className="live-work-section-header">
                    <p className="live-work-section-title">Logs</p>
                    <span className="live-work-section-meta">stdout</span>
                  </div>
                  <div ref={logsRef} className="live-work-content logs">
                    {chat.liveLogs || "Interpreter output logs will appear here."}
                  </div>
                </section>
              </div>
            </div>
          </details>
        </article>
      ) : null}
    </section>
  );
}
