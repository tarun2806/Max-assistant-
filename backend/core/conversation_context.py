import re
import threading
import time
import uuid
from collections import deque
from typing import Deque, Dict, List, Optional

SESSION_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")


class ConversationContextStore:
    """
    In-memory, thread-safe, bounded short-term conversation context isolated by session_id.

    Security & Isolation Notes:
    - No shared "default" fallback session exists. Missing, empty, or malformed
      session IDs cannot read from or write to any shared context.
    - This store does NOT provide authenticated multi-user ownership; the current
      MAX backend operates under a single-user loopback authentication model.
    - Not persisted across restarts (persistent memory belongs to a later phase).
    """

    DEFAULT_MAX_MESSAGES = 12
    DEFAULT_TTL_S = 1800.0  # 30 minutes
    DEFAULT_MAX_CHARS = 4000

    def __init__(
        self,
        max_messages: int = DEFAULT_MAX_MESSAGES,
        ttl_s: float = DEFAULT_TTL_S,
        max_chars_per_message: int = DEFAULT_MAX_CHARS,
    ):
        self.max_messages = max(1, int(max_messages))
        self.ttl_s = max(0.01, float(ttl_s))
        self.max_chars_per_message = max(100, int(max_chars_per_message))
        self._lock = threading.Lock()
        self._sessions: Dict[str, tuple[float, Deque[Dict[str, str]]]] = {}

    @staticmethod
    def is_valid_session_id(session_id: Optional[str]) -> bool:
        if not session_id or not isinstance(session_id, str):
            return False
        return bool(SESSION_ID_RE.match(session_id.strip()))

    @staticmethod
    def new_ephemeral_session_id() -> str:
        """Generates a unique, opaque ephemeral session identifier."""
        return f"eph_{uuid.uuid4().hex}"

    def _validate_session(self, session_id: Optional[str]) -> Optional[str]:
        if not session_id or not isinstance(session_id, str):
            return None
        cleaned = session_id.strip()
        if not SESSION_ID_RE.match(cleaned):
            return None
        return cleaned

    def resolve_session_id(self, session_id: Optional[str]) -> str:
        """Returns validated session_id or a fresh unique ephemeral ID (never 'default')."""
        valid = self._validate_session(session_id)
        return valid if valid is not None else self.new_ephemeral_session_id()

    def _expire_locked(self, now: float) -> None:
        expired = [sid for sid, (last_ts, _) in self._sessions.items() if (now - last_ts) > self.ttl_s]
        for sid in expired:
            self._sessions.pop(sid, None)

    def append_turn(self, session_id: Optional[str], role: str, content: str) -> None:
        """Appends a bounded turn to a valid session. Ignores missing/malformed IDs."""
        if not content:
            return
        sid = self._validate_session(session_id)
        if sid is None:
            return
        safe_role = role if role in ("user", "assistant", "system") else "user"
        truncated = str(content)[: self.max_chars_per_message]
        now = time.time()

        with self._lock:
            self._expire_locked(now)
            if sid not in self._sessions:
                self._sessions[sid] = (now, deque(maxlen=self.max_messages))
            _, history = self._sessions[sid]
            history.append({"role": safe_role, "content": truncated})
            self._sessions[sid] = (now, history)

    def get_context(self, session_id: Optional[str], limit: Optional[int] = None) -> List[Dict[str, str]]:
        """Returns recent messages for a valid session_id (empty if missing, malformed, or expired)."""
        sid = self._validate_session(session_id)
        if sid is None:
            return []
        now = time.time()
        with self._lock:
            self._expire_locked(now)
            entry = self._sessions.get(sid)
            if not entry:
                return []
            _, history = entry
            items = list(history)
        if limit is not None and limit > 0:
            items = items[-limit:]
        return [dict(m) for m in items]

    def clear_session(self, session_id: Optional[str]) -> bool:
        """Removes all short-term context for a single valid session."""
        sid = self._validate_session(session_id)
        if sid is None:
            return False
        with self._lock:
            return self._sessions.pop(sid, None) is not None

    def clear_all(self) -> None:
        with self._lock:
            self._sessions.clear()

    def session_count(self) -> int:
        with self._lock:
            self._expire_locked(time.time())
            return len(self._sessions)


conversation_context = ConversationContextStore()
