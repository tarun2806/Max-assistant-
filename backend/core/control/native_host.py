import hmac
import json
import logging
import os
import secrets
import socket
import threading
import time
from pathlib import Path
from typing import Dict, Optional, Tuple

logger = logging.getLogger("NATIVE_HOST")


class NativeHostSessionBroker:
    """
    Trusted desktop session broker for a future signed native macOS host shell.

    Properties:
      - Issues opaque, expiring, revocable session tokens (`nh_<random>`).
      - Constant-time verification (`hmac.compare_digest`).
      - Optional local Unix domain socket IPC listener restricted to 0o600
        (same-UID OS protection; no TCP port exposed).
    """

    DEFAULT_TTL_S = 3600.0

    def __init__(self, ttl_s: float = DEFAULT_TTL_S):
        self.ttl_s = max(0.05, float(ttl_s))
        self._lock = threading.Lock()
        self._sessions: Dict[str, Tuple[str, float]] = {}  # token -> (session_id, expires_at)
        self._sock: Optional[socket.socket] = None
        self._sock_path: Optional[Path] = None
        self._ipc_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()

    def _purge_expired_locked(self) -> None:
        now = time.time()
        expired = [tok for tok, (_, exp) in self._sessions.items() if now > exp]
        for tok in expired:
            self._sessions.pop(tok, None)

    def issue_session(self) -> Tuple[str, str, float]:
        """Returns (session_id, session_token, expires_in_s)."""
        session_id = f"desk_{secrets.token_urlsafe(12)}"
        token = f"nh_{secrets.token_urlsafe(24)}"
        with self._lock:
            self._purge_expired_locked()
            self._sessions[token] = (session_id, time.time() + self.ttl_s)
        return session_id, token, self.ttl_s

    def validate_session(self, token: Optional[str]) -> Optional[str]:
        """Validates token and returns its trusted session_id, or None."""
        if not token or not isinstance(token, str):
            return None
        with self._lock:
            self._purge_expired_locked()
            for candidate, (sid, exp) in list(self._sessions.items()):
                if hmac.compare_digest(candidate, token):
                    if time.time() > exp:
                        self._sessions.pop(candidate, None)
                        return None
                    return sid
        return None

    def revoke_session(self, token: Optional[str]) -> bool:
        if not token or not isinstance(token, str):
            return False
        with self._lock:
            for candidate in list(self._sessions.keys()):
                if hmac.compare_digest(candidate, token):
                    self._sessions.pop(candidate, None)
                    return True
        return False

    def start_ipc(self, socket_path: Path) -> Path:
        """Starts a 0o600 Unix domain socket IPC listener for local host requests."""
        path = Path(socket_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            path.unlink()
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(str(path))
        os.chmod(str(path), 0o600)
        sock.listen(8)
        sock.settimeout(0.2)
        self._sock = sock
        self._sock_path = path
        self._stop_event.clear()

        def _serve():
            while not self._stop_event.is_set():
                try:
                    conn, _ = sock.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                try:
                    conn.settimeout(1.0)
                    raw = conn.recv(4096).decode("utf-8", errors="ignore").strip()
                    req = json.loads(raw) if raw else {}
                    op = req.get("op")
                    if op == "issue":
                        sid, tok, ttl = self.issue_session()
                        resp = {"ok": True, "session_id": sid, "token": tok, "expires_in": ttl}
                    elif op == "validate":
                        sid = self.validate_session(req.get("token"))
                        resp = {"ok": sid is not None, "session_id": sid}
                    elif op == "revoke":
                        ok = self.revoke_session(req.get("token"))
                        resp = {"ok": ok}
                    else:
                        resp = {"ok": False, "error": "unsupported_op"}
                    conn.sendall(json.dumps(resp).encode("utf-8"))
                except Exception:
                    try:
                        conn.sendall(b'{"ok": false, "error": "invalid_request"}')
                    except OSError:
                        pass
                finally:
                    conn.close()

        self._ipc_thread = threading.Thread(target=_serve, daemon=True)
        self._ipc_thread.start()
        return path

    def stop_ipc(self) -> None:
        self._stop_event.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._ipc_thread is not None:
            self._ipc_thread.join(timeout=2.0)
            self._ipc_thread = None
        if self._sock_path is not None and self._sock_path.exists():
            try:
                self._sock_path.unlink()
            except OSError:
                pass
            self._sock_path = None


_broker_singleton: Optional[NativeHostSessionBroker] = None
_broker_lock = threading.Lock()


def get_native_host_broker() -> NativeHostSessionBroker:
    """Returns the shared NativeHostSessionBroker instance for the backend process."""
    global _broker_singleton
    with _broker_lock:
        if _broker_singleton is None:
            _broker_singleton = NativeHostSessionBroker()
        return _broker_singleton
