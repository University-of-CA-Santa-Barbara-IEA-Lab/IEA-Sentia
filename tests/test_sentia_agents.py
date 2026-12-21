from __future__ import annotations

from io import BytesIO
from pathlib import Path
import tarfile
from sentia_agents.agents import (
    analytics_sandbox_agent,
    manager_agent,
    visualization_sandbox_agent,
)
from sentia_agents.config import ENV_PATH, load_project_env
from sentia_agents.guardrails import validate_artifact_paths
from sentia_agents.__main__ import sandbox_error_message
from sentia_agents.runner import (
    ArtifactExportController,
    _active_streams,
    _event_may_produce_artifacts,
    _normalize_stream_event,
    _payload_references_artifacts,
    _sandbox_run_config,
    cancel_streaming_run,
)
from sentia_agents.sandbox import (
    SandboxUnavailableError,
    create_shared_sandbox_session,
    export_artifacts_from_session,
)
from sentia_agents.sandbox_agents import shared_sandbox_manifest
from sentia_agents.schemas import AnalyticsResult, TableCandidate, VisualizationResult


class Dummy:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class DummyExecResult:
    def __init__(self, stdout: bytes = b"", exit_code: int = 0):
        self.stdout = stdout
        self.stderr = b""
        self.exit_code = exit_code

    def ok(self) -> bool:
        return self.exit_code == 0


class DummySandboxSession:
    def __init__(self, result: DummyExecResult):
        self.result = result
        self.commands: list[str] = []

    async def exec(self, command: str, timeout: int):
        self.commands.append(command)
        return self.result

    async def read(self, *args, **kwargs):  # pragma: no cover - defensive regression guard
        raise AssertionError("export_artifacts_from_session should not call sandbox.read")


class DummyStreamingRun:
    def __init__(self) -> None:
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


def _tar_bytes(files: dict[str, bytes]) -> bytes:
    stream = BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for name, content in files.items():
            payload = BytesIO(content)
            info = tarfile.TarInfo(name)
            info.size = len(content)
            archive.addfile(info, payload)
    return stream.getvalue()


def test_sentia_agents_agents_are_wired() -> None:
    assert manager_agent.name == "Analytics Manager Agent"
    assert [tool.name for tool in manager_agent.tools] == [
        "run_analytics_sandbox",
        "create_visualizations",
    ]
    assert type(analytics_sandbox_agent).__name__ == "SandboxAgent"
    assert type(visualization_sandbox_agent).__name__ == "SandboxAgent"
    assert analytics_sandbox_agent.default_manifest is not None
    assert visualization_sandbox_agent.default_manifest is not None
    assert "Do not assume developer utilities such as rg are installed" in str(
        analytics_sandbox_agent.instructions
    )
    assert "does not provide an `apply_patch` command; do not invoke it" in str(
        analytics_sandbox_agent.instructions
    )
    assert "verifies the exact old text occurs once before replacing it" in str(
        analytics_sandbox_agent.instructions
    )
    assert "do not assume an absolute /workspace path exists" in str(
        analytics_sandbox_agent.instructions
    )
    assert "append `|| true`" in str(analytics_sandbox_agent.instructions)
    assert "Do not assume developer utilities such as rg are installed" in str(
        visualization_sandbox_agent.instructions
    )
    assert "does not provide an `apply_patch` command; do not invoke it" in str(
        visualization_sandbox_agent.instructions
    )
    assert "do not assume an absolute /workspace path exists" in str(
        visualization_sandbox_agent.instructions
    )
    assert "append `|| true`" in str(visualization_sandbox_agent.instructions)
    assert "full file, not from sampled preview rows" in str(
        visualization_sandbox_agent.instructions
    )
    assert "plotted point/category count matches the source table rows" in str(
        visualization_sandbox_agent.instructions
    )
    assert "Always create the direct chart that answers the request first" in str(
        visualization_sandbox_agent.instructions
    )
    assert "one or two high-value companion views" in str(
        visualization_sandbox_agent.instructions
    )
    assert "usually one to three plots total" in str(
        visualization_sandbox_agent.instructions
    )
    manager_instructions = str(manager_agent.instructions)
    assert "answer directly without calling tools" in manager_instructions
    assert "analytic_ready_tables/README.md" in manager_instructions
    assert "There is no raw-data or table-building fallback" in manager_instructions
    analytics_instructions = str(analytics_sandbox_agent.instructions)
    assert "read the mounted catalog at analytic_ready_tables/README.md" in analytics_instructions
    assert "do not search raw data, registries, vector stores, or workflows" in analytics_instructions


def test_sentia_agents_analytics_agent_filters_to_requested_outcome_class() -> None:
    instructions = str(analytics_sandbox_agent.instructions)

    assert "determine the analytic intent" in instructions
    assert "Never derive metrics, summaries, or plot-ready tables from preview/head output" in instructions
    assert "source row counts, filtered row counts when applicable, and output row counts" in instructions
    assert "Apply those criteria before aggregation, ranking, and plot-ready table creation" in instructions
    assert "opposite or neutral outcome class" in instructions
    assert "Do not put a filter needed to correctly answer the current request in Recommended Next Steps" in instructions


def test_sentia_agents_structured_outputs_are_strict_schema_compatible() -> None:
    from agents import AgentOutputSchema
    from sentia_agents.schemas import (
        ManagerResult,
    )

    for output_type in (
        ManagerResult,
        AnalyticsResult,
        VisualizationResult,
    ):
        AgentOutputSchema(output_type)


def test_sentia_agents_analytics_sandbox_cannot_return_plotly_artifacts() -> None:
    import pytest
    from pydantic import ValidationError

    artifact = {
        "artifact_id": "yield_plot",
        "artifact_type": "plotly_json",
        "path": "sentia_agents_artifacts/demo/plots/yield.plotly.json",
    }

    with pytest.raises(ValidationError):
        AnalyticsResult(answer="done", artifacts=[artifact])

    VisualizationResult(plots=[artifact])
    assert "Do not create Plotly figures" in str(analytics_sandbox_agent.instructions)


def test_sentia_agents_load_project_env_uses_repo_env_path() -> None:
    assert ENV_PATH.name == ".env"
    assert ENV_PATH.parent == Path(__file__).resolve().parents[1]
    assert isinstance(load_project_env(), bool)


def test_sentia_agents_stream_events_are_normalized() -> None:
    text_event = Dummy(
        type="raw_response_event",
        data={
            "type": "response.output_text.delta",
            "delta": "hello",
        },
    )
    tool_item = Dummy(type="tool_call_item", tool_name="run_analytics_sandbox", call_id="call_1")
    tool_event = Dummy(type="run_item_stream_event", name="tool_called", item=tool_item)
    message_item = Dummy(
        type="message_output_item",
        raw_item={
            "content": [
                {
                    "type": "output_text",
                    "text": "done",
                }
            ]
        },
    )
    message_event = Dummy(type="run_item_stream_event", name="message_output_created", item=message_item)
    tool_output_text = '{"selected_tables":[{"table_id":"ft1_daily_yield"}]}'
    tool_output_item = Dummy(
        type="tool_call_output_item",
        call_id="call_1",
        output=tool_output_text,
    )
    tool_output_event = Dummy(
        type="run_item_stream_event",
        name="tool_output",
        item=tool_output_item,
    )

    assert _normalize_stream_event(text_event) == {
        "type": "text_delta",
        "delta": "hello",
        "raw_type": "response.output_text.delta",
    }
    assert _normalize_stream_event(tool_event)["type"] == "tool_call"
    assert _normalize_stream_event(message_event)["text"] == "done"
    normalized_tool_output = _normalize_stream_event(tool_output_event)
    assert normalized_tool_output["output"] == tool_output_text
    assert normalized_tool_output["output_preview"] == tool_output_text


def test_sentia_agents_artifact_export_stream_event_maps_to_ws_status() -> None:
    from analytics_app import sentia_agents_stream_payload_to_ws

    payload = sentia_agents_stream_payload_to_ws(
        session_id="demo-session",
        event={"type": "artifact_export_started", "session_id": "demo-session"},
    )

    assert payload is not None
    assert payload["type"] == "artifact"
    assert payload["message"] == "Collecting generated artifacts."
    assert payload["event_kind"] == "artifact_export"


def test_sentia_agents_artifact_export_detection_is_pipeline_based() -> None:
    assert _payload_references_artifacts({"answer": "hi", "artifacts": []}) is False
    assert _payload_references_artifacts(
        {
            "answer": "done",
            "artifacts": [
                {
                    "artifact_id": "a",
                    "artifact_type": "json",
                    "path": "sentia_agents_artifacts/demo/a.json",
                }
            ],
        }
    ) is True
    assert _event_may_produce_artifacts({"type": "tool_call", "tool_name": "run_analytics_sandbox"}) is True


def test_sentia_agents_can_cancel_active_streaming_run() -> None:
    streamed = DummyStreamingRun()
    _active_streams["demo-session"] = streamed
    try:
        assert cancel_streaming_run("demo-session") is True
        assert streamed.cancelled is True
        assert cancel_streaming_run("missing-session") is False
    finally:
        _active_streams.pop("demo-session", None)


def test_analytic_ready_markdown_catalog_has_mountable_paths() -> None:
    from pathlib import Path

    catalog_path = Path("analytic_ready_tables/README.md")
    catalog = catalog_path.read_text(encoding="utf-8")
    assert "Catalog path in sandbox: `analytic_ready_tables/README.md`" in catalog
    assert "vector store" in catalog
    for path in (
        "analytic_ready_tables/TP_Analysis/ft1_daily_yield.csv",
        "analytic_ready_tables/RMA/rma_ft5_RMA_fablots_softbin_count.csv",
    ):
        assert f"`{path}`" in catalog
        assert Path(path).is_file()


def test_sentia_agents_sandbox_manifests_mount_only_sentia_agents_artifacts() -> None:
    for sandbox_agent in (analytics_sandbox_agent, visualization_sandbox_agent):
        entries = sandbox_agent.default_manifest.entries
        assert "sentia_agents_artifacts" in entries
        assert "agent_artifacts/sentia_agents" not in entries
        assert "agent_artifacts" not in entries
        assert "node_memory" not in entries
        assert "plots" not in entries


def test_sentia_agents_shared_sandbox_manifest_mounts_only_current_session_artifacts() -> None:
    entries = shared_sandbox_manifest("demo-session").entries

    assert "sentia_agents_artifacts/demo-session" in entries
    assert "sentia_agents_artifacts" not in entries
    assert "raw_data" not in entries
    assert "registries" not in entries
    assert "tools" not in entries
    assert "analytic_ready_tables" in entries


def test_shared_manifest_reuses_chat_scoped_paths_across_queries() -> None:
    first_query = shared_sandbox_manifest("chat-123").entries
    follow_up_query = shared_sandbox_manifest("chat-123").entries
    other_chat = shared_sandbox_manifest("chat-456").entries

    assert set(first_query) == {
        "analytic_ready_tables",
        "sentia_agents_artifacts/chat-123",
        "user_uploads",
    }
    assert set(follow_up_query) == set(first_query)
    assert first_query["analytic_ready_tables"].src == follow_up_query["analytic_ready_tables"].src
    assert "sentia_agents_artifacts/chat-456" in other_chat
    assert "sentia_agents_artifacts/chat-123" not in other_chat


def test_sentia_agents_sandbox_agents_use_shell_without_memory() -> None:
    for sandbox_agent in (analytics_sandbox_agent, visualization_sandbox_agent):
        capability_names = [type(capability).__name__ for capability in sandbox_agent.capabilities]
        assert capability_names == ["Shell"]
        assert "Memory" not in capability_names
        assert "Filesystem" not in capability_names


def test_sentia_agents_agents_use_output_guardrails() -> None:
    for agent in (manager_agent, analytics_sandbox_agent, visualization_sandbox_agent):
        assert [guardrail.get_name() for guardrail in agent.output_guardrails] == [
            "sentia_agents_artifact_path_guardrail"
        ]


def test_sentia_agents_artifact_guardrail_blocks_source_paths() -> None:
    result = validate_artifact_paths({"artifacts": [{"path": "tools/build_daily_yield.py"}]})
    assert result["unsafe_paths"] == ["tools/build_daily_yield.py"]
    safe = validate_artifact_paths({"artifacts": [{"path": "sentia_agents_artifacts/demo/summary.json"}]})
    assert safe["unsafe_paths"] == []
    wrong_session = validate_artifact_paths(
        {"artifacts": [{"path": "sentia_agents_artifacts/other/summary.json"}]},
        session_id="demo",
    )
    assert wrong_session["unsafe_paths"] == ["sentia_agents_artifacts/other/summary.json"]
    right_session = validate_artifact_paths(
        {"artifacts": [{"path": "sentia_agents_artifacts/demo/summary.json"}]},
        session_id="demo",
    )
    assert right_session["unsafe_paths"] == []


def test_sentia_agents_table_candidate_strips_workspace_prefix() -> None:
    table = TableCandidate(
        table_id="pareto",
        path="/workspace/sentia_agents_artifacts/demo/pareto.csv",
        readme_path="/workspace/analytic_ready_tables/demo/README.md",
    )

    assert table.path == "sentia_agents_artifacts/demo/pareto.csv"
    assert table.readme_path == "analytic_ready_tables/demo/README.md"


def test_sentia_agents_payload_normalizes_workspace_paths() -> None:
    from analytics_app import build_state_from_sentia_agents_payload

    state = build_state_from_sentia_agents_payload(
        payload={
            "answer": "done",
            "reference_tables": [
                {
                    "table_id": "ft1_daily_yield",
                    "path": "/workspace/analytic_ready_tables/TP_Analysis/ft1_daily_yield.csv",
                }
            ],
            "tables": [
                {
                    "table_id": "pareto",
                    "path": "/workspace/sentia_agents_artifacts/demo/pareto.csv",
                    "readme_path": "/workspace/analytic_ready_tables/demo/README.md",
                }
            ],
            "artifacts": [
                {
                    "artifact_id": "summary",
                    "artifact_type": "json",
                    "path": "/workspace/sentia_agents_artifacts/demo/summary.json",
                }
            ],
        },
        question="show pareto",
        previous_history=[],
        uploaded_inputs=[],
    )

    assert state["final_tables"][0]["path"] == "sentia_agents_artifacts/demo/pareto.csv"
    assert state["final_tables"][0]["readme_path"] == "analytic_ready_tables/demo/README.md"
    assert state["final_tables"][0]["file_name"] == "pareto.csv"
    assert state["selected_tables"][0]["table_id"] == "ft1_daily_yield"
    assert state["selected_tables"][0]["path"] == "analytic_ready_tables/TP_Analysis/ft1_daily_yield.csv"
    assert state["final_artifacts"][0]["path"] == "sentia_agents_artifacts/demo/summary.json"


def test_resolve_repo_path_maps_workspace_artifact_paths(monkeypatch, tmp_path) -> None:
    import analytics_app

    artifacts_dir = tmp_path / "agent_artifacts" / "sentia_agents"
    artifact_path = artifacts_dir / "demo" / "summary.json"
    artifact_path.parent.mkdir(parents=True)
    artifact_path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(analytics_app, "SENTIA_AGENTS_ARTIFACTS_DIR", artifacts_dir)
    monkeypatch.setattr(analytics_app, "ALLOWED_WORKSPACE_ROOTS", (tmp_path.resolve(),))

    resolved = analytics_app.resolve_repo_path("/workspace/sentia_agents_artifacts/demo/summary.json")

    assert resolved == artifact_path.resolve()


def test_sentia_agents_export_artifacts_no_directory_is_zero_exit(monkeypatch, tmp_path) -> None:
    import asyncio
    from sentia_agents import sandbox

    monkeypatch.setattr(sandbox, "SENTIA_AGENTS_ARTIFACTS_DIR", tmp_path)
    session = DummySandboxSession(DummyExecResult(stdout=b"", exit_code=0))

    exported = asyncio.run(export_artifacts_from_session(session, "demo-session"))

    assert exported == []
    assert session.commands
    assert "if [ -d sentia_agents_artifacts/demo-session ]" in session.commands[0]


def test_sentia_agents_export_artifacts_uses_archive_not_read(monkeypatch, tmp_path) -> None:
    import asyncio
    from sentia_agents import sandbox

    monkeypatch.setattr(sandbox, "SENTIA_AGENTS_ARTIFACTS_DIR", tmp_path)
    archive = _tar_bytes(
        {
            "./summary.json": b"{\"ok\": true}",
            "./plots/plot.json": b"{\"data\": []}",
            "../escape.txt": b"blocked",
        }
    )
    session = DummySandboxSession(DummyExecResult(stdout=archive, exit_code=0))

    exported = asyncio.run(export_artifacts_from_session(session, "demo-session"))

    exported_paths = {path.relative_to(tmp_path / "demo-session").as_posix() for path in exported}
    assert exported_paths == {"summary.json", "plots/plot.json"}
    assert (tmp_path / "demo-session" / "summary.json").read_text(encoding="utf-8") == "{\"ok\": true}"
    assert not (tmp_path / "escape.txt").exists()


def test_sentia_agents_sandbox_disabled_fails_fast(monkeypatch) -> None:
    import asyncio
    from types import SimpleNamespace

    from sentia_agents import sandbox

    monkeypatch.setattr(sandbox, "settings", SimpleNamespace(use_docker_sandbox=False))
    try:
        asyncio.run(create_shared_sandbox_session("test-session"))
    except SandboxUnavailableError as exc:
        assert "SENTIA_AGENTS_USE_DOCKER=0" in str(exc)
    else:
        raise AssertionError("Expected SandboxUnavailableError")


def test_sentia_agents_sandbox_run_config_uses_shared_session(monkeypatch) -> None:
    import asyncio

    from sentia_agents import runner

    class DummySession:
        entered = False
        commands: list[str]

        def __init__(self) -> None:
            self.commands = []

        async def __aenter__(self):
            self.entered = True
            return self

        async def __aexit__(self, exc_type, exc, tb):
            self.entered = False

        async def exec(self, command: str, timeout: int):
            self.commands.append(command)
            return DummyExecResult()

    dummy_session = DummySession()

    async def fake_create_shared_sandbox_session(session_id: str):
        assert session_id == "demo-session"
        return object(), dummy_session

    monkeypatch.setattr(runner, "create_shared_sandbox_session", fake_create_shared_sandbox_session)

    async def run() -> None:
        async with _sandbox_run_config("workflow", "demo-session") as run_config:
            assert dummy_session.entered is True
            assert dummy_session.commands
            assert "sentia_agents_artifacts" in dummy_session.commands[0]
            assert "demo-session" in dummy_session.commands[0]
            assert run_config.group_id == "demo-session"
            assert run_config.trace_metadata["session_id"] == "demo-session"
            assert run_config.sandbox is not None

    asyncio.run(run())
    assert dummy_session.entered is False


def test_sentia_agents_sandbox_run_config_skips_export_when_disabled(monkeypatch) -> None:
    import asyncio

    from sentia_agents import runner

    class DummySession:
        def __init__(self) -> None:
            self.commands: list[str] = []

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return None

        async def exec(self, command: str, timeout: int):
            self.commands.append(command)
            return DummyExecResult()

    dummy_session = DummySession()

    async def fake_create_shared_sandbox_session(session_id: str):
        return object(), dummy_session

    monkeypatch.setattr(runner, "create_shared_sandbox_session", fake_create_shared_sandbox_session)

    async def run() -> None:
        controller = ArtifactExportController()
        async with _sandbox_run_config(
            "workflow",
            "demo-session",
            export_controller=controller,
        ):
            pass

    asyncio.run(run())
    assert len(dummy_session.commands) == 1
    assert "python -c" in dummy_session.commands[0]


def test_sentia_agents_cli_formats_sandbox_error() -> None:
    message = sandbox_error_message(SandboxUnavailableError("Docker daemon unavailable"))
    assert "requires a Docker sandbox" in message
    assert "Docker daemon unavailable" in message
    assert "docker build -f sentia_agents/Dockerfile.sandbox" in message


def test_sentia_agents_does_not_use_unix_local_fallback() -> None:
    from pathlib import Path

    sandbox_source = Path("sentia_agents/sandbox.py").read_text(encoding="utf-8")
    assert "UnixLocalSandboxClient" not in sandbox_source
    assert "local_sandbox_fallback" not in sandbox_source
