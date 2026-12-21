import { useEffect, useState } from "react";

import { PlotView } from "../plots/PlotView";
import type { ArtifactRecord } from "../../types/models";

const MAX_ARTIFACT_PREVIEW_CACHE_ENTRIES = 120;

type TablePreview = {
  headers: string[];
  rows: string[][];
};

type ArtifactPreviewState =
  | { status: "idle" | "loading" }
  | { status: "error"; message: string }
  | { status: "table"; preview: TablePreview }
  | { status: "plot"; plotlyJson: Record<string, unknown> };

type CachedArtifactPreviewPayload =
  | { status: "error"; message: string }
  | { status: "table"; preview: TablePreview }
  | { status: "plot"; plotlyJson: Record<string, unknown> };

type CachedArtifactPreviewState = CachedArtifactPreviewPayload & {
  updatedAt: number;
};

const artifactPreviewCache: Record<string, CachedArtifactPreviewState> = {};

function pruneArtifactPreviewCache() {
  const cacheKeys = Object.keys(artifactPreviewCache);
  if (cacheKeys.length <= MAX_ARTIFACT_PREVIEW_CACHE_ENTRIES) {
    return;
  }

  const overflowCount = cacheKeys.length - MAX_ARTIFACT_PREVIEW_CACHE_ENTRIES;
  const sortedEntries = cacheKeys
    .map((cacheKey) => ({
      cacheKey,
      updatedAt: Number(artifactPreviewCache[cacheKey]?.updatedAt || 0),
    }))
    .sort((left, right) => left.updatedAt - right.updatedAt);

  for (let index = 0; index < overflowCount; index += 1) {
    delete artifactPreviewCache[sortedEntries[index].cacheKey];
  }
}

function getArtifactPreviewCacheKey(artifact: ArtifactRecord) {
  return [
    artifact.kind,
    artifact.downloadUrl,
    artifact.artifactId,
    artifact.filename,
    artifact.sizeBytes,
  ].map((part) => String(part || "")).join(":");
}

function setArtifactPreviewCacheEntry(cacheKey: string, cacheEntry: CachedArtifactPreviewPayload) {
  if (!cacheKey) {
    return;
  }

  artifactPreviewCache[cacheKey] = {
    ...cacheEntry,
    updatedAt: Date.now(),
  };
  pruneArtifactPreviewCache();
}

function getArtifactPreviewCacheEntry(cacheKey: string) {
  if (!cacheKey || !artifactPreviewCache[cacheKey]) {
    return null;
  }

  artifactPreviewCache[cacheKey].updatedAt = Date.now();
  return artifactPreviewCache[cacheKey];
}

function shouldPreviewArtifact(kind: string) {
  return kind === "table" || kind === "plot_json" || kind === "uploaded_input";
}

function parseCsvPreview(rawText: string, maxRows = 6, maxCols = 8): TablePreview {
  const text = String(rawText || "");
  const rows: string[][] = [];
  let currentCell = "";
  let currentRow: string[] = [];
  let inQuotes = false;

  for (let index = 0; index < text.length; index += 1) {
    const char = text[index];
    const nextChar = text[index + 1];

    if (char === "\"") {
      if (inQuotes && nextChar === "\"") {
        currentCell += "\"";
        index += 1;
      } else {
        inQuotes = !inQuotes;
      }
      continue;
    }

    if (!inQuotes && (char === "," || char === "\n" || char === "\r")) {
      currentRow.push(currentCell);
      currentCell = "";

      if (char === ",") {
        continue;
      }

      if (char === "\r" && nextChar === "\n") {
        index += 1;
      }
      rows.push(currentRow);
      currentRow = [];
      if (rows.length >= maxRows + 1) {
        break;
      }
      continue;
    }

    currentCell += char;
  }

  if (rows.length < maxRows + 1 && (currentCell.length || currentRow.length)) {
    currentRow.push(currentCell);
    rows.push(currentRow);
  }

  if (!rows.length) {
    return { headers: [], rows: [] };
  }

  const maxWidth = Math.min(
    maxCols,
    rows.reduce((acc, row) => Math.max(acc, row.length), 0)
  );
  const padded = rows.map((row) => {
    const normalized = [...row];
    while (normalized.length < maxWidth) {
      normalized.push("");
    }
    return normalized.slice(0, maxWidth);
  });

  const [headers, ...dataRows] = padded;
  return {
    headers,
    rows: dataRows.slice(0, maxRows),
  };
}

export function ArtifactPreview({ artifact }: { artifact: ArtifactRecord }) {
  const [previewState, setPreviewState] = useState<ArtifactPreviewState>({ status: "idle" });

  useEffect(() => {
    if (!shouldPreviewArtifact(artifact.kind)) {
      setPreviewState({ status: "error", message: "Preview not supported for this artifact type." });
      return;
    }

    const cacheKey = getArtifactPreviewCacheKey(artifact);
    const cachedState = getArtifactPreviewCacheEntry(cacheKey);
    if (cachedState) {
      setPreviewState(cachedState);
      return;
    }

    let cancelled = false;
    setPreviewState({ status: "loading" });

    async function loadPreview() {
      try {
        const response = await fetch(artifact.downloadUrl);
        if (!response.ok) {
          throw new Error(`Preview request failed (${response.status})`);
        }

        if (artifact.kind === "table" || artifact.kind === "uploaded_input") {
          const text = await response.text();
          if (!cancelled) {
            const nextState = { status: "table" as const, preview: parseCsvPreview(text) };
            setArtifactPreviewCacheEntry(cacheKey, nextState);
            setPreviewState(nextState);
          }
          return;
        }

        if (artifact.kind === "plot_json") {
          const plotlyJson = await response.json();
          if (!cancelled) {
            const nextState = {
              status: "plot",
              plotlyJson: plotlyJson && typeof plotlyJson === "object" ? plotlyJson : {},
            } as const;
            setArtifactPreviewCacheEntry(cacheKey, nextState);
            setPreviewState(nextState);
          }
          return;
        }

        if (!cancelled) {
          const nextState = { status: "error" as const, message: "Preview not supported for this artifact type." };
          setArtifactPreviewCacheEntry(cacheKey, nextState);
          setPreviewState(nextState);
        }
      } catch (error) {
        if (!cancelled) {
          const nextState = {
            status: "error",
            message: error instanceof Error ? error.message : "Preview unavailable.",
          } as const;
          setArtifactPreviewCacheEntry(cacheKey, nextState);
          setPreviewState(nextState);
        }
      }
    }

    void loadPreview();
    return () => {
      cancelled = true;
    };
  }, [artifact.artifactId, artifact.downloadUrl, artifact.filename, artifact.kind, artifact.sizeBytes]);

  if (previewState.status === "loading" || previewState.status === "idle") {
    return <p className="artifact-preview-empty">Loading preview...</p>;
  }

  if (previewState.status === "error") {
    return <p className="artifact-preview-empty">{previewState.message}</p>;
  }

  if (previewState.status === "plot") {
    return <PlotView plotlyJson={previewState.plotlyJson} compact />;
  }

  if (previewState.status !== "table") {
    return <p className="artifact-preview-empty">Preview unavailable.</p>;
  }

  const tablePreview = previewState.preview;
  const { headers, rows } = tablePreview;
  if (!headers.length) {
    return <p className="artifact-preview-empty">Preview unavailable.</p>;
  }

  return (
    <div className="artifact-preview-table-wrap">
      <table className="artifact-table-preview">
        <thead>
          <tr>
            {headers.map((header: string, index: number) => (
              <th key={`${header}-${index}`}>{header || "(blank)"}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.length ? (
            rows.map((row: string[], rowIndex: number) => (
              <tr key={`row-${rowIndex}`}>
                {row.map((cell: string, cellIndex: number) => (
                  <td key={`cell-${rowIndex}-${cellIndex}`}>{cell}</td>
                ))}
              </tr>
            ))
          ) : (
            <tr>
              <td colSpan={headers.length || 1}>(No data rows)</td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}
