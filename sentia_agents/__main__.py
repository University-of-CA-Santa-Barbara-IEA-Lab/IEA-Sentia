from __future__ import annotations

import argparse
import asyncio
import json
import sys

from .runner import SentiaAgents, set_sandbox_stream_callback
from .sandbox import SandboxUnavailableError


def sandbox_error_message(exc: SandboxUnavailableError) -> str:
    return (
        "sentia_agents requires a Docker sandbox for analytics and visualization agents.\n"
        f"{exc}\n"
        "Build the sandbox image with:\n"
        "  docker build -f sentia_agents/Dockerfile.sandbox -t sentia-agents-sandbox:latest .\n"
        "Then ensure SENTIA_AGENTS_USE_DOCKER=1 and Docker is running."
    )


def _pretty_event(event: dict, state: dict) -> None:
    t = event.get("type")
    if t == "reasoning_delta":
        if not state["in_reasoning"]:
            print("\n[thinking] ", end="", flush=True)
            state["in_reasoning"] = True
        print(event.get("delta", ""), end="", flush=True)
        return
    if state["in_reasoning"]:
        print(flush=True)
        state["in_reasoning"] = False
    if t == "text_delta":
        print(event.get("delta", ""), end="", flush=True)
    elif t == "agent_updated":
        print(f"\n[agent: {event.get('agent')}]", flush=True)
    elif t == "tool_call":
        tool_name = event.get("tool_name", "")
        args_str = event.get("arguments", "")
        if tool_name == "exec_command" and args_str:
            try:
                cmd = json.loads(args_str).get("cmd", "")
                print(f"\n$ {cmd}", flush=True)
            except Exception:
                print(f"\n[tool: {tool_name}]", flush=True)
        else:
            print(f"\n[tool: {tool_name}]", flush=True)
    elif t == "tool_output":
        preview = event.get("output_preview", "")
        print(preview[:1000], flush=True)
    elif t == "final_output":
        print("\n" + json.dumps(event.get("payload", {}), indent=2, default=str), flush=True)


async def _amain() -> None:
    parser = argparse.ArgumentParser(description="Run the OpenAI Agents SDK analytics manager.")
    parser.add_argument("request", help="User analytics request")
    parser.add_argument("--session-id", default=None)
    parser.add_argument("--stream", action="store_true")
    parser.add_argument("--pretty", action="store_true", help="Human-readable streaming output")
    args = parser.parse_args()

    try:
        core = SentiaAgents()
        if args.stream or args.pretty:
            state = {"in_reasoning": False}
            if args.pretty:
                set_sandbox_stream_callback(lambda e: _pretty_event(e, state))
            try:
                async for event in core.stream(args.request, session_id=args.session_id):
                    if args.pretty:
                        _pretty_event(event, state)
                    else:
                        print(json.dumps(event, default=str), flush=True)
            finally:
                set_sandbox_stream_callback(None)
            return
        result = await core.run(args.request, session_id=args.session_id)
        print(json.dumps(result, indent=2, default=str))
    except SandboxUnavailableError as exc:
        print(sandbox_error_message(exc), file=sys.stderr)
        raise SystemExit(2) from exc


if __name__ == "__main__":
    asyncio.run(_amain())
