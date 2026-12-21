import { useState } from "react";
import { useAppState } from "../../store/appStore";
import { formatBytes, formatTimestamp, isReadableTimelineEvent } from "../../lib/constants";
import type { MessageRecord, PlotRecord, ResultProvenanceRecord, TimelineEventRecord } from "../../types/models";
import { ArtifactPreview } from "../results/ArtifactPreview";
import { PlotView } from "../plots/PlotView";

type SessionPlotRecord = PlotRecord & {
  key: string;
  plotIndex: number;
  sourceLabel: string;
};

function formatLabel(value: string) {
  return String(value || "")
    .replace(/[_-]+/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

function isExecCommandCall(event: TimelineEventRecord) {
  return event.message.trim() === "Running exec_command";
}

function isExecCommandResult(event: TimelineEventRecord) {
  return event.eventType === "tool_result" || event.message.trim().startsWith("Chunk ID:");
}

function visibleTimelineEvents(timeline: TimelineEventRecord[]) {
  let hideNextExecResult = false;

  return timeline.filter((event) => {
    if (!isReadableTimelineEvent(event)) {
      return false;
    }

    if (event.eventType === "stream") {
      return false;
    }

    if (isExecCommandCall(event)) {
      hideNextExecResult = true;
      return false;
    }

    if (hideNextExecResult && isExecCommandResult(event)) {
      hideNextExecResult = false;
      return false;
    }

    hideNextExecResult = false;
    return true;
  });
}

function displayTimelineNode(node: string) {
  const normalized = node.trim();
  if (normalized === "agent_core2") {
    return "Start";
  }
  if (normalized === "analytics") {
    return "";
  }
  return normalized;
}



function getPlotKey(plot: PlotRecord) {
  let plotJson = "";
  try {
    plotJson = JSON.stringify(plot.plotlyJson || {});
  } catch {
    plotJson = String(plot.plotlyJson || "");
  }
  return `${plot.title || ""}|${plot.tool || ""}|${plotJson}`;
}

function hashString(value: string) {
  let hash = 0;
  for (let index = 0; index < value.length; index += 1) {
    hash = ((hash << 5) - hash + value.charCodeAt(index)) | 0;
  }
  return Math.abs(hash).toString(36);
}

function collectSessionPlots(messages: MessageRecord[], latestPlots: PlotRecord[]) {
  const seen = new Set<string>();
  const sessionPlots: SessionPlotRecord[] = [];
  let assistantTurn = 0;

  messages.forEach((message) => {
    if (message.role !== "assistant") {
      return;
    }
    assistantTurn += 1;

    (message.plots || []).forEach((plot, plotIndex) => {
      const plotKey = getPlotKey(plot);
      if (seen.has(plotKey)) {
        return;
      }
      seen.add(plotKey);
      sessionPlots.push({
        ...plot,
        key: `${message.id}-${hashString(plotKey)}`,
        plotIndex,
        sourceLabel: `Turn ${assistantTurn}`,
      });
    });
  });

  latestPlots.forEach((plot, plotIndex) => {
    const plotKey = getPlotKey(plot);
    if (seen.has(plotKey)) {
      return;
    }
    seen.add(plotKey);
    sessionPlots.push({
      ...plot,
      key: `latest-result-${hashString(plotKey)}`,
      plotIndex,
      sourceLabel: "Latest result",
    });
  });

  return sessionPlots;
}


function hasProvenanceContent(provenance: ResultProvenanceRecord) {
  return Boolean(
    provenance.decision
      || provenance.decisionReason
      || provenance.diagnostics.length
      || provenance.catalogReasoning
  );
}

export function ResultsPanel() {
  const { state } = useAppState();
  const { results, run } = state;
  const latestPlots = results.lastResult?.plots ?? [];
  const plots = collectSessionPlots(state.chat.messages, latestPlots);
  const resultArtifacts = results.lastResult?.artifacts ?? [];
  const provenance = results.lastResult?.provenance;
  const selectedTables = provenance?.selectedTables ?? [];
  const selectedFilenames = new Set(
    selectedTables.map((table) => table.path.split(/[\\/]/).pop() || "").filter(Boolean)
  );
  const tableArtifacts = resultArtifacts.filter(
    (artifact) => artifact.artifactId.startsWith("table-")
  );
  const referenceTableArtifacts = resultArtifacts.filter(
    (artifact) => artifact.artifactId.startsWith("reference-table-")
  );
  const artifacts = resultArtifacts.filter(
    (artifact) => artifact.artifactId.startsWith("artifact-") && artifact.kind === "table"
      || (artifact.artifactId.startsWith("table-") && !selectedFilenames.has(artifact.filename))
  );
  const visibleTimeline = visibleTimelineEvents(run.timeline);
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({
    visualization: true,
    generatedArtifacts: true,
    provenance: true,
  });
  const shouldShow = Boolean(plots.length || artifacts.length || selectedTables.length || visibleTimeline.length || provenance || run.isLoading);
  const overviewMetrics = provenance ? [
    { label: "Tables", value: selectedTables.length ? `${selectedTables.length} selected` : "None selected" },
  ] : [];

  function toggleSection(sectionKey: string) {
    setCollapsed((previous) => ({
      ...previous,
      [sectionKey]: !previous[sectionKey],
    }));
  }

  if (!shouldShow) {
    return null;
  }

  return (
    <section className="result-inline">
      <div className={`result-block ${collapsed.referenceData ? "collapsed" : ""}`}>
        <button className="result-toggle" type="button" onClick={() => toggleSection("referenceData")} aria-expanded={!collapsed.referenceData}>
          <span className="result-label">Reference Data</span>
          <span className="result-toggle-icon" aria-hidden="true">&#9662;</span>
        </button>
        <div className="result-content">
          {!selectedTables.length ? (
            <div className="artifact-shell empty">No reference tables were selected.</div>
          ) : (
            <div className="provenance-table-list">
              {selectedTables.map((item, index) => {
                const tableArtifact = referenceTableArtifacts[index]
                  ?? (!referenceTableArtifacts.length ? tableArtifacts[index] : undefined);
                return (
                <div key={`${item.tableId}-${item.path}`} className="provenance-table-item">
                  <div className="provenance-table-row">
                    <p className="provenance-table-title">Table {index + 1} &middot; {item.tableId || "Unknown table"}</p>
                    <div className="provenance-table-badges">
                      {item.score > 0 ? (
                        <span className="provenance-table-score">{Math.round(item.score * 100)}% match</span>
                      ) : null}
                      {item.source ? <span className="provenance-table-badge">{formatLabel(item.source)}</span> : null}
                    </div>
                  </div>
                  {item.semanticDescription ? (
                    <p className="provenance-table-semantic">{item.semanticDescription}</p>
                  ) : null}
                  {item.reason ? (
                    <div className="provenance-table-detail">
                      <span className="provenance-table-detail-label">Match reason</span>
                      <p className="provenance-table-path">{item.reason}</p>
                    </div>
                  ) : null}
                  {item.path ? (
                    <div className="provenance-table-detail">
                      <span className="provenance-table-detail-label">Path</span>
                      <p className="provenance-table-path">{item.path}</p>
                    </div>
                  ) : null}
                  {tableArtifact ? (
                    <div className="artifact-preview-shell">
                      <ArtifactPreview artifact={tableArtifact} />
                    </div>
                  ) : null}
                </div>
                );
              })}
            </div>
          )}
        </div>
      </div>

      <div className={`result-block ${collapsed.generatedArtifacts ? "collapsed" : ""}`}>
        <button className="result-toggle" type="button" onClick={() => toggleSection("generatedArtifacts")} aria-expanded={!collapsed.generatedArtifacts}>
          <span className="result-label">Generated Artifacts</span>
          <span className="result-toggle-icon" aria-hidden="true">&#9662;</span>
        </button>
        <div className="result-content">
          {!artifacts.length ? (
            <div className="artifact-shell empty">Generated tables and files will appear here once the run produces them.</div>
          ) : (
            <div className="artifact-list">
              {artifacts.map((artifact) => (
                <div key={artifact.artifactId} className="artifact-card">
                  <div className="artifact-top">
                    <div className="artifact-heading">
                      <span className="artifact-kind-badge">{artifact.kind || "artifact"}</span>
                      <p className="artifact-title">{artifact.label || artifact.filename}</p>
                    </div>
                    <a className="artifact-link" href={artifact.downloadUrl} target="_blank" rel="noopener noreferrer">
                      Download
                    </a>
                  </div>
                  <div className="artifact-meta-row">
                    {artifact.sizeBytes ? <span className="artifact-meta-chip">{formatBytes(artifact.sizeBytes)}</span> : null}
                    {artifact.source ? <span className="artifact-meta-chip">{artifact.source}</span> : null}
                  </div>
                  <div className="artifact-preview-shell">
                    <ArtifactPreview artifact={artifact} />
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      <div className={`result-block ${collapsed.visualization ? "collapsed" : ""}`}>
        <button className="result-toggle" type="button" onClick={() => toggleSection("visualization")} aria-expanded={!collapsed.visualization}>
          <span className="result-label">Visualization</span>
          <span className="result-toggle-icon" aria-hidden="true">&#9662;</span>
        </button>
        <div className="result-content">
          {plots.length ? (
              <div className="plot-list">
                {plots.map((plot) => (
                  <div key={plot.key} className="plot-card">
                    <div className="plot-card-header">
                      <div>
                        <p className="plot-card-kicker">{plot.sourceLabel} &middot; Visualization {plot.plotIndex + 1}</p>
                        <p className="plot-card-title">{plot.title || plot.tool || "Generated visualization"}</p>
                      </div>
                      {plot.tool ? <span className="plot-card-tool">{plot.tool}</span> : null}
                    </div>
                    {!collapsed.visualization && <PlotView key={plot.key} plotlyJson={plot.plotlyJson} />}
                  </div>
                ))}
              </div>
          ) : (
            <div className="plot-shell empty">No visualization has been generated yet.</div>
          )}
        </div>
      </div>

      <div className={`result-block timeline-block ${collapsed.timeline ? "collapsed" : ""}`}>
        <button className="result-toggle" type="button" onClick={() => toggleSection("timeline")} aria-expanded={!collapsed.timeline}>
          <span className="result-label">Run Timeline</span>
          <span className="result-toggle-icon" aria-hidden="true">&#9662;</span>
        </button>
        <div className="result-content">
          {!visibleTimeline.length ? (
            <div className="timeline-shell empty">Live run updates will appear here during execution.</div>
          ) : (
            <div className="timeline-list timeline">
              {visibleTimeline.map((event, index) => (
                <div key={event.id} className={`timeline-item timeline-item--${event.eventType}`}>
                  <div className="timeline-rail">
                    <span className={`timeline-dot timeline-dot--${event.eventType}`}></span>
                  </div>
                  <div className="timeline-body">
                    <div className="timeline-topline">
                      <div className="timeline-topline-left">
                        <p className="timeline-step">Step {index + 1}</p>
                        {event.eventType === "agent" && (
                          <span className="timeline-badge timeline-badge--agent">agent</span>
                        )}
                        {event.eventType === "tool_call" && (
                          <span className="timeline-badge timeline-badge--tool">tool</span>
                        )}
                        {event.eventType === "tool_result" && (
                          <span className="timeline-badge timeline-badge--result">result</span>
                        )}
                      </div>
                      <p className="timeline-time">{formatTimestamp(event.timestamp)}</p>
                    </div>
                    {displayTimelineNode(event.node) ? (
                      <div className="timeline-meta">
                        <span className="timeline-node">{displayTimelineNode(event.node)}</span>
                      </div>
                    ) : null}
                    {event.message && <p className="timeline-message">{event.message}</p>}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      <div className={`result-block ${collapsed.provenance ? "collapsed" : ""}`}>
        <button className="result-toggle" type="button" onClick={() => toggleSection("provenance")} aria-expanded={!collapsed.provenance}>
          <span className="result-label">Analysis Lineage</span>
          <span className="result-toggle-icon" aria-hidden="true">&#9662;</span>
        </button>
        <div className="result-content">
          {provenance && hasProvenanceContent(provenance) ? (
            <div className="provenance-panel">
              <section className="provenance-overview-grid">
                {overviewMetrics.map((item) => (
                  <div key={item.label} className="provenance-overview-card">
                    <p className="provenance-overview-label">{item.label}</p>
                    <p className="provenance-overview-value">{item.value}</p>
                  </div>
                ))}
              </section>

              <section className="provenance-section provenance-hero">
                <div className="provenance-hero-main">
                  <div className="provenance-step-header">
                    <span className="provenance-step-number">1</span>
                    <p className="provenance-kicker">Diagnostics</p>
                  </div>
                  {provenance.diagnostics.length ? (
                    <ul className="provenance-diagnostics-list">
                      {provenance.diagnostics.map((item, i) => (
                        <li key={i} className="provenance-diagnostics-item">{item}</li>
                      ))}
                    </ul>
                  ) : (
                    <p className="provenance-summary">{provenance.decisionReason || "No decision rationale captured."}</p>
                  )}
                </div>
              </section>

            </div>
          ) : (
            <div className="provenance-shell empty">
              Analysis diagnostics and selected table lineage will appear here.
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
