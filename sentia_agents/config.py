from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
BASE_DIR = PACKAGE_DIR.parent
RESOURCE_DIR = Path(os.getenv("SENTIA_RESOURCE_DIR", str(BASE_DIR))).expanduser()
ENV_PATH = RESOURCE_DIR / ".env"
try:
    from dotenv import load_dotenv as _load_dotenv
except ImportError:
    _load_dotenv = None
if _load_dotenv:
    _load_dotenv(ENV_PATH, override=False)

ANALYTIC_READY_DIR = RESOURCE_DIR / "analytic_ready_tables"
APP_DATA_DIR = Path(os.getenv("SENTIA_APP_DATA_DIR", str(BASE_DIR))).expanduser()
ARTIFACTS_DIR = APP_DATA_DIR / "agent_artifacts"
SENTIA_AGENTS_ARTIFACTS_DIR = ARTIFACTS_DIR / "sentia_agents"
USER_UPLOADS_DIR = APP_DATA_DIR / "user_uploads"
SENTIA_AGENTS_DIR = APP_DATA_DIR / ".sentia_agents"
SNAPSHOTS_DIR = SENTIA_AGENTS_DIR / "snapshots"
APP_ENV_PATH = APP_DATA_DIR / ".env"


def load_project_env() -> bool:
    """Load repo-local .env before settings read environment variables."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return False
    loaded_project_env = bool(load_dotenv(ENV_PATH, override=False))
    loaded_app_env = bool(load_dotenv(APP_ENV_PATH, override=False))
    return loaded_project_env or loaded_app_env


load_project_env()


@dataclass(frozen=True)
class SentiaAgentsSettings:
    model: str = os.getenv("SENTIA_AGENTS_MODEL", "gpt-5-mini")
    specialist_model: str = os.getenv("SENTIA_AGENTS_SPECIALIST_MODEL", "gpt-5-mini")
    reasoning_effort: str = os.getenv("SENTIA_AGENTS_REASONING_EFFORT", "low")
    max_turns: int = int(os.getenv("SENTIA_AGENTS_MAX_TURNS", "16"))
    session_db_path: Path = Path(
        os.getenv("SENTIA_AGENTS_SESSION_DB", str(SENTIA_AGENTS_DIR / "sessions.sqlite3"))
    )
    state_store_path: Path = Path(
        os.getenv("SENTIA_AGENTS_STATE_STORE", str(SENTIA_AGENTS_DIR / "state.jsonl"))
    )
    sandbox_image: str = os.getenv(
        "SENTIA_AGENTS_SANDBOX_IMAGE", "docker.io/library/sentia-agents-sandbox:latest"
    )
    use_docker_sandbox: bool = os.getenv("SENTIA_AGENTS_USE_DOCKER", "1") != "0"
    tracing_disabled: bool = os.getenv("SENTIA_AGENTS_TRACING_DISABLED", "0") == "1"


settings = SentiaAgentsSettings()
