import { useAppState } from "../../store/appStore";
import { useRef } from "react";

export function Composer() {
  const { state, actions } = useAppState();
  const { chat, run, session, voice, config } = state;
  const uploadInputRef = useRef<HTMLInputElement | null>(null);

  return (
    <form
      className="composer"
      onSubmit={(event) => {
        event.preventDefault();
        void actions.sendQuestion();
      }}
    >
      {chat.promptTemplates.length ? (
        <div className="prompt-template-bar">
          <p className="prompt-template-label">Prompt Templates</p>
          <div className="prompt-template-list">
            {chat.promptTemplates.map((template) => (
              <button
                key={template.id}
                type="button"
                className="prompt-template-btn"
                onClick={() => actions.applyPromptTemplate(template.prompt)}
                disabled={run.isLoading || session.bootstrapping}
              >
                {template.label}
              </button>
            ))}
          </div>
        </div>
      ) : null}
      <textarea
        id="question"
        className="composer-input"
        value={chat.draft}
        onChange={actions.setDraft}
        placeholder="Compare RMA vs non-RMA softbin counts for SLT1."
        disabled={run.isLoading || session.bootstrapping}
      />
      {session.uploadedInputs.length || session.pendingUploads.length ? (
        <div className="uploaded-input-list">
          {session.pendingUploads.map((item) => {
            const isUploading = item.status === "uploading";
            const isFailed = item.status === "failed";
            const statusLabel = isFailed
              ? (String(item.errorMessage || "").trim() || "Upload failed")
              : (isUploading ? "Uploading..." : (item.sizeBytes ? `${Math.round(item.sizeBytes / 1024)} KB` : "Queued"));

            return (
              <div
                key={item.id}
                className={`uploaded-input-chip pending-upload-chip${isUploading ? " is-uploading" : ""}${isFailed ? " is-failed" : ""}`}
              >
                <strong>{item.originalFilename}</strong>
                <span>{statusLabel}</span>
                <button
                  type="button"
                  className="uploaded-input-remove"
                  onClick={() => actions.removePendingUpload(item.id)}
                  disabled={isUploading}
                  aria-label="Remove pending upload"
                >
                  x
                </button>
              </div>
            );
          })}
          {session.uploadedInputs.map((item, index) => (
            <div key={`${item.filename}-${index}`} className="uploaded-input-chip">
              <strong>{item.originalFilename}</strong>
              <span>{item.sizeBytes ? `${Math.round(item.sizeBytes / 1024)} KB` : "Uploaded"}</span>
              <button
                type="button"
                className="uploaded-input-remove"
                onClick={() => void actions.removeUploadedInput(index + 1)}
                disabled={run.isLoading}
                aria-label="Remove uploaded file"
              >
                x
              </button>
            </div>
          ))}
        </div>
      ) : null}
      <input
        ref={uploadInputRef}
        type="file"
        className="hidden-file-input"
        multiple
        accept=".csv,text/csv,.tsv,.txt,.json,.xlsx,.xls"
        onChange={(event) => {
          void actions.uploadFiles(event.target.files);
          event.target.value = "";
        }}
      />
      <div className="composer-actions">
        <div className="form-actions-left">
          <button
            type="button"
            className="upload-button"
            onClick={() => uploadInputRef.current?.click()}
            disabled={run.isLoading || session.bootstrapping}
            aria-label="Upload file"
            title="Upload file"
          >
            <span aria-hidden="true">+</span>
          </button>
          {voice.enabled ? (
            <>
              <button
                type="button"
                className={`mic-button ${voice.isRecording ? "recording" : ""}`}
                onClick={() => void actions.toggleVoiceRecording()}
                disabled={run.isLoading || session.bootstrapping}
              >
                {voice.isRecording ? "Stop Mic" : "Talk"}
              </button>
              <span className="voice-disclosure">AI voice replies are enabled.</span>
            </>
          ) : null}
        </div>
        <div className="form-actions-right">
          <button
            id="submit-button"
            type="submit"
            disabled={run.isLoading || session.bootstrapping || !chat.draft.trim() || !run.socketConnected || !config.openaiApiKeyConfigured}
          >
            Send
          </button>
          {run.isLoading ? (
            <button
              type="button"
              className="stop-button"
              onClick={() => void actions.stopActiveRun()}
              disabled={run.stopRequested}
            >
              {run.stopRequested ? "Stopping..." : "Stop"}
            </button>
          ) : null}
        </div>
      </div>
    </form>
  );
}
