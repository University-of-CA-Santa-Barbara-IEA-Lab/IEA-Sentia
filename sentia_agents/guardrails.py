from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any

from agents import Agent, GuardrailFunctionOutput, RunContextWrapper, output_guardrail

from .context import SentiaAgentsContext
from .instructions import SANDBOX_ARTIFACT_ROOT

SOURCE_ROOTS = {"analytic_ready_tables"}

# Absolute path prefix used inside the Docker sandbox (WORKDIR /workspace)
_SANDBOX_WORKSPACE_PREFIX = "/workspace/"


def _model_dump(value: Any) -> dict[str, Any]:
    if hasattr(value, "model_dump"):
        return value.model_dump()
    if isinstance(value, dict):
        return value
    return {}


def _normalize_sandbox_path(path: str) -> str:
    """Strip the Docker workspace prefix so absolute sandbox paths can be validated as relative."""
    normalized = path.replace("\\", "/")
    if normalized.startswith(_SANDBOX_WORKSPACE_PREFIX):
        normalized = normalized[len(_SANDBOX_WORKSPACE_PREFIX):]
    return normalized


def _is_safe_artifact_path(path: str, *, session_id: str | None = None) -> bool:
    if not path:
        return True
    normalized = _normalize_sandbox_path(path)
    pure = PurePosixPath(normalized)
    parts = pure.parts
    if pure.is_absolute() or ".." in parts:
        return False
    if parts and parts[0] in SOURCE_ROOTS:
        return False
    if parts[:1] != (SANDBOX_ARTIFACT_ROOT,):
        return False
    if session_id:
        return len(parts) > 1 and parts[1] == session_id
    return True


def _artifact_paths(output: Any) -> list[str]:
    payload = _model_dump(output)
    paths: list[str] = []
    for key in ("artifacts", "plots"):
        values = payload.get(key, [])
        if not isinstance(values, list):
            continue
        for value in values:
            artifact = _model_dump(value)
            path = artifact.get("path")
            if isinstance(path, str):
                paths.append(path)
    # plot_ready_tables are read paths passed to the visualization agent — they may
    # point to source tables in analytic_ready_tables/ and are not write artifacts.
    for key in ("modified_tool_variants", "built_tables"):
        values = payload.get(key, [])
        if isinstance(values, list):
            paths.extend(str(value) for value in values if value)
    return paths


def validate_artifact_paths(output: Any, *, session_id: str | None = None) -> dict[str, Any]:
    paths = _artifact_paths(output)
    unsafe_paths = [path for path in paths if not _is_safe_artifact_path(path, session_id=session_id)]
    return {"checked_paths": paths, "unsafe_paths": unsafe_paths}


@output_guardrail(name="sentia_agents_artifact_path_guardrail")
def artifact_path_guardrail(
    ctx: RunContextWrapper[SentiaAgentsContext],
    agent: Agent,
    output: Any,
) -> GuardrailFunctionOutput:
    session_id = getattr(ctx.context, "session_id", None)
    result = validate_artifact_paths(output, session_id=session_id)
    return GuardrailFunctionOutput(
        output_info={
            "agent": agent.name,
            **result,
        },
        tripwire_triggered=bool(result["unsafe_paths"]),
    )
