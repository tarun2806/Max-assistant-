import re
import threading
import time
import uuid
from collections import deque
from typing import Any, Deque, Dict, List, Optional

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
        self._refs: Dict[str, Dict[str, Any]] = {}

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
            self._refs.pop(sid, None)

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
        """Removes all short-term context and references for a single valid session."""
        sid = self._validate_session(session_id)
        if sid is None:
            return False
        with self._lock:
            self._refs.pop(sid, None)
            return self._sessions.pop(sid, None) is not None

    def clear_all(self) -> None:
        with self._lock:
            self._sessions.clear()
            self._refs.clear()

    def update_references(
        self,
        session_id: Optional[str],
        *,
        last_app: Optional[str] = None,
        last_file: Optional[str] = None,
        last_topic: Optional[str] = None,
        last_task_id: Optional[str] = None,
        last_options: Optional[List[str]] = None,
    ) -> bool:
        """Updates session-isolated structured referents for follow-up resolution."""
        sid = self._validate_session(session_id)
        if sid is None:
            return False
        now = time.time()
        with self._lock:
            self._expire_locked(now)
            refs = self._refs.setdefault(sid, {})
            if last_app:
                refs["last_app"] = str(last_app).strip()[:80]
            if last_file:
                refs["last_file"] = str(last_file).strip()[:260]
            if last_topic:
                refs["last_topic"] = str(last_topic).strip()[:200]
            if last_task_id:
                refs["last_task_id"] = str(last_task_id).strip()[:80]
            if last_options is not None:
                refs["last_options"] = [str(o).strip()[:160] for o in list(last_options)[:10] if str(o).strip()]
            if sid not in self._sessions:
                self._sessions[sid] = (now, deque(maxlen=self.max_messages))
            else:
                _, hist = self._sessions[sid]
                self._sessions[sid] = (now, hist)
        return True

    def get_references(self, session_id: Optional[str]) -> Dict[str, Any]:
        """Returns a copy of structured referents for a valid session."""
        sid = self._validate_session(session_id)
        if sid is None:
            return {}
        now = time.time()
        with self._lock:
            self._expire_locked(now)
            refs = self._refs.get(sid)
            if not refs:
                return {}
            out = dict(refs)
            if "last_options" in out:
                out["last_options"] = list(out["last_options"])
            return out

    def resolve_reference(self, session_id: Optional[str], text: str) -> Optional[Dict[str, str]]:
        """
        Deterministically resolves anaphoric follow-ups using only the caller's session state.
        Returns {'kind': ..., 'value': ...} when unambiguous, else None.
        """
        refs = self.get_references(session_id)
        if not refs or not text:
            return None
        low = text.strip().lower()

        if re.match(r"^(?:open|close|quit|launch)\s+(?:it|that|the previous app(?:lication)?)\s*[.?!]*$", low):
            if refs.get("last_app"):
                return {"kind": "app", "value": refs["last_app"]}
            return None

        if re.match(r"^(?:read|open|summarize|inspect)\s+(?:that|this|the)\s+(?:file|document)\s*[.?!]*$", low):
            if refs.get("last_file"):
                return {"kind": "file", "value": refs["last_file"]}
            return None

        if re.match(r"^continue(?:\s+(?:where we stopped|what you were doing))?\s*[.?!]*$", low):
            if refs.get("last_task_id"):
                return {"kind": "task", "value": refs["last_task_id"]}
            return None

        opt_match = re.search(r"\b(?:first|1st|second|2nd|third|3rd|fourth|4th)\s+(?:option|result|one)\b", low)
        if opt_match and refs.get("last_options"):
            word = opt_match.group(0).split()[0]
            idx_map = {"first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "fourth": 3, "4th": 3}
            idx = idx_map.get(word, -1)
            opts = refs["last_options"]
            if 0 <= idx < len(opts):
                return {"kind": "option", "value": opts[idx]}

        if re.match(r"^(?:explain|describe)\s+that(?:\s+more\s+simply)?\s*[.?!]*$", low):
            if refs.get("last_topic"):
                return {"kind": "topic", "value": refs["last_topic"]}
        return None

    def session_count(self) -> int:
        with self._lock:
            self._expire_locked(time.time())
            return len(self._sessions)


conversation_context = ConversationContextStore()
