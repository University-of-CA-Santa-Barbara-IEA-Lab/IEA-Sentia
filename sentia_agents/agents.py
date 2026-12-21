from __future__ import annotations

from agents import Agent, ModelSettings

from .config import settings
from .guardrails import artifact_path_guardrail
from .sandbox_agents import analytics_sandbox_agent, visualization_sandbox_agent
from .schemas import ManagerResult


def _on_sandbox_stream(payload: dict) -> None:
    from .runner import _sandbox_stream_callback, normalize_stream_event
    cb = _sandbox_stream_callback.get()
    if cb is None:
        return
    event = normalize_stream_event(payload.get("event"))
    if event is not None:
        cb(event)


SPECIALIST_SETTINGS = ModelSettings(
    reasoning={"effort": settings.reasoning_effort},
    verbosity="low",
    parallel_tool_calls=True,
    store=True,
)


manager_agent = Agent(
    name="Analytics Manager Agent",
    model=settings.model,
    model_settings=ModelSettings(
        reasoning={"effort": settings.reasoning_effort},
        verbosity="low",
        parallel_tool_calls=False,
        store=True,
    ),
    output_type=ManagerResult,
    output_guardrails=[artifact_path_guardrail],
    tools=[
        analytics_sandbox_agent.as_tool(
            tool_name="run_analytics_sandbox",
            tool_description=(
                "Read the mounted analytic_ready_tables/README.md catalog, select the listed CSVs "
                "needed for the request, and analyze them in the sandbox."
            ),
            on_stream=_on_sandbox_stream,
            max_turns=12,
        ),
        visualization_sandbox_agent.as_tool(
            tool_name="create_visualizations",
            tool_description="Create Plotly JSON artifacts from analytics outputs.",
            on_stream=_on_sandbox_stream,
            max_turns=12,
        ),
    ],
    instructions=(
        "You orchestrate the full analytics workflow and keep ownership of the final answer. "
        "If the user request is conversational or otherwise not asking about data, analytics, tables, "
        "files, or plots, answer directly without calling tools and return empty tables, artifacts, "
        "and diagnostics. "
        "For every analytic request, choose the data source before calling tools. If uploaded files are "
        "listed and the user explicitly asks for uploaded/attached files only, pass only those paths to "
        "run_analytics_sandbox. If uploaded files are listed but the user asks for analytic-ready, catalog, "
        "existing, or project tables, instruct run_analytics_sandbox to use the mounted Markdown catalog at "
        "analytic_ready_tables/README.md and treat uploads only as optional context. If uploaded files are "
        "listed and the user is ambiguous, prefer them; otherwise use the Markdown catalog. Prior selected "
        "tables may be reused when they clearly cover the request. There is no raw-data or table-building "
        "fallback: if the README catalog has no sufficient table, explain the missing coverage. "
        "Call create_visualizations after run_analytics_sandbox whenever the result contains "
        "quantitative, aggregated, or ranked data — do not wait for the user to request it; "
        "skip only when the result is entirely non-numerical or the user explicitly asks for text only. "
        "Copy the analytics sandbox answer verbatim into ManagerResult.answer — it is already structured "
        "with Summary, Key Findings, and Recommended Next Steps sections; do not rewrite or shorten it. "
        "Populate selected tables, artifact metadata, session_id, and diagnostics from the tool results."
    ),
)
