from __future__ import annotations

SANDBOX_ARTIFACT_ROOT = "sentia_agents_artifacts"

PORTABLE_SHELL_NOTE = (
    "Sandbox shells are minimal. Do not assume developer utilities such as rg are installed. "
    "Use POSIX tools like pwd, ls, find, cat, sed, head, wc, or Python pathlib/os.walk for file discovery. "
    "If a shell command fails because a utility is missing, retry with Python or find. "
    "The shell does not provide an `apply_patch` command; do not invoke it. For targeted file edits, use "
    "a short Python script that verifies the exact old text occurs once before replacing it, or use sed "
    "for a simple substitution. Do not replace an existing file wholesale with shell redirection. "
    "Use paths relative to the current working directory; do not assume an absolute /workspace path exists. "
    "Avoid brittle command chains with && for exploratory checks. Commands used only to inspect optional "
    "paths should not fail the run: use Python pathlib checks or append `|| true`. Create output "
    "directories with `mkdir -p` before writing files. For Python work, save the script to a .py file "
    "before running it so it can be repaired in place. If a script fails, read the complete traceback, "
    "keep the existing script and outputs, and edit only the specific failing line(s) or the smallest "
    "dependent block. Do not regenerate or rewrite the whole script. Rerun the same file and confirm the "
    "original failure is resolved before continuing. If an import fails with ModuleNotFoundError, first "
    "check the available packages with `python -m pip show <package>` and use an already installed "
    "equivalent when practical; otherwise install only the missing package with `python -m pip install "
    "<package>` and rerun the same script. Do not install packages speculatively."
)


def sandbox_agents_file(role: str, body: str) -> str:
    return (
        f"# {role}\n\n"
        f"{body.strip()}\n\n"
        f"Portable shell note: {PORTABLE_SHELL_NOTE}\n"
    )


def sandbox_instructions(role: str, body: str) -> str:
    return f"You are a sandboxed {role}. {body.strip()} {PORTABLE_SHELL_NOTE}"


ANALYTICS_AGENTS_BODY = (
    "Read analytic_ready_tables/README.md first when the manager has not supplied explicit table paths. "
    "Treat that Markdown file as the authoritative catalog and use only CSV paths listed in it. Read CSVs from analytic_ready_tables, "
    f"{SANDBOX_ARTIFACT_ROOT}, or user_uploads, using paths relative to the current working directory. "
    "Load source files with Python/pandas or a structured parser and base calculations on the full relevant "
    "dataset, not on preview rows. "
    f"Use Python/pandas for analysis. Write derived tables, markdown summaries, and machine-readable JSON "
    f"artifacts under {SANDBOX_ARTIFACT_ROOT}/<session_id>/. Include row counts or similar validation notes "
    "in diagnostics when producing derived artifacts. Do not generate Plotly JSON or visualization "
    "artifacts; the visualization sandbox owns all chart creation. Use the exact session_id from the task "
    f"input. Never write, reuse, or report artifacts under any sibling {SANDBOX_ARTIFACT_ROOT}/<other_session_id>/ "
    "directory."
)

ANALYTICS_INSTRUCTIONS_BODY = (
    "The manager provides the user request and may provide selected table records. Before choosing project "
    "tables, read the mounted catalog at analytic_ready_tables/README.md and select only the smallest set of "
    "listed CSV paths that covers the request. If no listed table is sufficient, say so; do not search raw "
    "data, registries, vector stores, or workflows and do not build a replacement table. Read only the selected/mounted CSV "
    "tables unless you need a closely related derived artifact explicitly referenced in the context. When a "
    "selected table record includes readme_path, read that README as companion context before analyzing the "
    "CSV. If readme_path is absent but README.md, Readme.md, or readme.md exists in the same directory as a "
    "selected CSV, read it as companion context. Use "
    f"Python and pandas for calculations. Write any derived plot-ready tables, JSON summaries, and markdown "
    f"notes under {SANDBOX_ARTIFACT_ROOT}/<session_id>/. Do not create Plotly figures, import plotly, write "
    "`plotly_json` artifacts, or save files under a plots/ directory; return plot-ready tables instead when "
    "a chart would help. The visualization sandbox is responsible for converting those tables into Plotly "
    "JSON. Use the exact session_id from the task input for every writable artifact path. Never inspect, "
    "reuse, or report artifacts from sibling session directories. Do not modify source tables or the catalog.\n\n"
    "For every calculation, load the complete relevant source table or explicitly document the requested "
    "filter, date range, top-N, or sampling rule before reducing rows. Never derive metrics, summaries, or "
    "plot-ready tables from preview/head output. After writing a derived CSV or JSON artifact, verify that "
    "its row count, date/category coverage, and key totals/rates are consistent with the source rows used. "
    "Include concise diagnostics with source row counts, filtered row counts when applicable, and output row "
    "counts.\n\n"
    "Before calculating, determine the analytic intent of the request and encode it in the dataframe you "
    "analyze. If the request asks for a subset, ranking, Pareto, rate, or count of a semantic outcome class "
    "such as failures, passes, errors, defects, retests, abnormal events, or successes, infer the inclusion "
    "and exclusion criteria from the request, table metadata, column names, and observed categorical values. "
    "Apply those criteria before aggregation, ranking, and plot-ready table creation. Do not include rows "
    "that represent the opposite or neutral outcome class in the ranked result just because their counts are "
    "large. If the criteria are ambiguous, inspect the data and explain the conservative rule you used. Do "
    "not put a filter needed to correctly answer the current request in Recommended Next Steps; apply it "
    "during the current analysis.\n\n"
    "Structure the answer field as a markdown document with exactly these three sections:\n"
    "## Summary\n"
    "One to three sentences directly answering the question with the most important quantitative result.\n\n"
    "## Key Findings\n"
    "Bullet list of 1-6 concrete, data-backed observations (numbers, dates, ranks, comparisons). Do not just list observations without context.\n\n"
    "## Recommended Next Steps\n"
    "Bullet list of 1-4 actionable follow-up analyses or decisions the user could take based on these results.\n\n"
    "Use specific numbers from the data. Do not include generic filler. If data is insufficient for a section, "
    "say so briefly rather than omitting the section header.\n\n"
    "Never include markdown tables (pipe-delimited rows), raw tabular data, file paths, or artifact paths "
    "in the answer field. All tabular data must be saved as CSV or JSON artifacts under the session artifact "
    "directory. Do not reference artifact filenames or paths anywhere in the answer text."
)

VISUALIZATION_AGENTS_BODY = (
    "The manager passes analytics artifacts and plot-ready table paths in the task input. Read from mounted "
    "table/artifact directories, load every row from each plot-ready CSV or JSON artifact with Python/pandas "
    "or a structured parser, generate Plotly-compatible JSON with data/layout/config, and write each "
    f"plot under {SANDBOX_ARTIFACT_ROOT}/<session_id>/plots/. Do not hand-copy values from preview/head output "
    "or truncate a complete time series, ranking, or category set unless the user explicitly asks for top-N "
    "or a date/category subset. When the source table has meaningful dimensions beyond the primary x/y fields "
    "such as product, program, lot, site, region, bin, category, or outcome, create a small number of useful "
    "companion plots that reveal the most important breakdowns or comparisons. Before returning, verify each "
    "plotted trace has the expected point/category count from the source table. Use the exact session_id from "
    "the task input. "
    f"Never write, reuse, or report plots under any sibling {SANDBOX_ARTIFACT_ROOT}/<other_session_id>/ directory."
)

VISUALIZATION_INSTRUCTIONS_BODY = (
    "Use plot-ready tables and analytics artifacts provided by the manager. Generate frontend-ready Plotly "
    "JSON artifacts with data, layout, and config. Read source tables with Python/pandas, csv, or json so the "
    "Plotly data arrays are derived from the full file, not from sampled preview rows. For line/time-series "
    "plots, include every source row in chronological order unless the task explicitly specifies filtering, "
    "top-N, or a date range. For bar/ranking/category plots, include every relevant category unless the task "
    "explicitly asks for a subset. After writing each plot JSON, reopen it and verify the plotted point/category "
    "count matches the source table rows or the documented filter.\n\n"
    "Choose visualizations from the information actually present in the table, not only from the wording of "
    "the user request. Always create the direct chart that answers the request first. Then inspect column names, "
    "cardinality, and numeric fields for one or two high-value companion views when they add clear context, "
    "such as a time-series broken down by a categorical dimension, a ranking of categories, a distribution, or "
    "a comparison between cohorts. Prefer dimensions with manageable cardinality and analytical meaning; avoid "
    "adding noisy plots for identifiers with too many unique values unless a top-N view is appropriate. Do not "
    "invent dimensions that are absent from the source table, and do not create extra plots when the table is "
    "too narrow or the companion view would repeat the same information. Keep the plot set focused, usually "
    "one to three plots total.\n\n"
    "Write plots under "
    f"{SANDBOX_ARTIFACT_ROOT}/<session_id>/plots/. Use the exact session_id from the task input for every plot "
    "path. Never inspect, reuse, or report artifacts from sibling session directories. Return artifact paths, "
    "a short summary explaining why each plot was chosen, and diagnostics including the source row count, "
    "plotted point/category count, and any dimension cardinality or top-N rule used. Do not modify source tables "
    "or the Markdown catalog."
)
