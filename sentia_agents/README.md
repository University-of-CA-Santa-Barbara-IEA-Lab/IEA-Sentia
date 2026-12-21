# `sentia_agents`

`sentia_agents` uses an OpenAI Agents SDK manager with two sandbox specialists:

- `Analytics Sandbox Agent` reads the mounted Markdown catalog, selects analytic-ready CSVs, performs the requested analysis, and writes derived artifacts.
- `Visualization Sandbox Agent` turns plot-ready outputs into frontend-ready Plotly JSON.

There is no raw-data discovery, workflow builder, registry search, or vector-store search. If an existing analytic-ready table cannot cover a request, the agent reports the missing coverage instead of building a new table.

## Table catalog and sandbox mount

The authoritative catalog is [`../analytic_ready_tables/README.md`](../analytic_ready_tables/README.md). It must list every available table with a sandbox-relative path.

The sandbox manifest mounts the host directory as:

```text
host:    <resource-dir>/analytic_ready_tables/
sandbox: analytic_ready_tables/
catalog: analytic_ready_tables/README.md
```

The analytics agent reads the catalog before selecting project tables. Source tables are read-only. Generated outputs go under `sentia_agents_artifacts/<session_id>/`.

### Mount and session policy

- Each user query creates a fresh Docker sandbox run and mounts the complete `analytic_ready_tables/` directory once for that run.
- The analytics and visualization agents share that run's container and mounts.
- Every turn in the same chat reuses the same `session_id`. The ID keys SDK conversation memory, the local workspace snapshot, tracing, and `sentia_agents_artifacts/<session_id>/`.
- A new chat receives a new `session_id`, preventing artifacts and memory from leaking between chats.
- Table-level selective mounting is intentionally deferred until catalog size or measured startup time justifies the extra preselection stage.

Uploaded files remain available under `user_uploads/`. When an uploaded file is explicitly requested, the manager can analyze it without using the project catalog.

## Runtime design

The manager owns the final structured response and calls:

1. `run_analytics_sandbox`
2. `create_visualizations` when the result contains useful quantitative data

Both sandbox agents share one Docker session per manager run. This lets the visualization agent read artifacts created by the analytics agent. Workspace snapshots are stored under `.sentia_agents/snapshots/`, and exported artifacts are stored under `agent_artifacts/sentia_agents/<session_id>/`.

## Setup

```bash
source .venv/bin/activate
export OPENAI_API_KEY="..."
docker build -f sentia_agents/Dockerfile.sandbox -t sentia-agents-sandbox:latest .
```

Optional settings:

```env
SENTIA_AGENTS_MODEL=gpt-5-mini
SENTIA_AGENTS_SPECIALIST_MODEL=gpt-5-mini
SENTIA_AGENTS_REASONING_EFFORT=low
SENTIA_AGENTS_MAX_TURNS=16
SENTIA_AGENTS_USE_DOCKER=1
SENTIA_AGENTS_SANDBOX_IMAGE=sentia-agents-sandbox:latest
```

## Run

```bash
.venv/bin/python -m sentia_agents "Analyze FT1 daily yield and create a chart" --session-id demo
```

Human-readable streaming:

```bash
.venv/bin/python -m sentia_agents "Compare FT1 and WS1 yield trends" --session-id demo --pretty
```

Docker is required for sandbox agents. If Docker is unavailable, the runner fails fast with `SandboxUnavailableError`.

## Key files

- `agents.py`: manager and specialist definitions.
- `sandbox_agents.py`: sandbox manifests and mounted paths.
- `instructions.py`: analytics and visualization rules.
- `runner.py`: async execution and streaming.
- `sandbox.py`: Docker session setup and artifact export.
- `schemas.py`: structured output contracts.
- `memory.py`: session persistence and audit state.
