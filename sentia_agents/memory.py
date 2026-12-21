from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from agents import OpenAIResponsesCompactionSession, SQLiteSession

from .config import settings


_storage_ensured = False


def ensure_storage() -> None:
    global _storage_ensured
    if _storage_ensured:
        return
    settings.session_db_path.parent.mkdir(parents=True, exist_ok=True)
    settings.state_store_path.parent.mkdir(parents=True, exist_ok=True)
    _storage_ensured = True


def create_session(session_id: str):
    """Create durable SDK session memory for one user conversation."""
    ensure_storage()
    sqlite_session = SQLiteSession(session_id=session_id, db_path=settings.session_db_path)
    return OpenAIResponsesCompactionSession(
        session_id=session_id,
        underlying_session=sqlite_session,
        model=settings.model,
    )


def append_state_event(session_id: str, event_type: str, payload: dict[str, Any]) -> None:
    ensure_storage()
    event = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "session_id": session_id,
        "type": event_type,
        "payload": payload,
    }
    with settings.state_store_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")
