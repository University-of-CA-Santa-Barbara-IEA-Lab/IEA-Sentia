import { useEffect, useRef } from "react";

type PlotViewProps = {
  plotlyJson: Record<string, unknown>;
  compact?: boolean;
};

export function PlotView({ plotlyJson, compact = false }: PlotViewProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const container = containerRef.current;
    if (!container || !plotlyJson || !Object.keys(plotlyJson).length) {
      return;
    }

    let cancelled = false;
    let loadedPlotly: { react: typeof import("plotly.js-dist-min"); purge: (target: HTMLElement) => void } | null = null;

    void import("plotly.js-dist-min").then((plotlyModule) => {
      if (cancelled) {
        return;
      }
      const plotly = plotlyModule.default ?? plotlyModule;
      loadedPlotly = plotly;
      return plotly.react(
        container,
        (plotlyJson.data as unknown[]) || [],
        {
          ...((plotlyJson.layout as Record<string, unknown>) || {}),
          autosize: true,
          width: null,
          height: compact ? 220 : 360,
          margin: {
            l: compact ? 30 : 44,
            r: compact ? 12 : 20,
            t: compact ? 28 : 40,
            b: compact ? 28 : 44,
            ...((((plotlyJson.layout as Record<string, unknown>) || {}).margin as Record<string, unknown>) || {}),
          },
        },
        {
          responsive: true,
          staticPlot: compact,
          displaylogo: false,
          displayModeBar: !compact,
        }
      );
    });

    return () => {
      cancelled = true;
      if (loadedPlotly) {
        loadedPlotly.purge(container);
      }
    };
  }, [compact, plotlyJson]);

  return <div ref={containerRef} className={`plot-view ${compact ? "compact" : ""}`} />;
}
