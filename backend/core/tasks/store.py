import json
import os
import sqlite3
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.config import DATA_DIR
from core.tasks.models import TaskRecord

_SENSITIVE_KEYS = frozenset({"confirmation_token", "approval_token", "password", "api_key", "token", "secret"})


def _redact(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: ("[REDACTED]" if k.lower() in _SENSITIVE_KEYS else _redact(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_redact(i) for i in obj]
    return obj


class TaskStore:
    """Persistent SQLite storage for autonomous task records (0o600, redacts secrets)."""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = Path(db_path) if db_path else (DATA_DIR / "tasks.db")
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_session ON tasks(session_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_updated ON tasks(updated_at DESC)")
            conn.commit()
        try:
            if self.db_path.exists() and not self.db_path.is_symlink():
                os.chmod(self.db_path, 0o600)
        except OSError:
            pass

    def save(self, record: TaskRecord) -> None:
        sanitized = _redact(record.to_dict(include_tokens=False))
        payload = json.dumps(sanitized)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO tasks(task_id, session_id, status, payload_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    status = excluded.status,
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (record.task_id, record.session_id, record.status.value, payload, record.created_at, record.updated_at),
            )
            conn.commit()

    def get(self, task_id: str, session_id: Optional[str] = None) -> Optional[TaskRecord]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT payload_json, session_id FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        if row is None:
            return None
        if session_id is not None and row["session_id"] != session_id:
            return None
        return TaskRecord.from_dict(json.loads(row["payload_json"]))

    def list_recent(self, session_id: Optional[str] = None, limit: int = 30) -> List[Dict[str, Any]]:
        bounded = min(max(1, int(limit)), 100)
        with self._lock, self._connect() as conn:
            if session_id is not None:
                rows = conn.execute(
                    "SELECT payload_json FROM tasks WHERE session_id = ? ORDER BY updated_at DESC LIMIT ?",
                    (session_id, bounded),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT payload_json FROM tasks ORDER BY updated_at DESC LIMIT ?",
                    (bounded,),
                ).fetchall()
        return [json.loads(r["payload_json"]) for r in rows]
