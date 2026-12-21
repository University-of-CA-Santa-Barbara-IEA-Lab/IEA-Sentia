from __future__ import annotations

from contextlib import asynccontextmanager, suppress
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
import argparse
import json
import logging
import os
import re
from pathlib import Path
from threading import Lock
from typing import Any, Awaitable, Callable
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, Query, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, Response
from openai import OpenAI
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import asyncio

from sentia_agents import stream_agent
from sentia_agents.runner import cancel_streaming_run, flush_agent_traces, set_sandbox_stream_callback
from sentia_agents.sandbox import (
    SandboxUnavailableError,
    create_shared_sandbox_session,
    ensure_current_session_artifact_root,
)


BASE_DIR = Path(__file__).resolve().parent
RESOURCE_DIR = Path(os.getenv("SENTIA_RESOURCE_DIR", str(BASE_DIR))).expanduser()
FRONTEND_DIR = RESOURCE_DIR / "frontend"
STATIC_DIR = FRONTEND_DIR / "static"
FAVICON_PATH = STATIC_DIR / "favicon.svg"
REACT_DIST_DIR = FRONTEND_DIR / "dist"
REACT_INDEX_PATH = REACT_DIST_DIR / "react-index.html"
REACT_ASSETS_DIR = REACT_DIST_DIR / "assets"
AGENT_CORE_VERSION = "sentia_agents"
# Stay below common reverse-proxy idle timeouts so long sandbox runs do not
# appear idle while the agent is waiting for Docker/tool output.
WEBSOCKET_HEARTBEAT_SECONDS = 15
SANDBOX_WORKSPACE_PREFIX = "/workspace/"

# A WebSocket is only the transport for a run. Keep the actual run task alive
# if the transport is cancelled by a browser, proxy, or server disconnect.
_detached_run_tasks: set[asyncio.Task[Any]] = set()

load_dotenv(RESOURCE_DIR / ".env", override=False)
APP_DATA_DIR = Path(os.getenv("SENTIA_APP_DATA_DIR", str(BASE_DIR))).expanduser()
load_dotenv(APP_DATA_DIR / ".env", override=False)
SESSION_STORE_PATH = APP_DATA_DIR / "session_store.json"
USER_UPLOADS_DIR = APP_DATA_DIR / "user_uploads"
SENTIA_AGENTS_ARTIFACTS_DIR = APP_DATA_DIR / "agent_artifacts" / "sentia_agents"
ALLOWED_WORKSPACE_ROOTS = tuple(
    root.resolve() for root in (BASE_DIR, RESOURCE_DIR, APP_DATA_DIR)
)



CARRY_STATE_KEYS = (
    "conversation_history",
    "prior_requested_semantic",
    "prior_requested_scope",
    "final_answer",
    "prior_final_answer",
    "final_tables",
    "final_plots",
    "selected_interpretation_tools",
    "selected_interpretation_tool_name",
    "selected_interpretation_tool_parameters",
    "answer_plots",
    "answer_conversation_id",
    "uploaded_file_registry",
    "uploaded_inputs",
    "node_memory_vector_store_ids",
)

RETRY_STATE_KEYS = (
    "user_question",
    "resolved_user_question",
    "conversation_history",
    "requested_semantic",
    "requested_scope",
    "intent_confidence",
    "route_override",
    "route_confidence",
    "route_reasoning",
    "follow_up_action",
    "follow_up_context_summary",
    "candidate_tables",
    "selected_tables",
    "node_memory_vector_store_ids",
    "decision",
    "decision_reason",
    "candidate_workflows",
    "selected_workflow",
    "selected_raw_data_steps",
    "workflow_current_step_index",
    "workflow_step_retry_count",
    "workflow_run_status",
    "workflow_run_result",
    "debug_tool_name",
    "debug_tool_script",
    "debug_reason",
    "final_tables",
    "final_plots",
    "selected_interpretation_tools",
    "selected_interpretation_tool_name",
    "selected_interpretation_tool_parameters",
    "interpretation_tool_selection_reason",
    "final_answer",
    "answer_plots",
    "refinement_strategy",
    "refinement_context_artifact_path",
    "uploaded_file_registry",
    "answer_response_id",
    "answer_conversation_id",
    "prior_final_answer",
    "trace",
)


@dataclass
class SessionRecord:
    carry_state: dict[str, Any] = field(default_factory=dict)
    last_result: dict[str, Any] = field(default_factory=dict)
    busy: bool = False
    created_at: str = ""
    updated_at: str = ""
    title: str = ""
    pinned: bool = False
    stop_requested: bool = False


class ChatRequest(BaseModel):
    question: str
    session_id: str | None = None


class SpeechSynthesisRequest(BaseModel):
    text: str
    voice: str = "sage"


class ArtifactItem(BaseModel):
    artifact_id: str
    label: str
    kind: str
    filename: str
    source: str = ""
    size_bytes: int = 0
    download_url: str


class UploadedInputItem(BaseModel):
    path: str
    filename: str
    original_filename: str = ""
    size_bytes: int = 0
    media_type: str = ""
    uploaded_at: str = ""


class TimelineEvent(BaseModel):
    timestamp: str
    node: str
    message: str
    event_type: str = "status"


class ConversationMessage(BaseModel):
    role: str
    content: str
    plot_json: dict[str, Any] = Field(default_factory=dict)
    plots: list[dict[str, Any]] = Field(default_factory=list)


class ChatResult(BaseModel):
    session_id: str
    final_answer: str = ""
    answer_plots: list[dict[str, Any]] = Field(default_factory=list)
    conversation_history: list[ConversationMessage] = Field(default_factory=list)
    trace: list[str] = Field(default_factory=list)
    answer_response_id: str = ""
    answer_conversation_id: str = ""
    artifacts: list[ArtifactItem] = Field(default_factory=list)
    timeline: list[TimelineEvent] = Field(default_factory=list)
    provenance: dict[str, Any] = Field(default_factory=dict)
    work_trace: list[dict[str, str]] = Field(default_factory=list)


class SessionSnapshot(BaseModel):
    session_id: str
    busy: bool = False
    created_at: str = ""
    updated_at: str = ""
    title: str = "New chat"
    pinned: bool = False
    can_retry_failed_step: bool = False
    uploaded_inputs: list[UploadedInputItem] = Field(default_factory=list)
    conversation_history: list[ConversationMessage] = Field(default_factory=list)
    last_result: ChatResult | None = None


class SessionListItem(BaseModel):
    session_id: str
    busy: bool = False
    created_at: str = ""
    updated_at: str = ""
    title: str = "New chat"
    preview: str = ""
    message_count: int = 0
    pinned: bool = False
    can_retry_failed_step: bool = False


class SessionUpdateRequest(BaseModel):
    title: str | None = None
    pinned: bool | None = None


class AppConfigStatus(BaseModel):
    openai_api_key_configured: bool = False
    openai_api_key_hint: str = ""
    env_path: str = ""
    sandbox_warmup_status: str = "pending"
    sandbox_warmup_message: str = ""


class SandboxWarmupStatus(BaseModel):
    status: str = "pending"
    message: str = ""
    updated_at: str = ""


class AppConfigUpdateRequest(BaseModel):
    openai_api_key: str = Field(default="", min_length=1)


@asynccontextmanager
async def app_lifespan(app: FastAPI):
    start_sandbox_warmup()
    try:
        yield
    finally:
        cancel_sandbox_warmup()
        flush_agent_traces()


app = FastAPI(title="Analytics Agent UI", version="0.2.0", lifespan=app_lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
if REACT_ASSETS_DIR.exists():
    app.mount("/assets", StaticFiles(directory=REACT_ASSETS_DIR), name="react-assets")

_session_lock = Lock()
_sessions: dict[str, SessionRecord] = {}
logger = logging.getLogger(__name__)
_sandbox_warmup_lock = Lock()
_sandbox_warmup_task: asyncio.Task | None = None
_sandbox_warmup_state = SandboxWarmupStatus(
    status="pending",
    message="Sandbox warm-up has not started.",
    updated_at="",
)

_TOOL_LABELS: dict[str, str] = {
    "run_analytics_sandbox": "Running analytics in sandbox",
    "create_visualizations": "Generating visualizations",
}

VOICE_TRANSCRIPTION_MODEL = "gpt-4o-mini-transcribe"
VOICE_SYNTHESIS_MODEL = "gpt-4o-mini-tts"
DEFAULT_VOICE = "sage"
VOICE_SYNTHESIS_INSTRUCTIONS = (
    "Speak as a bright, upbeat feminine analytics assistant. Use a friendly, clear tone, "
    "slightly lively energy, and smooth conversational pacing. Keep transitions into numbered "
    "lists flowing without long pauses."
)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_openai_client() -> OpenAI:
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise HTTPException(status_code=503, detail="OPENAI_API_KEY is not configured.")
    return OpenAI(api_key=api_key)


def mask_secret(value: str) -> str:
    value = value.strip()
    if len(value) <= 12:
        return "configured" if value else ""
    return f"{value[:7]}...{value[-4:]}"


def app_config_status() -> AppConfigStatus:
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    sandbox_status = get_sandbox_warmup_status()
    return AppConfigStatus(
        openai_api_key_configured=bool(api_key),
        openai_api_key_hint=mask_secret(api_key),
        env_path=str(APP_DATA_DIR / ".env"),
        sandbox_warmup_status=sandbox_status.status,
        sandbox_warmup_message=sandbox_status.message,
    )


def _set_sandbox_warmup_status(status: str, message: str) -> None:
    global _sandbox_warmup_state
    with _sandbox_warmup_lock:
        _sandbox_warmup_state = SandboxWarmupStatus(status=status, message=message, updated_at=now_iso())


def get_sandbox_warmup_status() -> SandboxWarmupStatus:
    with _sandbox_warmup_lock:
        return _sandbox_warmup_state.model_copy()


async def _warm_sandbox_session() -> None:
    _set_sandbox_warmup_status("warming", "Preparing Docker sandbox.")
    warmup_session_id = "__sandbox_warmup__"
    max_attempts = 3
    retry_delay = 4.0
    last_exc: Exception | None = None
    for attempt in range(max_attempts):
        try:
            client, session = await create_shared_sandbox_session(warmup_session_id)
            async with session:
                await ensure_current_session_artifact_root(session, warmup_session_id)
            _set_sandbox_warmup_status("ready", "Docker sandbox is ready.")
            return
        except asyncio.CancelledError:
            _set_sandbox_warmup_status("pending", "Sandbox warm-up was cancelled.")
            raise
        except (SandboxUnavailableError, Exception) as exc:
            last_exc = exc
            if attempt < max_attempts - 1:
                logger.info(
                    "Sandbox warm-up attempt %d/%d failed, retrying in %.0fs: %s",
                    attempt + 1, max_attempts, retry_delay, exc,
                )
                await asyncio.sleep(retry_delay)
    msg = str(last_exc) if last_exc else "Sandbox warm-up failed."
    _set_sandbox_warmup_status("failed", msg)
    logger.warning("Sandbox warm-up failed after %d attempts: %s", max_attempts, last_exc)


def start_sandbox_warmup() -> SandboxWarmupStatus:
    global _sandbox_warmup_state, _sandbox_warmup_task
    if os.getenv("SENTIA_AGENTS_USE_DOCKER", "1") == "0":
        _set_sandbox_warmup_status("disabled", "Docker sandbox is disabled.")
        return get_sandbox_warmup_status()

    with _sandbox_warmup_lock:
        if _sandbox_warmup_task and not _sandbox_warmup_task.done():
            return _sandbox_warmup_state.model_copy()
        if _sandbox_warmup_state.status == "ready":
            return _sandbox_warmup_state.model_copy()
        _sandbox_warmup_state = SandboxWarmupStatus(
            status="warming",
            message="Preparing Docker sandbox.",
            updated_at=now_iso(),
        )
        _sandbox_warmup_task = asyncio.create_task(_warm_sandbox_session())
        return _sandbox_warmup_state.model_copy()


def cancel_sandbox_warmup() -> None:
    with _sandbox_warmup_lock:
        task = _sandbox_warmup_task
    if task and not task.done():
        task.cancel()


def write_app_env_value(key: str, value: str) -> None:
    APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
    env_path = APP_DATA_DIR / ".env"
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    output: list[str] = []
    replaced = False

    for line in lines:
        stripped = line.strip()
        if stripped.startswith(f"{key}=") or stripped.startswith(f"export {key}="):
            output.append(f"{key}={value}")
            replaced = True
        else:
            output.append(line)

    if not replaced:
        if output and output[-1].strip():
            output.append("")
        output.append(f"{key}={value}")

    env_path.write_text("\n".join(output).rstrip() + "\n", encoding="utf-8")
    os.environ[key] = value


def append_conversation_turn(
    history: Any,
    *,
    user_question: str,
    assistant_answer: str,
    plots: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    normalized = normalize_history(history)
    normalized.append({"role": "user", "content": user_question})
    assistant_turn: dict[str, Any] = {"role": "assistant", "content": assistant_answer}
    if plots:
        assistant_turn["plots"] = plots
    normalized.append(assistant_turn)
    return normalized


def ensure_path_within_workspace(path_value: Path) -> Path:
    resolved_path = path_value.resolve()
    for root in ALLOWED_WORKSPACE_ROOTS:
        try:
            resolved_path.relative_to(root)
            return resolved_path
        except ValueError:
            continue
    raise HTTPException(status_code=403, detail="Artifact path is outside the allowed workspace.")


def workspace_relative_path(path_value: Path) -> str:
    resolved_path = path_value.resolve()
    for root in ALLOWED_WORKSPACE_ROOTS:
        try:
            return resolved_path.relative_to(root).as_posix()
        except ValueError:
            continue
    return resolved_path.name


def normalize_sandbox_workspace_path(path_value: str) -> str:
    cleaned = str(path_value or "").strip().replace("\\", "/")
    if cleaned.startswith(SANDBOX_WORKSPACE_PREFIX):
        return cleaned.removeprefix(SANDBOX_WORKSPACE_PREFIX)
    return cleaned


def resolve_repo_path(path_value: str) -> Path:
    cleaned = normalize_sandbox_workspace_path(path_value)
    if cleaned.startswith("sentia_agents_artifacts/"):
        suffix = cleaned.removeprefix("sentia_agents_artifacts/")
        candidate = SENTIA_AGENTS_ARTIFACTS_DIR / suffix
    else:
        app_data_candidate = APP_DATA_DIR / cleaned
        resource_candidate = RESOURCE_DIR / cleaned
        candidate = resource_candidate
        if APP_DATA_DIR.resolve() != RESOURCE_DIR.resolve() and app_data_candidate.exists():
            candidate = app_data_candidate
    return ensure_path_within_workspace(candidate)


def build_plot_artifact_files(final_plots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    plot_files: list[dict[str, Any]] = []
    for plot in final_plots:
        if not isinstance(plot, dict):
            continue
        path_value = str(plot.get("path", "")).strip()
        if not path_value:
            continue
        plot_files.append(
            {
                "path": resolve_repo_path(path_value),
                "source": str(plot.get("source", "")).strip() or str(plot.get("artifact_type", "")).strip(),
            }
        )
    return plot_files


def list_exported_sandbox_artifact_paths(session_id: str, *, exclude_paths: set[Path] | None = None) -> list[Path]:
    artifact_root = ensure_path_within_workspace((SENTIA_AGENTS_ARTIFACTS_DIR / session_id).resolve())
    if not artifact_root.exists() or not artifact_root.is_dir():
        return []

    excluded = {path.resolve() for path in (exclude_paths or set())}
    paths: list[Path] = []
    for path in sorted(artifact_root.rglob("*")):
        if not path.is_file():
            continue
        resolved_path = ensure_path_within_workspace(path)
        if resolved_path in excluded:
            continue
        paths.append(resolved_path)
    return paths


def sandbox_artifact_kind(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in {".csv", ".tsv"}:
        return "table"
    if suffix in {".md", ".markdown"}:
        return "markdown"
    if suffix == ".json":
        return "json"
    return "sandbox_file"


def parse_iso_timestamp(value: str) -> float:
    cleaned = str(value or "").strip()
    if not cleaned:
        return 0.0
    try:
        return datetime.fromisoformat(cleaned.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


async def emit_status_event(
    *,
    timeline: list[dict[str, str]],
    status_callback: Callable[[dict[str, Any]], Awaitable[None]] | None,
    payload: dict[str, Any],
    event_type: str = "status",
) -> None:
    if event_type != "stream":
        timeline.append(
            {
                "timestamp": str(payload.get("timestamp", now_iso())),
                "node": str(payload.get("node", "agent")),
                "message": str(payload.get("message", "")),
                "event_type": event_type,
            }
        )
    if status_callback is not None:
        await status_callback(payload)


def normalize_history(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []

    normalized: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role", "")).strip()
        content = str(item.get("content", "")).strip()
        if role and content:
            normalized_item: dict[str, Any] = {"role": role, "content": content}
            plot_json = item.get("plot_json")
            if isinstance(plot_json, dict) and plot_json:
                normalized_item["plot_json"] = plot_json
            plots = item.get("plots")
            if isinstance(plots, list) and plots:
                normalized_item["plots"] = plots
            normalized.append(normalized_item)
    return normalized


def normalize_uploaded_inputs(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []

    normalized: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        path_value = str(item.get("path", "")).strip()
        filename = str(item.get("filename", "")).strip()
        if not path_value or not filename:
            continue
        try:
            size_bytes = max(0, int(item.get("size_bytes", 0) or 0))
        except (TypeError, ValueError):
            size_bytes = 0
        normalized.append(
            {
                "path": path_value,
                "filename": filename,
                "original_filename": str(item.get("original_filename", "")).strip(),
                "size_bytes": size_bytes,
                "media_type": str(item.get("media_type", "")).strip(),
                "uploaded_at": str(item.get("uploaded_at", "")).strip(),
            }
        )
    return normalized


def summarize_session_title(history: list[dict[str, Any]]) -> str:
    for item in history:
        if item.get("role") != "user":
            continue
        content = str(item.get("content", "")).strip()
        if content:
            return content[:72] + ("..." if len(content) > 72 else "")
    return "New chat"


def resolve_session_title(record: SessionRecord, history: list[dict[str, Any]]) -> str:
    explicit_title = str(record.title or "").strip()
    if explicit_title:
        return explicit_title
    return summarize_session_title(history)


def summarize_session_preview(history: list[dict[str, Any]], record: SessionRecord) -> str:
    for item in reversed(history):
        content = str(item.get("content", "")).strip()
        if content:
            return content[:110] + ("..." if len(content) > 110 else "")

    final_answer = str(record.last_result.get("final_answer", "")).strip()
    if final_answer:
        return final_answer[:110] + ("..." if len(final_answer) > 110 else "")
    return ""


def build_session_list_item(
    session_id: str,
    record: SessionRecord,
    history: list[dict[str, Any]] | None = None,
) -> SessionListItem:
    normalized_history = history if history is not None else normalize_history(
        record.carry_state.get("conversation_history", [])
    )
    created_at = str(record.created_at or "").strip() or now_iso()
    updated_at = str(record.updated_at or "").strip() or created_at
    return SessionListItem(
        session_id=session_id,
        busy=record.busy,
        created_at=created_at,
        updated_at=updated_at,
        title=resolve_session_title(record, normalized_history),
        preview=summarize_session_preview(normalized_history, record),
        message_count=len(normalized_history),
        pinned=bool(record.pinned),
        can_retry_failed_step=can_retry_failed_step(record),
    )


def session_matches_query(
    record: SessionRecord,
    history: list[dict[str, Any]],
    query: str,
) -> bool:
    cleaned_query = query.strip().lower()
    if not cleaned_query:
        return True

    searchable_parts = [
        resolve_session_title(record, history),
        summarize_session_preview(history, record),
        str(record.last_result.get("final_answer", "")).strip(),
    ]
    searchable_parts.extend(str(item.get("content", "")).strip() for item in history)
    combined = " ".join(part for part in searchable_parts if part).lower()
    return cleaned_query in combined


def extract_retry_state(state: dict[str, Any]) -> dict[str, Any]:
    retry_state: dict[str, Any] = {}
    for key in RETRY_STATE_KEYS:
        if key not in state:
            continue
        retry_state[key] = deepcopy(state[key])
    return retry_state


def get_resume_state_from_record(record: SessionRecord) -> dict[str, Any]:
    raw_state = record.last_result.get("raw_state", {})
    if not isinstance(raw_state, dict):
        return {}
    resume_state = raw_state.get("resume_state", {})
    if not isinstance(resume_state, dict):
        return {}
    return deepcopy(resume_state)


def get_retry_failed_step_index(resume_state: dict[str, Any]) -> int | None:
    if str(resume_state.get("agent_core", "")).strip() == AGENT_CORE_VERSION:
        return None
    workflow_status = str(resume_state.get("workflow_run_status", "")).strip()
    if workflow_status != "failed":
        return None

    workflow_run_result = resume_state.get("workflow_run_result", {})
    if not isinstance(workflow_run_result, dict):
        return None

    candidate_index = workflow_run_result.get(
        "failed_step_index",
        resume_state.get("workflow_current_step_index", -1),
    )
    try:
        failed_step_index = int(candidate_index)
    except (TypeError, ValueError):
        return None

    selected_workflow = resume_state.get("selected_workflow", {})
    if not isinstance(selected_workflow, dict):
        return None
    bound_tool_sequence = selected_workflow.get("bound_tool_sequence", [])
    if not isinstance(bound_tool_sequence, list) or not bound_tool_sequence:
        return None
    if failed_step_index < 0 or failed_step_index >= len(bound_tool_sequence):
        return None
    return failed_step_index


def can_retry_failed_step(record: SessionRecord) -> bool:
    return False


def is_stop_requested(session_id: str) -> bool:
    with _session_lock:
        record = _sessions.get(session_id)
        if record is None:
            return False
        return bool(record.stop_requested)


def build_persisted_raw_state(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "agent_core": AGENT_CORE_VERSION,
        "selected_tables": deepcopy(state.get("selected_tables", [])),
        "final_tables": deepcopy(state.get("final_tables", [])),
        "final_plots": deepcopy(state.get("final_plots", [])),
        "final_artifacts": deepcopy(state.get("final_artifacts", [])),
        "answer_plots": deepcopy(state.get("answer_plots", [])),
        "uploaded_inputs": deepcopy(normalize_uploaded_inputs(state.get("uploaded_inputs", []))),
        "resume_state": extract_retry_state(state),
    }


def extract_carry_state(state: dict[str, Any]) -> dict[str, Any]:
    carry_state: dict[str, Any] = {}
    for key in CARRY_STATE_KEYS:
        if key not in state:
            continue
        carry_state[key] = deepcopy(state[key])
    if "requested_semantic" in state:
        carry_state["prior_requested_semantic"] = str(state.get("requested_semantic", "")).strip()
    elif "prior_requested_semantic" in state:
        carry_state["prior_requested_semantic"] = str(state.get("prior_requested_semantic", "")).strip()
    if isinstance(state.get("requested_scope", {}), dict):
        carry_state["prior_requested_scope"] = deepcopy(state.get("requested_scope", {}))
    elif isinstance(state.get("prior_requested_scope", {}), dict):
        carry_state["prior_requested_scope"] = deepcopy(state.get("prior_requested_scope", {}))
    carry_state["agent_core"] = AGENT_CORE_VERSION
    return carry_state


def persist_sessions() -> None:
    with _session_lock:
        payload = {
            "sessions": {
                session_id: {
                    "carry_state": deepcopy(record.carry_state),
                    "last_result": deepcopy(record.last_result),
                    "created_at": str(record.created_at or ""),
                    "updated_at": str(record.updated_at or ""),
                    "title": str(record.title or ""),
                    "pinned": bool(record.pinned),
                }
                for session_id, record in _sessions.items()
            }
        }

    serialized_payload = json.dumps(payload, indent=2, ensure_ascii=False)
    SESSION_STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp_path = SESSION_STORE_PATH.with_name(f"{SESSION_STORE_PATH.name}.{uuid4().hex}.tmp")

    try:
        temp_path.write_text(serialized_payload, encoding="utf-8")
        temp_path.replace(SESSION_STORE_PATH)
    except OSError as exc:
        logger.warning("Failed to persist sessions to %s: %s", SESSION_STORE_PATH, exc)
        try:
            if temp_path.exists():
                temp_path.unlink()
        except OSError:
            pass


def load_persisted_sessions() -> None:
    if not SESSION_STORE_PATH.exists():
        return

    try:
        serialized_payload = SESSION_STORE_PATH.read_text(encoding="utf-8")
    except OSError as exc:
        logger.warning("Unable to read persisted sessions from %s: %s", SESSION_STORE_PATH, exc)
        return

    if not serialized_payload.strip():
        return

    try:
        payload = json.loads(serialized_payload)
    except json.JSONDecodeError as exc:
        logger.warning(
            "Session store %s is not valid JSON and will be ignored: %s",
            SESSION_STORE_PATH,
            exc,
        )
        return

    sessions = payload.get("sessions", {})
    if not isinstance(sessions, dict):
        return

    with _session_lock:
        for session_id, record_payload in sessions.items():
            if not isinstance(record_payload, dict):
                continue
            carry_state = record_payload.get("carry_state", {})
            last_result = record_payload.get("last_result", {})
            created_at = str(record_payload.get("created_at", "")).strip() or now_iso()
            updated_at = str(record_payload.get("updated_at", "")).strip() or created_at
            title = str(record_payload.get("title", "")).strip()
            pinned = bool(record_payload.get("pinned", False))
            _sessions[str(session_id)] = SessionRecord(
                carry_state=carry_state if isinstance(carry_state, dict) else {},
                last_result=last_result if isinstance(last_result, dict) else {},
                busy=False,
                created_at=created_at,
                updated_at=updated_at,
                title=title,
                pinned=pinned,
            )


def build_artifacts(session_id: str, state: dict[str, Any]) -> list[ArtifactItem]:
    artifacts: list[ArtifactItem] = []
    indexed_paths: set[Path] = set()
    final_table_paths: set[str] = set()
    final_tables = state.get("final_tables", [])
    if isinstance(final_tables, list):
        for table in final_tables:
            if not isinstance(table, dict):
                continue
            path_value = str(table.get("path", "")).strip()
            if path_value:
                final_table_paths.add(path_value)

    uploaded_inputs = normalize_uploaded_inputs(state.get("uploaded_inputs", []))
    for index, uploaded_input in enumerate(uploaded_inputs, start=1):
        path_value = str(uploaded_input.get("path", "")).strip()
        if not path_value:
            continue
        if path_value in final_table_paths:
            continue
        resolved_path = ensure_path_within_workspace(resolve_repo_path(path_value))
        if not resolved_path.exists() or not resolved_path.is_file():
            continue
        indexed_paths.add(resolved_path.resolve())
        artifact_id = f"upload-{index}"
        artifacts.append(
            ArtifactItem(
                artifact_id=artifact_id,
                label=f"Upload {index}: {uploaded_input.get('original_filename') or resolved_path.name}",
                kind="uploaded_input",
                filename=str(uploaded_input.get("original_filename", "")).strip() or resolved_path.name,
                source="user_upload",
                size_bytes=resolved_path.stat().st_size,
                download_url=f"/api/artifacts/{session_id}/{artifact_id}",
            )
        )

    selected_tables = state.get("selected_tables", [])
    if isinstance(selected_tables, list):
        for index, table in enumerate(selected_tables, start=1):
            if not isinstance(table, dict):
                continue
            path_value = str(table.get("path", "")).strip()
            if not path_value:
                continue
            try:
                resolved_path = ensure_path_within_workspace(resolve_repo_path(path_value))
            except (HTTPException, ValueError):
                continue
            if not resolved_path.exists() or not resolved_path.is_file():
                continue
            indexed_paths.add(resolved_path.resolve())
            display_filename = str(table.get("file_name", "")).strip() or resolved_path.name
            artifact_id = f"reference-table-{index}"
            artifacts.append(
                ArtifactItem(
                    artifact_id=artifact_id,
                    label=f"Reference table {index}: {display_filename}",
                    kind="table",
                    filename=display_filename,
                    source=str(table.get("source", "")).strip(),
                    size_bytes=resolved_path.stat().st_size,
                    download_url=f"/api/artifacts/{session_id}/{artifact_id}",
                )
            )

    if isinstance(final_tables, list):
        for index, table in enumerate(final_tables, start=1):
            if not isinstance(table, dict):
                continue
            path_value = str(table.get("path", "")).strip()
            if not path_value:
                continue
            resolved_path = ensure_path_within_workspace(resolve_repo_path(path_value))
            if not resolved_path.exists() or not resolved_path.is_file():
                continue
            indexed_paths.add(resolved_path.resolve())
            display_filename = str(table.get("file_name", "")).strip() or resolved_path.name
            artifact_id = f"table-{index}"
            artifacts.append(
                ArtifactItem(
                    artifact_id=artifact_id,
                    label=f"Table {index}: {display_filename}",
                    kind="table",
                    filename=display_filename,
                    source=str(table.get("source", "")).strip(),
                    size_bytes=resolved_path.stat().st_size,
                    download_url=f"/api/artifacts/{session_id}/{artifact_id}",
                )
            )

    final_plots = state.get("final_plots", [])
    if isinstance(final_plots, list):
        plot_files = build_plot_artifact_files(final_plots)
        for index, plot_artifact in enumerate(plot_files, start=1):
            if not isinstance(plot_artifact, dict):
                continue
            artifact_path = plot_artifact.get("path")
            if not isinstance(artifact_path, Path):
                continue
            resolved_path = ensure_path_within_workspace(artifact_path)
            if not resolved_path.exists() or not resolved_path.is_file():
                continue
            indexed_paths.add(resolved_path.resolve())
            artifact_id = f"plot-{index}"
            artifacts.append(
                ArtifactItem(
                    artifact_id=artifact_id,
                    label=f"Plot JSON {index}: {resolved_path.name}",
                    kind="plot_json",
                    filename=resolved_path.name,
                    source=str(plot_artifact.get("source", "")).strip(),
                    size_bytes=resolved_path.stat().st_size,
                    download_url=f"/api/artifacts/{session_id}/{artifact_id}",
                )
            )

    final_artifacts = state.get("final_artifacts", [])
    if isinstance(final_artifacts, list):
        for index, artifact in enumerate(final_artifacts, start=1):
            if not isinstance(artifact, dict):
                continue
            path_value = str(artifact.get("path", "")).strip()
            if not path_value:
                continue
            resolved_path = ensure_path_within_workspace(resolve_repo_path(path_value))
            if not resolved_path.exists() or not resolved_path.is_file():
                continue
            indexed_paths.add(resolved_path.resolve())
            artifact_type = str(artifact.get("artifact_type", "")).strip() or "artifact"
            artifact_id = f"artifact-{index}"
            artifacts.append(
                ArtifactItem(
                    artifact_id=artifact_id,
                    label=str(artifact.get("description", "")).strip() or f"{artifact_type}: {resolved_path.name}",
                    kind="plot_json" if artifact_type == "plotly_json" else artifact_type,
                    filename=resolved_path.name,
                    source=AGENT_CORE_VERSION,
                    size_bytes=resolved_path.stat().st_size,
                    download_url=f"/api/artifacts/{session_id}/{artifact_id}",
                )
            )

    for index, resolved_path in enumerate(
        list_exported_sandbox_artifact_paths(session_id, exclude_paths=indexed_paths),
        start=1,
    ):
        try:
            relative_path = resolved_path.relative_to(SENTIA_AGENTS_ARTIFACTS_DIR / session_id)
        except ValueError:
            relative_path = Path(resolved_path.name)
        artifact_id = f"sandbox-file-{index}"
        artifacts.append(
            ArtifactItem(
                artifact_id=artifact_id,
                label=f"Sandbox file: {relative_path.as_posix()}",
                kind=sandbox_artifact_kind(resolved_path),
                filename=resolved_path.name,
                source=AGENT_CORE_VERSION,
                size_bytes=resolved_path.stat().st_size,
                download_url=f"/api/artifacts/{session_id}/{artifact_id}",
            )
        )

    return artifacts


def build_provenance(state: dict[str, Any]) -> dict[str, Any]:
    selected_tables = state.get("selected_tables", [])
    final_tables = state.get("final_tables", [])
    selected_interpretation_tools = state.get("selected_interpretation_tools", [])
    if not isinstance(selected_interpretation_tools, list):
        selected_interpretation_tools = []
    selected_interpretation_tool_name = str(
        state.get("selected_interpretation_tool_name", "")
    ).strip()
    selected_interpretation_tool_parameters = state.get(
        "selected_interpretation_tool_parameters", {}
    )
    if not isinstance(selected_interpretation_tool_parameters, dict):
        selected_interpretation_tool_parameters = {}

    selected_table_items: list[dict[str, Any]] = []
    if isinstance(selected_tables, list):
        for table in selected_tables:
            if not isinstance(table, dict):
                continue
            columns = table.get("columns", [])
            selected_table_items.append(
                {
                    "table_id": str(table.get("table_id", "")).strip(),
                    "path": str(table.get("path", "")).strip(),
                    "source": str(table.get("source", "")).strip(),
                    "score": float(table.get("score") or 0.0),
                    "reason": str(table.get("reason", "")).strip(),
                    "semantic_description": str(table.get("semantic_description", "")).strip(),
                    "columns": columns if isinstance(columns, list) else [],
                }
            )

    final_table_paths: list[str] = []
    if isinstance(final_tables, list):
        for table in final_tables:
            if not isinstance(table, dict):
                continue
            path_value = str(table.get("path", "")).strip()
            if path_value:
                final_table_paths.append(path_value)

    raw_diagnostics = state.get("diagnostics", [])
    diagnostics_list: list[str] = [str(d).strip() for d in raw_diagnostics if str(d).strip()] if isinstance(raw_diagnostics, list) else []

    provenance = {
        "decision": str(state.get("decision", "")).strip(),
        "decision_reason": str(state.get("decision_reason", "")).strip(),
        "diagnostics": diagnostics_list,
        "catalog_reasoning": str(state.get("catalog_reasoning", "")).strip(),
        "requested_semantic": str(state.get("requested_semantic", "")).strip(),
        "requested_scope": state.get("requested_scope", {}) if isinstance(state.get("requested_scope", {}), dict) else {},
        "route": {
            "mode": str(state.get("route", "")).strip() or str(state.get("decision", "")).strip(),
            "override": str(state.get("route_override", "")).strip(),
            "confidence": max(0.0, min(float(state.get("route_confidence", 0.0) or 0.0), 1.0)),
            "reasoning": str(state.get("route_reasoning", "")).strip(),
            "follow_up_action": str(state.get("follow_up_action", "")).strip(),
            "follow_up_context_summary": str(state.get("follow_up_context_summary", "")).strip(),
        },
        "prior_context": {
            "requested_semantic": str(state.get("prior_requested_semantic", "")).strip(),
            "requested_scope": state.get("prior_requested_scope", {})
            if isinstance(state.get("prior_requested_scope", {}), dict)
            else {},
            "prior_final_answer_present": bool(str(state.get("prior_final_answer", "")).strip()),
        },
        "refinement": {
            "strategy": str(state.get("refinement_strategy", "")).strip(),
            "context_artifact_path": str(state.get("refinement_context_artifact_path", "")).strip(),
        },
        "versions": {
            "agent_core": AGENT_CORE_VERSION,
        },
        "selected_tables": selected_table_items,
        "final_table_paths": final_table_paths,
        "interpretation_tool": {
            "tools": selected_interpretation_tools,
            "name": selected_interpretation_tool_name,
            "parameters": selected_interpretation_tool_parameters,
        },
    }
    return provenance


def lookup_artifact_path(record: SessionRecord, artifact_id: str) -> Path:
    parsed_result = ChatResult.model_validate(record.last_result or {})
    try:
        artifact_index = int(artifact_id.rsplit("-", maxsplit=1)[1]) - 1
    except (IndexError, ValueError) as exc:
        raise HTTPException(status_code=404, detail="Artifact not found.") from exc

    for artifact in parsed_result.artifacts:
        if artifact.artifact_id != artifact_id:
            continue
        if artifact.artifact_id.startswith("sandbox-file-"):
            relative_label = str(artifact.label or "").removeprefix("Sandbox file:").strip()
            relative_path = Path(relative_label)
            if relative_label and not relative_path.is_absolute() and ".." not in relative_path.parts:
                return ensure_path_within_workspace(SENTIA_AGENTS_ARTIFACTS_DIR / parsed_result.session_id / relative_label)
        if artifact.kind == "uploaded_input":
            uploaded_inputs = record.last_result.get("raw_state", {}).get("uploaded_inputs", [])
            normalized_inputs = normalize_uploaded_inputs(uploaded_inputs)
            if 0 <= artifact_index < len(normalized_inputs):
                path_value = str(normalized_inputs[artifact_index].get("path", "")).strip()
                if path_value:
                    return ensure_path_within_workspace(resolve_repo_path(path_value))
        if artifact.kind == "table" and artifact.artifact_id.startswith("reference-table-"):
            selected_tables = record.last_result.get("raw_state", {}).get("selected_tables", [])
            if isinstance(selected_tables, list) and 0 <= artifact_index < len(selected_tables):
                path_value = str(selected_tables[artifact_index].get("path", "")).strip()
                if path_value:
                    return ensure_path_within_workspace(resolve_repo_path(path_value))
        if artifact.kind == "table" and artifact.artifact_id.startswith("table-"):
            final_tables = record.last_result.get("raw_state", {}).get("final_tables", [])
            if 0 <= artifact_index < len(final_tables):
                path_value = str(final_tables[artifact_index].get("path", "")).strip()
                if path_value:
                    return ensure_path_within_workspace(resolve_repo_path(path_value))
        if artifact.kind == "plot_json":
            raw_state = record.last_result.get("raw_state", {})
            plot_source = raw_state.get("final_plots", [])
            plot_files = build_plot_artifact_files(
                plot_source if isinstance(plot_source, list) else []
            )
            if 0 <= artifact_index < len(plot_files):
                candidate_path = plot_files[artifact_index].get("path")
                if isinstance(candidate_path, Path):
                    return ensure_path_within_workspace(candidate_path)
        if artifact.artifact_id.startswith("artifact-"):
            final_artifacts = record.last_result.get("raw_state", {}).get("final_artifacts", [])
            if isinstance(final_artifacts, list) and 0 <= artifact_index < len(final_artifacts):
                artifact_payload = final_artifacts[artifact_index]
                if isinstance(artifact_payload, dict):
                    path_value = str(artifact_payload.get("path", "")).strip()
                    if path_value:
                        return ensure_path_within_workspace(resolve_repo_path(path_value))
    raise HTTPException(status_code=404, detail="Artifact not found.")


def resolve_answer_plots(state: dict[str, Any]) -> list[dict[str, Any]]:
    plots = state.get("answer_plots", [])
    if not isinstance(plots, list) or not plots:
        plots = state.get("plots", [])
    if isinstance(plots, list) and plots:
        normalized_plots: list[dict[str, Any]] = []
        for item in plots:
            if not isinstance(item, dict):
                continue
            plotly_json = item.get("plotly_json", {})
            if not isinstance(plotly_json, dict) or not plotly_json:
                continue
            normalized_plots.append(
                {
                    "tool": str(item.get("tool", "")).strip(),
                    "title": str(item.get("title", "")).strip(),
                    "plotly_json": plotly_json,
                }
            )
        if normalized_plots:
            return normalized_plots

    legacy_plot = _resolve_legacy_answer_plotly_json(state)
    if legacy_plot:
        return [{"tool": "", "title": "", "plotly_json": legacy_plot}]
    return []


def _resolve_legacy_answer_plotly_json(state: dict[str, Any]) -> dict[str, Any]:
    plotly_json = state.get("answer_plotly_json", {})
    if isinstance(plotly_json, dict) and plotly_json:
        return plotly_json

    plotly_json = state.get("plotly_json", {})
    if isinstance(plotly_json, dict) and plotly_json:
        return plotly_json

    return {}


def load_sentia_agents_answer_plots(artifacts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    plots: list[dict[str, Any]] = []
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            continue
        if str(artifact.get("artifact_type", "")).strip() != "plotly_json":
            continue
        path_value = str(artifact.get("path", "")).strip()
        if not path_value:
            continue
        try:
            path = ensure_path_within_workspace(resolve_repo_path(path_value))
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(payload, dict):
            continue
        plotly_json = payload.get("plotly_json", payload)
        if not isinstance(plotly_json, dict) or not plotly_json:
            continue
        plots.append(
            {
                "tool": AGENT_CORE_VERSION,
                "title": str(artifact.get("description", "")).strip() or path.name,
                "plotly_json": plotly_json,
                "path": path_value,
                "source": AGENT_CORE_VERSION,
            }
        )
    return plots


def serialize_result(
    session_id: str,
    state: dict[str, Any],
    timeline: list[dict[str, str]],
) -> ChatResult:
    plots = resolve_answer_plots(state)

    result = ChatResult(
        session_id=session_id,
        final_answer=str(state.get("final_answer", "")).strip(),
        answer_plots=plots,
        conversation_history=normalize_history(state.get("conversation_history", [])),
        trace=[
            str(item).strip()
            for item in state.get("trace", [])
            if str(item).strip()
        ] if isinstance(state.get("trace", []), list) else [],
        answer_response_id=str(state.get("answer_response_id", "")).strip(),
        answer_conversation_id=str(state.get("answer_conversation_id", "")).strip(),
        artifacts=build_artifacts(session_id, state),
        timeline=[TimelineEvent.model_validate(item) for item in timeline],
        provenance=build_provenance(state),
    )
    return result


def build_session_snapshot(session_id: str, record: SessionRecord) -> SessionSnapshot:
    last_result = record.last_result or None
    parsed_result = None
    if last_result:
        raw_state = last_result.get("raw_state", {})
        serializable_result = {key: value for key, value in last_result.items() if key != "raw_state"}
        parsed_result = ChatResult.model_validate(serializable_result)
        if isinstance(raw_state, dict):
            parsed_result.artifacts = build_artifacts(session_id, raw_state)
    created_at = str(record.created_at or "").strip() or now_iso()
    updated_at = str(record.updated_at or "").strip() or created_at
    history = normalize_history(record.carry_state.get("conversation_history", []))
    return SessionSnapshot(
        session_id=session_id,
        busy=record.busy,
        created_at=created_at,
        updated_at=updated_at,
        title=resolve_session_title(record, history),
        pinned=bool(record.pinned),
        can_retry_failed_step=can_retry_failed_step(record),
        uploaded_inputs=[
            UploadedInputItem.model_validate(item)
            for item in normalize_uploaded_inputs(record.carry_state.get("uploaded_inputs", []))
        ],
        conversation_history=history,
        last_result=parsed_result,
    )


def _sanitize_uploaded_filename(filename: str) -> str:
    candidate = Path(str(filename or "").strip()).name
    cleaned = candidate.replace("\x00", "").strip()
    return cleaned or "upload.bin"


def _build_uploaded_input_entry(*, stored_path: Path, upload: UploadFile, size_bytes: int) -> dict[str, Any]:
    relative_path = workspace_relative_path(stored_path)
    return {
        "path": relative_path,
        "filename": stored_path.name,
        "original_filename": _sanitize_uploaded_filename(upload.filename or ""),
        "size_bytes": max(0, size_bytes),
        "media_type": str(upload.content_type or "").strip(),
        "uploaded_at": now_iso(),
    }


def get_or_create_session(session_id: str | None = None) -> tuple[str, SessionRecord]:
    with _session_lock:
        if session_id and session_id in _sessions:
            return session_id, _sessions[session_id]

        new_session_id = session_id or uuid4().hex
        timestamp = now_iso()
        record = _sessions.setdefault(
            new_session_id,
            SessionRecord(created_at=timestamp, updated_at=timestamp),
        )
        if not record.created_at:
            record.created_at = timestamp
        if not record.updated_at:
            record.updated_at = record.created_at
        return new_session_id, record


def get_existing_session(session_id: str) -> SessionRecord:
    with _session_lock:
        record = _sessions.get(session_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        return record


def build_export_payload(session_id: str, record: SessionRecord) -> dict[str, Any]:
    snapshot = build_session_snapshot(session_id, record)
    raw_state = deepcopy(record.last_result.get("raw_state", {}))
    if not isinstance(raw_state, dict):
        raw_state = {}
    return {
        "exported_at": now_iso(),
        "session": snapshot.model_dump(),
        "raw_state": raw_state,
    }


def _md_escape(value: str) -> str:
    text = str(value or "")
    return text.replace("\r\n", "\n")


def is_readable_timeline_event(event: dict[str, Any]) -> bool:
    """Return whether a timeline event contains a non-empty message."""
    message = str(event.get("message", "")).strip()
    return bool(message)


def build_markdown_export(payload: dict[str, Any]) -> str:
    session = payload.get("session", {})
    if not isinstance(session, dict):
        session = {}
    last_result = session.get("last_result", {})
    if not isinstance(last_result, dict):
        last_result = {}
    provenance = last_result.get("provenance", {})
    if not isinstance(provenance, dict):
        provenance = {}

    lines: list[str] = []
    session_id = str(session.get("session_id", "")).strip()
    title = str(session.get("title", "")).strip() or "Untitled chat"
    created_at = str(session.get("created_at", "")).strip()
    updated_at = str(session.get("updated_at", "")).strip()
    final_answer = str(last_result.get("final_answer", "")).strip()
    artifacts = last_result.get("artifacts", [])
    timeline = last_result.get("timeline", [])
    work_trace = last_result.get("work_trace", [])
    history = session.get("conversation_history", [])

    lines.append(f"# Chat Export: {title}")
    lines.append("")
    lines.append(f"- Exported at: {payload.get('exported_at', '')}")
    lines.append(f"- Session ID: `{session_id}`")
    lines.append(f"- Created at: {created_at}")
    lines.append(f"- Updated at: {updated_at}")
    lines.append("")

    lines.append("## Sandbox Work Trace")
    lines.append("")
    if isinstance(work_trace, list) and work_trace:
        grouped_trace: list[dict[str, str]] = []
        for item in work_trace:
            if not isinstance(item, dict):
                continue
            kind = str(item.get("kind", "work")).strip().title()
            timestamp = str(item.get("timestamp", "")).strip()
            content = _md_escape(str(item.get("content", "")))
            if grouped_trace and grouped_trace[-1]["kind"] == kind:
                grouped_trace[-1]["content"] += content
                continue
            grouped_trace.append({"kind": kind, "timestamp": timestamp, "content": content})
        for item in grouped_trace:
            kind = item["kind"]
            timestamp = item["timestamp"]
            content = item["content"]
            lines.append(f"### {kind}" + (f" — {timestamp}" if timestamp else ""))
            lines.append("")
            fence = "`" * max(3, max((len(run) for run in re.findall(r"`+", content)), default=0) + 1)
            language = "python" if kind.lower() == "code" else "text"
            lines.extend([f"{fence}{language}", content or "(empty)", fence, ""])
    else:
        lines.append("(no sandbox work trace recorded)")
        lines.append("")

    lines.append("## Final Answer")
    lines.append("")
    lines.append(_md_escape(final_answer or "(No final answer recorded.)"))
    lines.append("")

    lines.append("## Provenance")
    lines.append("")
    lines.append(f"- Decision: {provenance.get('decision', '') or '(unknown)'}")
    lines.append(f"- Decision reason: {provenance.get('decision_reason', '') or '(none)'}")
    lines.append(f"- Requested semantic: {provenance.get('requested_semantic', '') or '(none)'}")
    lines.append(f"- Requested scope: `{json.dumps(provenance.get('requested_scope', {}), ensure_ascii=False)}`")
    route = provenance.get("route", {})
    if not isinstance(route, dict):
        route = {}
    lines.append(f"- Route mode: {route.get('mode', '') or '(unknown)'}")
    lines.append(f"- Route confidence: {route.get('confidence', '(unknown)')}")
    lines.append(f"- Route override: {route.get('override', '') or '(none)'}")
    if str(route.get("reasoning", "")).strip():
        lines.append(f"- Route reasoning: {route.get('reasoning', '')}")
    refinement = provenance.get("refinement", {})
    if not isinstance(refinement, dict):
        refinement = {}
    if str(refinement.get("strategy", "")).strip():
        lines.append(f"- Refinement strategy: {refinement.get('strategy', '')}")
    versions = provenance.get("versions", {})
    if isinstance(versions, dict):
        lines.append(f"- Router version: {versions.get('router', '') or '(unknown)'}")

    selected_tables = provenance.get("selected_tables", [])
    if isinstance(selected_tables, list) and selected_tables:
        table_summaries = []
        for item in selected_tables:
            if not isinstance(item, dict):
                continue
            table_id = str(item.get("table_id", "")).strip() or "(no table_id)"
            path_value = str(item.get("path", "")).strip() or "(no path)"
            table_summaries.append(f"{table_id} @ {path_value}")
        lines.append(f"- Selected tables: {', '.join(table_summaries) if table_summaries else '(none)'}")
    else:
        lines.append("- Selected tables: (none)")

    interpretation_tool = provenance.get("interpretation_tool", {})
    if not isinstance(interpretation_tool, dict):
        interpretation_tool = {}
    lines.append(f"- Interpretation tool: {interpretation_tool.get('name', '') or '(none)'}")
    lines.append(f"- Interpretation parameters: `{json.dumps(interpretation_tool.get('parameters', {}), ensure_ascii=False)}`")
    lines.append("")

    lines.append("## Artifacts")
    lines.append("")
    if isinstance(artifacts, list) and artifacts:
        for artifact in artifacts:
            if not isinstance(artifact, dict):
                continue
            label = str(artifact.get("label", "")).strip() or str(artifact.get("filename", "")).strip() or "Artifact"
            kind = str(artifact.get("kind", "")).strip() or "artifact"
            filename = str(artifact.get("filename", "")).strip()
            url = str(artifact.get("download_url", "")).strip()
            lines.append(f"- {label} ({kind})")
            if filename:
                lines.append(f"  - Filename: {filename}")
            if url:
                lines.append(f"  - Download URL: {url}")
    else:
        lines.append("- (none)")
    lines.append("")

    lines.append("## Timeline")
    lines.append("")
    readable_timeline = [
        event for event in timeline
        if isinstance(event, dict) and is_readable_timeline_event(event)
    ] if isinstance(timeline, list) else []
    if readable_timeline:
        for event in readable_timeline:
            timestamp = str(event.get("timestamp", "")).strip()
            node = str(event.get("node", "")).strip() or "agent"
            message = str(event.get("message", "")).strip()
            lines.append(f"- [{timestamp}] {node}: {_md_escape(message)}")
    else:
        lines.append("- (none)")
    lines.append("")

    lines.append("## Conversation")
    lines.append("")
    if isinstance(history, list) and history:
        for item in history:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role", "")).strip() or "assistant"
            content = str(item.get("content", "")).strip()
            lines.append(f"### {role.title()}")
            lines.append("")
            lines.append(_md_escape(content))
            lines.append("")
    else:
        lines.append("(no conversation history)")
        lines.append("")

    return "\n".join(lines).strip() + "\n"


def _sentia_agents_table_payload(table: dict[str, Any]) -> dict[str, Any]:
    path_value = normalize_sandbox_workspace_path(str(table.get("path", "")).strip())
    readme_path = normalize_sandbox_workspace_path(str(table.get("readme_path", "")).strip())
    return {
        "table_id": str(table.get("table_id", "")).strip(),
        "path": path_value,
        "readme_path": readme_path,
        "file_name": Path(path_value).name if path_value else "",
        "source": AGENT_CORE_VERSION,
        "semantic_description": str(table.get("semantic_description", "")).strip(),
        "columns": table.get("columns", []) if isinstance(table.get("columns", []), list) else [],
        "score": table.get("score", 0.0),
        "reason": str(table.get("reason", "")).strip(),
    }


def _normalize_sentia_agents_artifact(artifact: dict[str, Any]) -> dict[str, Any]:
    return {
        "artifact_id": str(artifact.get("artifact_id", "")).strip(),
        "artifact_type": str(artifact.get("artifact_type", "")).strip() or "artifact",
        "path": normalize_sandbox_workspace_path(str(artifact.get("path", "")).strip()),
        "description": str(artifact.get("description", "")).strip(),
    }


def format_prior_tables_for_sentia_agents(final_tables: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for table in final_tables:
        if not isinstance(table, dict):
            continue
        table_id = str(table.get("table_id", "")).strip()
        path = str(table.get("path", "")).strip()
        description = str(table.get("semantic_description", "")).strip()
        if not (table_id or path):
            continue
        parts = []
        if table_id:
            parts.append(f"table_id={table_id}")
        if path:
            parts.append(f"path={path}")
        readme_path = str(table.get("readme_path", "")).strip()
        if readme_path:
            parts.append(f"readme_path={readme_path}")
        if description:
            parts.append(f"description={description}")
        lines.append("- " + " | ".join(parts))
    if not lines:
        return ""
    return (
        "Prior selected tables (from the previous turn — reuse these if they clearly cover the "
        "new request without needing additional data):\n"
        + "\n".join(lines)
    )


def format_uploaded_inputs_for_sentia_agents(uploaded_inputs: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for index, uploaded_input in enumerate(uploaded_inputs, start=1):
        path = str(uploaded_input.get("path", "")).strip()
        if not path:
            continue
        original_filename = str(uploaded_input.get("original_filename", "")).strip()
        media_type = str(uploaded_input.get("media_type", "")).strip()
        size_bytes = int(uploaded_input.get("size_bytes") or 0)
        details = [f"path={path}"]
        if original_filename:
            details.append(f"original_filename={original_filename}")
        if media_type:
            details.append(f"media_type={media_type}")
        if size_bytes > 0:
            details.append(f"size_bytes={size_bytes}")
        lines.append(f"{index}. " + "; ".join(details))

    if not lines:
        return ""

    return (
        "Uploaded files are mounted in the sandbox and available via these relative paths:\n"
        + "\n".join(lines)
        + "\nUploaded-file routing policy: if the user explicitly asks for uploaded/attached file only, "
        "use only these uploaded paths and do not use analytic-ready tables. If the user explicitly asks "
        "for analytic-ready, catalog, existing, or project tables, read analytic_ready_tables/README.md "
        "and treat uploaded files only as optional reference context. If uploaded files "
        "are present but the user is ambiguous, prefer the uploaded files for the current request, but "
        "inspect whether they contain the needed columns before answering; use README-listed tables only when "
        "the uploaded files clearly cannot answer or the user asks to combine both sources."
    )


def build_state_from_sentia_agents_payload(
    *,
    payload: dict[str, Any],
    question: str,
    previous_history: list[dict[str, Any]],
    uploaded_inputs: list[dict[str, Any]],
    catalog_reasoning: str = "",
) -> dict[str, Any]:
    tables = [
        _sentia_agents_table_payload(table)
        for table in payload.get("tables", [])
        if isinstance(table, dict)
    ] if isinstance(payload.get("tables", []), list) else []
    reference_tables = [
        _sentia_agents_table_payload(table)
        for table in payload.get("reference_tables", [])
        if isinstance(table, dict)
    ] if isinstance(payload.get("reference_tables", []), list) else []
    artifacts = [
        _normalize_sentia_agents_artifact(artifact)
        for artifact in payload.get("artifacts", [])
        if isinstance(artifact, dict)
    ] if isinstance(payload.get("artifacts", []), list) else []
    answer_plots = load_sentia_agents_answer_plots(artifacts)
    answer = str(payload.get("answer", "")).strip()
    diagnostics = payload.get("diagnostics", [])
    if not isinstance(diagnostics, list):
        diagnostics = []
    route = str(payload.get("route", "")).strip()
    return {
        "agent_core": AGENT_CORE_VERSION,
        "user_question": question,
        "final_answer": answer,
        "conversation_history": append_conversation_turn(
            previous_history,
            user_question=question,
            assistant_answer=answer,
            plots=answer_plots,
        ),
        "selected_tables": reference_tables or tables,
        "final_tables": tables,
        "final_artifacts": artifacts,
        "final_plots": [],
        "answer_plots": answer_plots,
        "uploaded_inputs": uploaded_inputs,
        "decision": route,
        "decision_reason": "; ".join(str(item) for item in diagnostics if str(item).strip()),
        "diagnostics": diagnostics,
        "catalog_reasoning": catalog_reasoning,
        "route": route,
        "trace": [f"sentia_agents route={route or 'unknown'}"],
        "answer_conversation_id": str(payload.get("session_id", "")).strip(),
    }


def _readable_tool_output(raw: str) -> str:
    """Convert a tool output string to a human-readable log line.

    Structured tool outputs (AnalyticsResult, VisualizationResult, etc.) are
    serialized JSON. We extract diagnostics and code rather than dumping the
    raw JSON, which would expose the full answer text and large artifact lists.
    """
    try:
        parsed = json.loads(raw)
    except Exception:
        return raw[:1000]
    if not isinstance(parsed, dict):
        return raw[:1000]

    parts: list[str] = []
    diags = parsed.get("diagnostics", [])
    if isinstance(diags, list) and diags:
        parts.append("Diagnostics:\n" + "\n".join(f"  • {d}" for d in diags[:6]))
    code = str(parsed.get("code", "")).strip()
    if code:
        parts.append("Code executed:\n" + code[:400])
    summary = str(parsed.get("summary", "")).strip()
    if summary:
        parts.append(f"Summary: {summary[:200]}")
    # Fall back to a minimal JSON subset if nothing else is available
    if not parts:
        keys = [k for k in parsed if k not in {"answer", "artifacts", "plots", "selected_tables", "plot_ready_tables"}]
        fallback = {k: parsed[k] for k in keys[:4]}
        parts.append(json.dumps(fallback, default=str)[:500])
    return "\n\n".join(parts)


def sentia_agents_stream_payload_to_ws(
    *,
    session_id: str,
    event: dict[str, Any],
) -> dict[str, Any] | None:
    event_type = str(event.get("type", "")).strip()
    timestamp = now_iso()
    if event_type == "text_delta":
        # Structured-output text deltas are raw JSON fragments. The user-facing
        # answer is emitted once from the manager final_output below.
        return None
    if event_type == "reasoning_delta":
        return {
            "type": "reasoning_delta",
            "session_id": session_id,
            "node": "analytics",
            "delta": str(event.get("delta", "")),
            "item_id": str(event.get("item_id", "")),
            "timestamp": timestamp,
        }
    if event_type == "tool_delta":
        return {
            "type": "code_delta",
            "session_id": session_id,
            "node": "analytics",
            "delta": str(event.get("delta", "")),
            "item_id": str(event.get("item_id", "")),
            "timestamp": timestamp,
        }
    if event_type == "tool_output":
        raw = str(event.get("output_preview", ""))
        content = _readable_tool_output(raw)
        return {
            "type": "logs",
            "session_id": session_id,
            "node": "analytics",
            "message": content[:300].strip(),
            "content": content,
            "item_id": str(event.get("item_id", "")),
            "timestamp": timestamp,
            "event_kind": "tool_result",
        }
    if event_type == "tool_call":
        tool_name = str(event.get("tool_name", "")).strip() or "tool"
        label = _TOOL_LABELS.get(tool_name, f"Running {tool_name}")
        return {
            "type": "phase",
            "session_id": session_id,
            "node": "analytics",
            "message": label,
            "tool_name": tool_name,
            "timestamp": timestamp,
            "event_kind": "tool_call",
        }
    if event_type == "agent_updated":
        agent = str(event.get("agent", "")).strip() or "agent"
        return {
            "type": "status",
            "session_id": session_id,
            "node": agent,
            "message": "Active",
            "timestamp": timestamp,
            "event_kind": "agent",
        }
    if event_type == "artifact_export_started":
        return {
            "type": "artifact",
            "session_id": session_id,
            "node": "analytics",
            "message": "Collecting generated artifacts.",
            "timestamp": timestamp,
            "event_kind": "artifact_export",
        }
    return None


async def run_agent_for_session(
    *,
    session_id: str | None,
    question: str,
    status_callback: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
) -> ChatResult:
    cleaned_question = question.strip()
    if not cleaned_question:
        raise HTTPException(status_code=400, detail="Question must not be empty.")

    resolved_session_id, record = get_or_create_session(session_id)
    with _session_lock:
        if record.busy:
            raise HTTPException(
                status_code=409,
                detail="This session is already processing another request.",
            )
        if not record.created_at:
            record.created_at = now_iso()
        record.busy = True
        record.stop_requested = False
        record.updated_at = now_iso()
        current_state = deepcopy(record.carry_state)

    current_state["user_question"] = cleaned_question
    uploaded_inputs = normalize_uploaded_inputs(current_state.get("uploaded_inputs", []))
    upload_context = format_uploaded_inputs_for_sentia_agents(uploaded_inputs)
    prior_tables_context = format_prior_tables_for_sentia_agents(
        current_state.get("final_tables", []) or []
    )
    context_parts = [p for p in [prior_tables_context, upload_context] if p]
    agent_request = (
        cleaned_question if not context_parts
        else f"{cleaned_question}\n\n" + "\n\n".join(context_parts)
    )
    timeline: list[dict[str, str]] = [
        {
            "timestamp": now_iso(),
            "node": "sentia_agents",
            "message": f"Question received: {cleaned_question}",
            "event_type": "start",
        }
    ]
    work_trace: list[dict[str, str]] = []

    def finalize_record(result: ChatResult) -> None:
        persisted_result = result.model_dump()
        persisted_result["raw_state"] = build_persisted_raw_state(current_state)
        with _session_lock:
            record.carry_state = extract_carry_state(current_state)
            record.last_result = persisted_result
            record.busy = False
            record.stop_requested = False
            record.updated_at = now_iso()
        persist_sessions()

    def release_record() -> None:
        with _session_lock:
            record.busy = False
            record.stop_requested = False
            record.updated_at = now_iso()
        persist_sessions()

    def _make_sandbox_stream_cb(
        sid: str,
        tl: list[dict[str, str]],
        cb: Callable[[dict[str, Any]], Awaitable[None]] | None,
    ) -> Callable[[dict[str, Any]], None]:
        def _cb(event: dict[str, Any]) -> None:
            ws_payload = sentia_agents_stream_payload_to_ws(session_id=sid, event=event)
            if ws_payload is None:
                return
            if ws_payload.get("type") == "code_delta" and str(ws_payload.get("delta", "")):
                work_trace.append({"kind": "code", "timestamp": str(ws_payload.get("timestamp", "")), "content": str(ws_payload["delta"])})
            elif ws_payload.get("type") == "logs" and str(ws_payload.get("content", "")):
                work_trace.append({"kind": "logs", "timestamp": str(ws_payload.get("timestamp", "")), "content": str(ws_payload["content"])})
            elif ws_payload.get("type") == "reasoning_delta" and str(ws_payload.get("delta", "")):
                work_trace.append({"kind": "reasoning", "timestamp": str(ws_payload.get("timestamp", "")), "content": str(ws_payload["delta"])})
            tl.append({
                "timestamp": str(ws_payload.get("timestamp", now_iso())),
                "node": str(ws_payload.get("node", "agent")),
                "message": str(ws_payload.get("message", "")),
                "event_type": ws_payload.get("event_kind") or (
                    "status" if ws_payload["type"] == "status" else "stream"
                ),
            })
            if cb is not None:
                asyncio.ensure_future(cb(ws_payload))
        return _cb

    try:
        final_payload: dict[str, Any] | None = None
        last_tool_name = ""
        catalog_reasoning = ""
        selected_reference_tables: list[dict[str, Any]] = []
        set_sandbox_stream_callback(
            _make_sandbox_stream_cb(resolved_session_id, timeline, status_callback)
        )
        await emit_status_event(
            timeline=timeline,
            status_callback=status_callback,
            payload={
                "type": "status",
                "session_id": resolved_session_id,
                "node": "analytics",
                "message": "Starting analytics run.",
                "timestamp": now_iso(),
            },
        )

        async for event in stream_agent(agent_request, session_id=resolved_session_id):
            event_type = str(event.get("type", "")).strip()

            if is_stop_requested(resolved_session_id):
                final_payload = {
                    "answer": "Stopped at your request.",
                    "session_id": resolved_session_id,
                    "route": "no_coverage",
                    "tables": [],
                    "artifacts": [],
                    "diagnostics": ["Run cancelled by user request."],
                }
                break

            # Track manager-level tool calls so we know which tool owns each output.
            if event_type == "tool_call":
                last_tool_name = str(event.get("tool_name", "")).strip()

            if event_type == "tool_output" and last_tool_name == "run_analytics_sandbox":
                raw_tool_output = str(event.get("output", event.get("output_preview", "")))
                try:
                    parsed_tool_output = json.loads(raw_tool_output)
                except (TypeError, json.JSONDecodeError):
                    parsed_tool_output = {}
                if isinstance(parsed_tool_output, dict):
                    raw_selected_tables = parsed_tool_output.get("selected_tables", [])
                    if isinstance(raw_selected_tables, list):
                        selected_reference_tables = [
                            table for table in raw_selected_tables if isinstance(table, dict)
                        ]

            if event_type == "final_output":
                payload = event.get("payload", {})
                final_payload = payload if isinstance(payload, dict) else {"answer": str(payload)}
                answer_text = str(final_payload.get("answer", "")).strip()
                if answer_text and status_callback:
                    await status_callback({
                        "type": "answer_delta",
                        "session_id": resolved_session_id,
                        "node": "analytics",
                        "delta": answer_text,
                        "timestamp": now_iso(),
                    })
                continue
            # Skip raw JSON fragments from structured output schema.
            if event_type == "text_delta":
                continue
            # Skip manager-level tool argument deltas — they are raw JSON input fragments
            # (e.g. {"input": "session_id=..."}) that are not useful to display.
            # Actual code from sandbox agents arrives via _on_sandbox_stream.
            if event_type == "tool_delta":
                continue
            # Skip manager-level tool outputs — sandbox results arrive via _on_sandbox_stream.
            if event_type == "tool_output":
                continue

            ws_payload = sentia_agents_stream_payload_to_ws(
                session_id=resolved_session_id,
                event=event,
            )
            if ws_payload is None:
                continue
            if ws_payload.get("type") in {"reasoning_delta", "code_delta", "logs"}:
                kind = {"reasoning_delta": "reasoning", "code_delta": "code", "logs": "logs"}[ws_payload["type"]]
                content = str(ws_payload.get("content", "") if kind == "logs" else ws_payload.get("delta", ""))
                if content:
                    work_trace.append({"kind": kind, "timestamp": str(ws_payload.get("timestamp", "")), "content": content})
            await emit_status_event(
                timeline=timeline,
                status_callback=status_callback,
                payload=ws_payload,
                event_type=ws_payload.get("event_kind") or ("status" if ws_payload["type"] == "status" else "stream"),
            )

        set_sandbox_stream_callback(None)

        if is_stop_requested(resolved_session_id):
            final_payload = {
                "answer": "Stopped at your request.",
                "session_id": resolved_session_id,
                "route": "no_coverage",
                "tables": [],
                "artifacts": [],
                "diagnostics": ["Run cancelled by user request."],
            }

        if final_payload is None:
            final_payload = {"answer": "The agent run finished without a final response.", "session_id": resolved_session_id}

        if selected_reference_tables:
            final_payload["reference_tables"] = selected_reference_tables

        current_state.clear()
        current_state.update(
            build_state_from_sentia_agents_payload(
                payload=final_payload,
                question=cleaned_question,
                previous_history=record.carry_state.get("conversation_history", []),
                uploaded_inputs=uploaded_inputs,
                catalog_reasoning=catalog_reasoning,
            )
        )

        timeline.append(
            {
                "timestamp": now_iso(),
                "node": "analytics",
                "message": "Run completed.",
                "event_type": "complete",
            }
        )
        result = serialize_result(resolved_session_id, current_state, timeline)
        result.work_trace = work_trace
        finalize_record(result)
        flush_agent_traces()
        return result
    except SandboxUnavailableError as exc:
        set_sandbox_stream_callback(None)
        release_record()
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception:
        set_sandbox_stream_callback(None)
        release_record()
        raise


async def retry_failed_step_for_session(
    *,
    session_id: str,
    status_callback: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
) -> ChatResult:
    raise HTTPException(
        status_code=409,
        detail="Retry from a LangGraph workflow step is not available when using sentia_agents.",
    )


@app.get("/", response_class=HTMLResponse)
async def serve_index() -> HTMLResponse:
    return HTMLResponse(REACT_INDEX_PATH.read_text(encoding="utf-8"))


@app.get("/favicon.ico", include_in_schema=False)
async def serve_favicon() -> Response:
    if FAVICON_PATH.exists():
        return FileResponse(FAVICON_PATH, media_type="image/svg+xml")
    return Response(status_code=204)


@app.get("/api/health")
async def healthcheck() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/sandbox/status", response_model=SandboxWarmupStatus)
async def sandbox_status() -> SandboxWarmupStatus:
    return get_sandbox_warmup_status()


@app.post("/api/sandbox/warmup", response_model=SandboxWarmupStatus)
async def sandbox_warmup() -> SandboxWarmupStatus:
    return start_sandbox_warmup()


@app.get("/api/config", response_model=AppConfigStatus)
async def get_app_config() -> AppConfigStatus:
    return app_config_status()


@app.post("/api/config", response_model=AppConfigStatus)
async def update_app_config(request: AppConfigUpdateRequest) -> AppConfigStatus:
    api_key = request.openai_api_key.strip()
    if not api_key:
        raise HTTPException(status_code=400, detail="OpenAI API key must not be empty.")
    write_app_env_value("OPENAI_API_KEY", api_key)
    return app_config_status()


@app.post("/api/audio/transcriptions")
async def transcribe_audio(file: UploadFile = File(...)) -> dict[str, str]:
    audio_bytes = await file.read()
    await file.close()

    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Audio input must not be empty.")

    client = get_openai_client()
    try:
        transcription = client.audio.transcriptions.create(
            file=(file.filename or "voice-input.webm", audio_bytes, file.content_type or "audio/webm"),
            model=VOICE_TRANSCRIPTION_MODEL,
            response_format="text",
        )
    except Exception as exc:
        logger.exception("Audio transcription failed")
        raise HTTPException(status_code=502, detail=f"Audio transcription failed: {exc}") from exc

    text = str(transcription or "").strip()
    if not text:
        raise HTTPException(status_code=502, detail="Audio transcription returned no text.")

    return {"text": text}


@app.post("/api/audio/speech")
async def synthesize_speech(request: SpeechSynthesisRequest) -> Response:
    text = " ".join(str(request.text or "").split())
    if not text:
        raise HTTPException(status_code=400, detail="Text must not be empty.")
    if len(text) > 600:
        text = text[:600].rstrip()

    client = get_openai_client()
    try:
        audio_response = client.audio.speech.create(
            model=VOICE_SYNTHESIS_MODEL,
            voice=request.voice or DEFAULT_VOICE,
            input=text,
            instructions=VOICE_SYNTHESIS_INSTRUCTIONS,
            response_format="wav",
        )
        audio_bytes = audio_response.read()
    except Exception as exc:
        logger.exception("Speech synthesis failed")
        raise HTTPException(status_code=502, detail=f"Speech synthesis failed: {exc}") from exc

    return Response(content=audio_bytes, media_type="audio/wav")


@app.get("/api/sessions", response_model=list[SessionListItem])
async def list_sessions(q: str = Query(default="")) -> list[SessionListItem]:
    cleaned_query = q.strip()
    with _session_lock:
        items: list[SessionListItem] = []
        for session_id, record in _sessions.items():
            history = normalize_history(record.carry_state.get("conversation_history", []))
            if not session_matches_query(record, history, cleaned_query):
                continue
            items.append(build_session_list_item(session_id, record, history=history))
    items.sort(
        key=lambda item: (
            0 if item.pinned else 1,
            -parse_iso_timestamp(item.updated_at or item.created_at),
        )
    )
    return items


@app.post("/api/sessions", response_model=SessionSnapshot)
async def create_session() -> SessionSnapshot:
    session_id, record = get_or_create_session()
    persist_sessions()
    return build_session_snapshot(session_id, record)


@app.get("/api/sessions/{session_id}", response_model=SessionSnapshot)
async def get_session(session_id: str) -> SessionSnapshot:
    record = get_existing_session(session_id)
    return build_session_snapshot(session_id, record)


@app.post("/api/sessions/{session_id}/uploads", response_model=SessionSnapshot)
async def upload_session_file(
    session_id: str,
    file: UploadFile = File(...),
) -> SessionSnapshot:
    record = get_existing_session(session_id)
    original_filename = _sanitize_uploaded_filename(file.filename or "")
    target_dir = USER_UPLOADS_DIR / session_id
    target_dir.mkdir(parents=True, exist_ok=True)
    stored_path = target_dir / f"{uuid4().hex}_{original_filename}"

    size_bytes = 0
    try:
        with stored_path.open("wb") as destination:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                destination.write(chunk)
                size_bytes += len(chunk)
    finally:
        await file.close()

    if size_bytes <= 0:
        try:
            stored_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise HTTPException(status_code=400, detail="Uploaded file must not be empty.")

    uploaded_entry = _build_uploaded_input_entry(
        stored_path=stored_path,
        upload=file,
        size_bytes=size_bytes,
    )

    with _session_lock:
        current_uploads = normalize_uploaded_inputs(record.carry_state.get("uploaded_inputs", []))
        current_uploads.append(uploaded_entry)
        record.carry_state["uploaded_inputs"] = current_uploads
        record.updated_at = now_iso()
        snapshot = build_session_snapshot(session_id, record)

    persist_sessions()
    return snapshot


@app.delete("/api/sessions/{session_id}/uploads/{upload_index}", response_model=SessionSnapshot)
async def delete_session_upload(session_id: str, upload_index: int) -> SessionSnapshot:
    if upload_index < 1:
        raise HTTPException(status_code=404, detail="Uploaded file not found.")

    with _session_lock:
        record = _sessions.get(session_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        if record.busy:
            raise HTTPException(
                status_code=409,
                detail="Cannot remove an uploaded file while the session is processing.",
            )

        current_uploads = normalize_uploaded_inputs(record.carry_state.get("uploaded_inputs", []))
        normalized_index = upload_index - 1
        if normalized_index >= len(current_uploads):
            raise HTTPException(status_code=404, detail="Uploaded file not found.")

        removed_upload = current_uploads.pop(normalized_index)
        record.carry_state["uploaded_inputs"] = current_uploads
        record.updated_at = now_iso()
        snapshot = build_session_snapshot(session_id, record)

    removed_path_value = str(removed_upload.get("path", "")).strip()
    if removed_path_value:
        candidate_path = ensure_path_within_workspace(resolve_repo_path(removed_path_value))
        session_upload_dir = (USER_UPLOADS_DIR / session_id).resolve()
        try:
            candidate_path.relative_to(session_upload_dir)
        except ValueError:
            candidate_path = None
        if candidate_path is not None and candidate_path.exists() and candidate_path.is_file():
            try:
                candidate_path.unlink()
            except OSError:
                pass

    try:
        session_upload_dir = USER_UPLOADS_DIR / session_id
        if session_upload_dir.exists() and not any(session_upload_dir.iterdir()):
            session_upload_dir.rmdir()
    except OSError:
        pass

    persist_sessions()
    return snapshot


@app.patch("/api/sessions/{session_id}", response_model=SessionSnapshot)
async def update_session(session_id: str, request: SessionUpdateRequest) -> SessionSnapshot:
    with _session_lock:
        record = _sessions.get(session_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Session not found.")

        if request.title is not None:
            record.title = request.title.strip()[:120]
        if request.pinned is not None:
            record.pinned = bool(request.pinned)
        record.updated_at = now_iso()

        snapshot = build_session_snapshot(session_id, record)

    persist_sessions()
    return snapshot


@app.delete("/api/sessions/{session_id}")
async def delete_session(session_id: str) -> dict[str, str]:
    upload_dir = USER_UPLOADS_DIR / session_id
    with _session_lock:
        record = _sessions.get(session_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        if record.busy:
            raise HTTPException(
                status_code=409,
                detail="Cannot delete a session while it is processing.",
            )
        del _sessions[session_id]

    persist_sessions()
    if upload_dir.exists():
        for path in upload_dir.iterdir():
            if not path.is_file():
                continue
            try:
                path.unlink()
            except OSError:
                pass
        try:
            upload_dir.rmdir()
        except OSError:
            pass
    return {"status": "deleted", "session_id": session_id}


@app.post("/api/sessions/{session_id}/stop")
async def stop_session_run(session_id: str) -> dict[str, str]:
    with _session_lock:
        record = _sessions.get(session_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        if not record.busy:
            return {"status": "idle", "session_id": session_id}
        record.stop_requested = True
        record.updated_at = now_iso()
        cancel_streaming_run(session_id)
        flush_agent_traces()

    persist_sessions()
    return {"status": "stopping", "session_id": session_id}


@app.post("/api/sessions/{session_id}/retry-failed-step", response_model=ChatResult)
async def retry_failed_step(session_id: str) -> ChatResult:
    return await retry_failed_step_for_session(session_id=session_id)


@app.get("/api/sessions/{session_id}/export")
async def export_session(
    session_id: str,
    format: str = Query(default="markdown"),
) -> Response:
    cleaned_format = format.strip().lower()
    if cleaned_format not in {"markdown", "json"}:
        raise HTTPException(status_code=400, detail="format must be 'markdown' or 'json'.")

    record = get_existing_session(session_id)
    payload = build_export_payload(session_id, record)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base_filename = f"session_{session_id[:8]}_{timestamp}"

    if cleaned_format == "json":
        content = json.dumps(payload, indent=2, ensure_ascii=False)
        filename = f"{base_filename}.json"
        return Response(
            content=content,
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    content = build_markdown_export(payload)
    filename = f"{base_filename}.md"
    return Response(
        content=content,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/artifacts/{session_id}/{artifact_id}")
async def download_artifact(session_id: str, artifact_id: str) -> FileResponse:
    record = get_existing_session(session_id)
    path = lookup_artifact_path(record, artifact_id)
    if not path.exists() or not path.is_file():
        raise HTTPException(status_code=404, detail="Artifact file is missing.")
    return FileResponse(path, filename=path.name)


@app.post("/api/chat", response_model=ChatResult)
async def chat(request: ChatRequest) -> ChatResult:
    return await run_agent_for_session(
        session_id=request.session_id,
        question=request.question,
    )


@app.websocket("/api/chat/ws")
async def chat_websocket(websocket: WebSocket) -> None:
    await websocket.accept()
    session_id = websocket.query_params.get("session_id")
    resolved_session_id, record = get_or_create_session(session_id)
    send_lock = asyncio.Lock()
    connection_open = True

    async def safe_send_json(payload: dict[str, Any]) -> bool:
        nonlocal connection_open
        if not connection_open:
            return False
        try:
            async with send_lock:
                await websocket.send_json(payload)
            return True
        except (WebSocketDisconnect, RuntimeError, OSError):
            connection_open = False
            return False

    async def stream_status(payload: dict[str, Any]) -> None:
        await safe_send_json(payload)

    async def heartbeat_until_stopped(stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=WEBSOCKET_HEARTBEAT_SECONDS)
                break
            sent = await safe_send_json(
                {
                    "type": "status",
                    "session_id": resolved_session_id,
                    "node": "analytics",
                    "message": "Still working.",
                    "timestamp": now_iso(),
                }
            )
            if not sent:
                break

    async def run_with_heartbeat(action: Callable[[], Awaitable[ChatResult]]) -> ChatResult:
        heartbeat_stop = asyncio.Event()
        heartbeat_task = asyncio.create_task(heartbeat_until_stopped(heartbeat_stop))
        try:
            return await action()
        finally:
            heartbeat_stop.set()
            heartbeat_task.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat_task

    async def run_survives_disconnect(action: Callable[[], Awaitable[ChatResult]]) -> ChatResult:
        """Run analytics independently of cancellation of this WebSocket handler."""
        run_task = asyncio.create_task(run_with_heartbeat(action))
        _detached_run_tasks.add(run_task)
        run_task.add_done_callback(_detached_run_tasks.discard)
        # shield() prevents handler cancellation from propagating into the
        # sandbox/agent task. The result is persisted and can be recovered by a
        # reconnecting client through the session endpoint.
        return await asyncio.shield(run_task)

    await safe_send_json(
        {
            "type": "session",
            "session": build_session_snapshot(resolved_session_id, record).model_dump(),
        }
    )

    try:
        while True:
            try:
                payload = await websocket.receive_json()
            except ValueError:
                await safe_send_json(
                    {
                        "type": "error",
                        "session_id": resolved_session_id,
                        "message": "WebSocket payload must be valid JSON.",
                    }
                )
                continue

            if not isinstance(payload, dict):
                await safe_send_json(
                    {
                        "type": "error",
                        "session_id": resolved_session_id,
                        "message": "WebSocket payload must be a JSON object.",
                    }
                )
                continue

            message_type = str(payload.get("type", "")).strip()

            if message_type not in {"ask", "retry_failed_step"}:
                await safe_send_json(
                    {
                        "type": "error",
                        "session_id": resolved_session_id,
                        "message": "Unsupported WebSocket message type.",
                    }
                )
                continue

            try:
                if message_type == "ask":
                    question = str(payload.get("question", "")).strip()
                    if not question:
                        await safe_send_json(
                            {
                                "type": "error",
                                "session_id": resolved_session_id,
                                "message": "Question must not be empty.",
                            }
                        )
                        continue
                    result = await run_survives_disconnect(
                        lambda: run_agent_for_session(
                            session_id=resolved_session_id,
                            question=question,
                            status_callback=stream_status,
                        )
                    )
                else:
                    result = await run_survives_disconnect(
                        lambda: retry_failed_step_for_session(
                            session_id=resolved_session_id,
                            status_callback=stream_status,
                        )
                    )
            except HTTPException as exc:
                await safe_send_json(
                    {
                        "type": "error",
                        "session_id": resolved_session_id,
                        "message": str(exc.detail),
                    }
                )
                continue
            except Exception as exc:
                await safe_send_json(
                    {
                        "type": "error",
                        "session_id": resolved_session_id,
                        "message": str(exc),
                    }
                )
                continue

            await safe_send_json(
                {
                    "type": "result",
                    "session_id": resolved_session_id,
                    "result": result.model_dump(),
                }
            )
    except WebSocketDisconnect:
        return


load_persisted_sessions()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Analytics Agent backend.")
    parser.add_argument("--host", default=os.getenv("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8000")))
    args = parser.parse_args()

    import uvicorn

    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
