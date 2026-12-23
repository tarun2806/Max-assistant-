from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.config import DATA_DIR
from core.proactive.models import InsightStatus, ProactiveInsight, ProactivePreferences


class ProactiveStore:
    """
    Durable SQLite store for proactive insights, preferences, snoozes, and cooldowns.
    Uses 0o600 permissions and never touches tasks.db or personal_memory.db.
    """

    def __init__(self, db_path: Optional[Path] = None, max_insights: int = 200, retention_s: float = 7 * 86400.0):
        self.db_path = Path(db_path) if db_path else (DATA_DIR / "proactive.db")
        self._max_insights = max(20, int(max_insights))
        self._retention_s = max(3600.0, float(retention_s))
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
                CREATE TABLE IF NOT EXISTS insights (
                    insight_id TEXT PRIMARY KEY,
                    dedupe_key TEXT NOT NULL,
                    status TEXT NOT NULL,
                    timestamp REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    payload_json TEXT NOT NULL
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_insights_ts ON insights(timestamp DESC)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_insights_dedupe ON insights(dedupe_key)")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS preferences (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS cooldowns (
                    dedupe_key TEXT PRIMARY KEY,
                    last_emitted_at REAL NOT NULL
                )
            """)
            conn.commit()
        try:
            if self.db_path.exists() and not self.db_path.is_symlink():
                os.chmod(self.db_path, 0o600)
        except OSError:
            pass

    def save_preferences(self, prefs: ProactivePreferences) -> None:
        payload = json.dumps(prefs.to_dict())
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO preferences(key, value_json) VALUES ('default', ?)
                ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
                """,
                (payload,),
            )
            conn.commit()

    def load_preferences(self) -> ProactivePreferences:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT value_json FROM preferences WHERE key = 'default'").fetchone()
        if row is None:
            return ProactivePreferences()
        try:
            return ProactivePreferences.from_dict(json.loads(row["value_json"]))
        except Exception:
            return ProactivePreferences()

    def save_insight(self, insight: ProactiveInsight) -> None:
        payload = json.dumps(insight.to_dict())
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO insights(insight_id, dedupe_key, status, timestamp, expires_at, payload_json)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(insight_id) DO UPDATE SET
                    status = excluded.status,
                    expires_at = excluded.expires_at,
                    payload_json = excluded.payload_json
                """,
                (insight.insight_id, insight.dedupe_key, insight.status.value, insight.timestamp, insight.expires_at, payload),
            )
            conn.commit()

    def get_insight(self, insight_id: str) -> Optional[ProactiveInsight]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT payload_json FROM insights WHERE insight_id = ?", (insight_id,)).fetchone()
        if row is None:
            return None
        return ProactiveInsight.from_dict(json.loads(row["payload_json"]))

    def list_insights(self, limit: int = 50, include_expired: bool = False) -> List[ProactiveInsight]:
        bounded = max(1, min(100, int(limit)))
        with self._lock, self._connect() as conn:
            if include_expired:
                rows = conn.execute(
                    "SELECT payload_json FROM insights ORDER BY timestamp DESC LIMIT ?",
                    (bounded,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT payload_json FROM insights WHERE status != ? ORDER BY timestamp DESC LIMIT ?",
                    (InsightStatus.EXPIRED.value, bounded),
                ).fetchall()
        return [ProactiveInsight.from_dict(json.loads(r["payload_json"])) for r in rows]

    def get_last_cooldown(self, dedupe_key: str) -> Optional[float]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT last_emitted_at FROM cooldowns WHERE dedupe_key = ?", (dedupe_key,)).fetchone()
        return float(row["last_emitted_at"]) if row else None

    def set_cooldown(self, dedupe_key: str, ts: float) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO cooldowns(dedupe_key, last_emitted_at) VALUES (?, ?)
                ON CONFLICT(dedupe_key) DO UPDATE SET last_emitted_at = excluded.last_emitted_at
                """,
                (dedupe_key, ts),
            )
            conn.commit()

    def count_emitted_since(self, since_ts: float) -> int:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM insights WHERE timestamp >= ?",
                (since_ts,),
            ).fetchone()
        return int(row["cnt"]) if row else 0

    def prune(self, now: Optional[float] = None) -> int:
        ts = now if now is not None else time.time()
        cutoff = ts - self._retention_s
        removed = 0
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM insights WHERE timestamp < ?", (cutoff,))
            removed += cur.rowcount or 0
            cur2 = conn.execute("DELETE FROM cooldowns WHERE last_emitted_at < ?", (cutoff,))
            removed += cur2.rowcount or 0
            # Bound total stored insights
            overflow = conn.execute(
                "SELECT insight_id FROM insights ORDER BY timestamp DESC LIMIT -1 OFFSET ?",
                (self._max_insights,),
            ).fetchall()
            if overflow:
                conn.executemany(
                    "DELETE FROM insights WHERE insight_id = ?",
                    [(r["insight_id"],) for r in overflow],
                )
                removed += len(overflow)
            conn.commit()
        return removed
