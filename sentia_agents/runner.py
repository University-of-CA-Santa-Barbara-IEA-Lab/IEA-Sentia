from __future__ import annotations

import contextvars
import asyncio
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Callable
from uuid import uuid4

from agents import RunConfig, Runner, flush_traces
from openai.types.responses import (
    ResponseCodeInterpreterCallCodeDeltaEvent,
    ResponseCustomToolCallInputDeltaEvent,
    ResponseFunctionCallArgumentsDeltaEvent,
    ResponseMcpCallArgumentsDeltaEvent,
    ResponseReasoningSummaryTextDeltaEvent,
    ResponseReasoningTextDeltaEvent,
    ResponseTextDeltaEvent,
)

from .agents import manager_agent
from .config import settings
from .context import SentiaAgentsContext
from .memory import append_state_event, create_session
from .sandbox import (
    create_shared_sandbox_session,
    ensure_current_session_artifact_root,
    export_artifacts_from_session,
    run_config_with_shared_session,
)

_sandbox_stream_callback: contextvars.ContextVar[Callable[[dict[str, Any]], None] | None] = contextvars.ContextVar(
    "_sandbox_stream_callback", default=None
)
_active_streams: dict[str, Any] = {}
_ARTIFACT_PRODUCING_TOOL_NAMES = {
    "run_analytics_sandbox",
    "create_visualizations",
}
_trace_flush_lock = threading.Lock()
_trace_flush_running = False


class ArtifactExportController:
    def __init__(self) -> None:
        self.enabled = False

    def enable(self) -> None:
        self.enabled = True

    def should_export(self) -> bool:
        return self.enabled


def set_sandbox_stream_callback(cb: Callable[[dict[str, Any]], None] | None) -> None:
    _sandbox_stream_callback.set(cb)


def cancel_streaming_run(session_id: str) -> bool:
    streamed = _active_streams.get(session_id)
    if streamed is None:
        return False
    cancel = getattr(streamed, "cancel", None)
    if not callable(cancel):
        return False
    cancel()
    return True


def flush_agent_traces() -> None:
    global _trace_flush_running
    if settings.tracing_disabled:
        return
    with _trace_flush_lock:
        if _trace_flush_running:
            return
        _trace_flush_running = True

    def _flush_in_background() -> None:
        global _trace_flush_running
        try:
            flush_traces()
        except Exception:
            pass
        finally:
            with _trace_flush_lock:
                _trace_flush_running = False

    threading.Thread(target=_flush_in_background, name="sentia-agent-trace-flush", daemon=True).start()


def _payload_references_artifacts(payload: dict[str, Any]) -> bool:
    artifacts = payload.get("artifacts")
    return isinstance(artifacts, list) and any(isinstance(item, dict) for item in artifacts)


def _event_may_produce_artifacts(event_payload: dict[str, Any]) -> bool:
    if event_payload.get("type") != "tool_call":
        return False
    tool_name = str(event_payload.get("tool_name", "")).strip()
    return tool_name in _ARTIFACT_PRODUCING_TOOL_NAMES


@asynccontextmanager
async def _sandbox_run_config(
    workflow_name: str,
    session_id: str,
    *,
    export_controller: ArtifactExportController | None = None,
) -> AsyncIterator[RunConfig]:
    """Yield a RunConfig backed by a required shared Docker session."""
    client, session = await create_shared_sandbox_session(session_id)
    async with session:
        try:
            await ensure_current_session_artifact_root(session, session_id)
            yield run_config_with_shared_session(workflow_name, client, session, session_id=session_id)
        finally:
            if export_controller is None or export_controller.should_export():
                try:
                    await asyncio.wait_for(export_artifacts_from_session(session, session_id), timeout=45)
                except TimeoutError:
                    pass


def _model_dump(value: Any) -> dict[str, Any]:
    if hasattr(value, "model_dump"):
        return value.model_dump(exclude_unset=True)
    if isinstance(value, dict):
        return value
    return {"value": str(value)}


def _message_text(raw_item: Any) -> str:
    payload = _model_dump(raw_item)
    text_parts: list[str] = []
    for part in payload.get("content", []) if isinstance(payload, dict) else []:
        if isinstance(part, dict) and part.get("type") == "output_text":
            text_parts.append(str(part.get("text", "")))
    return "".join(text_parts)


def _with_optional_item_id(payload: dict[str, Any], raw_payload: dict[str, Any]) -> dict[str, Any]:
    item_id = str(raw_payload.get("item_id", ""))
    if item_id:
        payload["item_id"] = item_id
    return payload


def _normalize_stream_event(event: Any) -> dict[str, Any] | None:
    event_type = getattr(event, "type", event.__class__.__name__)

    if event_type == "raw_response_event":
        raw_data = getattr(event, "data", None)
        raw_payload = _model_dump(raw_data)
        raw_type = str(raw_payload.get("type", ""))
        if isinstance(raw_data, ResponseTextDeltaEvent) or raw_type == "response.output_text.delta":
            return _with_optional_item_id(
                {
                    "type": "text_delta",
                    "delta": str(raw_payload.get("delta", "")),
                    "raw_type": raw_type,
                },
                raw_payload,
            )
        if isinstance(raw_data, (ResponseReasoningSummaryTextDeltaEvent, ResponseReasoningTextDeltaEvent)) or raw_type in {
            "response.reasoning_summary_text.delta",
            "response.reasoning_text.delta",
        }:
            return _with_optional_item_id(
                {
                    "type": "reasoning_delta",
                    "delta": str(raw_payload.get("delta", "")),
                    "raw_type": raw_type,
                },
                raw_payload,
            )
        if isinstance(
            raw_data,
            (
                ResponseFunctionCallArgumentsDeltaEvent,
                ResponseCustomToolCallInputDeltaEvent,
                ResponseCodeInterpreterCallCodeDeltaEvent,
                ResponseMcpCallArgumentsDeltaEvent,
            ),
        ) or raw_type in {
            "response.function_call_arguments.delta",
            "response.custom_tool_call_input.delta",
            "response.code_interpreter_call_code.delta",
            "response.mcp_call_arguments.delta",
        }:
            return _with_optional_item_id(
                {
                    "type": "tool_delta",
                    "delta": str(raw_payload.get("delta", "")),
                    "raw_type": raw_type,
                },
                raw_payload,
            )
        return {"type": "raw_response_event", "raw_type": raw_type}

    if event_type == "agent_updated_stream_event":
        new_agent = getattr(event, "new_agent", None)
        return {
            "type": "agent_updated",
            "agent": getattr(new_agent, "name", str(new_agent)),
        }

    if event_type == "run_item_stream_event":
        item = getattr(event, "item", None)
        item_type = getattr(item, "type", item.__class__.__name__ if item is not None else "")
        payload: dict[str, Any] = {
            "type": "run_item",
            "name": getattr(event, "name", ""),
            "item_type": item_type,
        }
        if item_type == "message_output_item":
            text = _message_text(getattr(item, "raw_item", {}))
            if text:
                payload["text"] = text
        elif item_type == "tool_call_item":
            payload["type"] = "tool_call"
            payload["tool_name"] = getattr(item, "tool_name", None)
            payload["call_id"] = getattr(item, "call_id", None)
            raw_item = getattr(item, "raw_item", None)
            if raw_item is not None:
                arguments = _model_dump(raw_item).get("arguments", "")
                if arguments:
                    payload["arguments"] = arguments
        elif item_type == "tool_call_output_item":
            call_id = getattr(item, "call_id", None)
            payload["type"] = "tool_output"
            payload["call_id"] = call_id
            payload["item_id"] = str(call_id or "")
            output = getattr(item, "output", None)
            output_text = str(output)
            payload["output"] = output_text
            payload["output_preview"] = output_text[:2000]
        elif item is not None:
            raw_item = getattr(item, "raw_item", None)
            if raw_item is not None:
                payload["raw_item"] = _model_dump(raw_item)
        return payload

    return {"type": event_type}


def _final_output_payload(final_output: Any, session_id: str) -> dict[str, Any]:
    if hasattr(final_output, "model_dump"):
        payload = final_output.model_dump()
    else:
        payload = {"answer": str(final_output)}
    payload.setdefault("session_id", session_id)
    return payload


class SentiaAgents:
    def __init__(self) -> None:
        self.agent = manager_agent

    async def run(self, user_request: str, *, session_id: str | None = None) -> dict[str, Any]:
        resolved_session_id = session_id or uuid4().hex
        context = SentiaAgentsContext(session_id=resolved_session_id)
        session = create_session(resolved_session_id)
        append_state_event(resolved_session_id, "user_request", {"text": user_request})
        export_controller = ArtifactExportController()
        try:
            async with _sandbox_run_config(
                "sentia_agents_manager",
                resolved_session_id,
                export_controller=export_controller,
            ) as run_config:
                result = await Runner.run(
                    self.agent,
                    input=f"session_id={resolved_session_id}\n\nUser request:\n{user_request}",
                    context=context,
                    session=session,
                    max_turns=settings.max_turns,
                    run_config=run_config,
                )
                payload = _final_output_payload(getattr(result, "final_output", None), resolved_session_id)
                if _payload_references_artifacts(payload):
                    export_controller.enable()
            append_state_event(resolved_session_id, "manager_result", payload)
            return payload
        finally:
            flush_agent_traces()

    async def stream(self, user_request: str, *, session_id: str | None = None) -> AsyncIterator[dict[str, Any]]:
        resolved_session_id = session_id or uuid4().hex
        context = SentiaAgentsContext(session_id=resolved_session_id)
        session = create_session(resolved_session_id)
        final_output: Any = None
        append_state_event(resolved_session_id, "user_request", {"text": user_request})
        export_controller = ArtifactExportController()
        try:
            async with _sandbox_run_config(
                "sentia_agents_manager_stream",
                resolved_session_id,
                export_controller=export_controller,
            ) as run_config:
                streamed = Runner.run_streamed(
                    self.agent,
                    input=f"session_id={resolved_session_id}\n\nUser request:\n{user_request}",
                    context=context,
                    session=session,
                    max_turns=settings.max_turns,
                    run_config=run_config,
                )
                _active_streams[resolved_session_id] = streamed
                try:
                    async for event in streamed.stream_events():
                        event_payload = _normalize_stream_event(event)
                        if event_payload is not None:
                            if _event_may_produce_artifacts(event_payload):
                                export_controller.enable()
                            yield event_payload
                    final_output = getattr(streamed, "final_output", None)
                finally:
                    _active_streams.pop(resolved_session_id, None)
                payload = _final_output_payload(final_output, resolved_session_id)
                if _payload_references_artifacts(payload):
                    export_controller.enable()
                append_state_event(resolved_session_id, "manager_result", payload)
                yield {"type": "final_output", "payload": payload}
        finally:
            flush_agent_traces()


def normalize_stream_event(event: Any) -> dict[str, Any] | None:
    return _normalize_stream_event(event)


async def run_agent(user_request: str, *, session_id: str | None = None) -> dict[str, Any]:
    return await SentiaAgents().run(user_request, session_id=session_id)


async def stream_agent(user_request: str, *, session_id: str | None = None) -> AsyncIterator[dict[str, Any]]:
    async for event in SentiaAgents().stream(user_request, session_id=session_id):
        yield event
