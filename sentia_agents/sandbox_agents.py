from __future__ import annotations

from agents import ModelSettings
from agents.sandbox import Manifest, SandboxAgent
from agents.sandbox.capabilities import Shell
from agents.sandbox.entries import File, LocalDir
from agents.sandbox.workspace_paths import SandboxPathGrant

from .config import (
    ANALYTIC_READY_DIR,
    APP_DATA_DIR,
    RESOURCE_DIR,
    SENTIA_AGENTS_ARTIFACTS_DIR,
    USER_UPLOADS_DIR,
    settings,
)
from .guardrails import artifact_path_guardrail
from .instructions import (
    ANALYTICS_AGENTS_BODY,
    ANALYTICS_INSTRUCTIONS_BODY,
    VISUALIZATION_AGENTS_BODY,
    VISUALIZATION_INSTRUCTIONS_BODY,
    sandbox_agents_file,
    sandbox_instructions,
)
from .schemas import AnalyticsResult, VisualizationResult


ARTIFACT_MOUNTS = {
    "sentia_agents_artifacts": LocalDir(src=SENTIA_AGENTS_ARTIFACTS_DIR),
}


def _path_grants() -> tuple[SandboxPathGrant, ...]:
    grants: list[SandboxPathGrant] = []
    seen: set[str] = set()
    for path, read_only, description in (
        (RESOURCE_DIR, True, "Analytics Agent packaged resources"),
        (APP_DATA_DIR, False, "Analytics Agent runtime data"),
    ):
        resolved = path.resolve()
        key = resolved.as_posix()
        if key in seen:
            continue
        seen.add(key)
        grants.append(SandboxPathGrant(path=key, read_only=read_only, description=description))
    return tuple(grants)


def _artifact_mounts() -> dict[str, LocalDir]:
    SENTIA_AGENTS_ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    return dict(ARTIFACT_MOUNTS)


def shared_sandbox_manifest(session_id: str) -> Manifest:
    """Union manifest used to seed the shared Docker session for a full manager run.

    The analytics and visualization agents share one container per
    manager invocation so that files written by one agent are visible to the next.
    Each invocation remounts the complete analytic-ready directory. The caller must
    reuse the same session_id for every turn in one chat so artifacts and the
    session-keyed sandbox snapshot remain continuous across those invocations.
    This manifest is applied once when the session starts; individual agent manifests
    are ignored for live-session runs per SDK behaviour.
    """
    session_artifact_dir = SENTIA_AGENTS_ARTIFACTS_DIR / session_id
    session_artifact_dir.mkdir(parents=True, exist_ok=True)
    USER_UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    entries = {
        "analytic_ready_tables": LocalDir(src=ANALYTIC_READY_DIR),
        f"sentia_agents_artifacts/{session_id}": LocalDir(src=session_artifact_dir),
        "user_uploads": LocalDir(src=USER_UPLOADS_DIR),
    }
    return Manifest(entries=entries, extra_path_grants=_path_grants())


def _agents_file(content: str) -> File:
    return File(content=content.encode("utf-8"))


def analytics_manifest() -> Manifest:
    USER_UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    return Manifest(
        entries={
            "AGENTS.md": _agents_file(sandbox_agents_file("Analytics sandbox", ANALYTICS_AGENTS_BODY)),
            "analytic_ready_tables": LocalDir(src=ANALYTIC_READY_DIR),
            **_artifact_mounts(),
            "user_uploads": LocalDir(src=USER_UPLOADS_DIR),
        },
        extra_path_grants=_path_grants(),
    )


analytics_sandbox_agent = SandboxAgent(
    name="Analytics Sandbox Agent",
    model=settings.specialist_model,
    model_settings=ModelSettings(
        reasoning={"effort": settings.reasoning_effort, "summary": "auto"},
        verbosity="low",
        store=True,
    ),
    output_type=AnalyticsResult,
    output_guardrails=[artifact_path_guardrail],
    default_manifest=analytics_manifest(),
    capabilities=[
        Shell(),
    ],
    instructions=sandbox_instructions("analytics agent", ANALYTICS_INSTRUCTIONS_BODY),
)


def visualization_manifest() -> Manifest:
    USER_UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    return Manifest(
        entries={
            "AGENTS.md": _agents_file(sandbox_agents_file("Visualization sandbox", VISUALIZATION_AGENTS_BODY)),
            "analytic_ready_tables": LocalDir(src=ANALYTIC_READY_DIR),
            **_artifact_mounts(),
            "user_uploads": LocalDir(src=USER_UPLOADS_DIR),
        },
        extra_path_grants=_path_grants(),
    )


visualization_sandbox_agent = SandboxAgent(
    name="Visualization Sandbox Agent",
    model=settings.specialist_model,
    model_settings=ModelSettings(
        reasoning={"effort": settings.reasoning_effort, "summary": "auto"},
        verbosity="low",
        store=True,
    ),
    output_type=VisualizationResult,
    output_guardrails=[artifact_path_guardrail],
    default_manifest=visualization_manifest(),
    capabilities=[
        Shell(),
    ],
    instructions=sandbox_instructions("visualization agent", VISUALIZATION_INSTRUCTIONS_BODY),
)
