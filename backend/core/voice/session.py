import hashlib
import hmac
import logging
import re
import secrets
import threading
import time
from enum import Enum
from typing import Any, Dict, Optional, Set, Tuple

from core.agent_bus import AgentBus
from core.conversation_context import conversation_context

logger = logging.getLogger("VOICE_SESSION")


class VoiceState(str, Enum):
    IDLE = "IDLE"
    WAKE_LISTENING = "WAKE_LISTENING"
    ACTIVATED = "ACTIVATED"
    RECORDING = "RECORDING"
    TRANSCRIBING = "TRANSCRIBING"
    THINKING = "THINKING"
    SPEAKING = "SPEAKING"
    INTERRUPTED = "INTERRUPTED"
    STOPPING = "STOPPING"
    ERROR = "ERROR"


VALID_VOICE_TRANSITIONS: Dict[VoiceState, Set[VoiceState]] = {
    VoiceState.IDLE: {VoiceState.WAKE_LISTENING, VoiceState.ACTIVATED, VoiceState.RECORDING, VoiceState.STOPPING, VoiceState.ERROR},
    VoiceState.WAKE_LISTENING: {VoiceState.ACTIVATED, VoiceState.IDLE, VoiceState.STOPPING, VoiceState.ERROR},
    VoiceState.ACTIVATED: {VoiceState.RECORDING, VoiceState.IDLE, VoiceState.STOPPING, VoiceState.ERROR},
    VoiceState.RECORDING: {VoiceState.TRANSCRIBING, VoiceState.INTERRUPTED, VoiceState.IDLE, VoiceState.STOPPING, VoiceState.ERROR},
    VoiceState.TRANSCRIBING: {VoiceState.THINKING, VoiceState.INTERRUPTED, VoiceState.IDLE, VoiceState.STOPPING, VoiceState.ERROR},
    VoiceState.THINKING: {VoiceState.SPEAKING, VoiceState.INTERRUPTED, VoiceState.IDLE, VoiceState.STOPPING, VoiceState.ERROR},
    VoiceState.SPEAKING: {VoiceState.INTERRUPTED, VoiceState.WAKE_LISTENING, VoiceState.IDLE, VoiceState.STOPPING, VoiceState.ERROR},
    VoiceState.INTERRUPTED: {VoiceState.RECORDING, VoiceState.WAKE_LISTENING, VoiceState.IDLE, VoiceState.STOPPING, VoiceState.ERROR},
    VoiceState.STOPPING: {VoiceState.IDLE, VoiceState.ERROR},
    VoiceState.ERROR: {VoiceState.IDLE, VoiceState.WAKE_LISTENING, VoiceState.STOPPING},
}


class InvalidVoiceTransitionError(RuntimeError):
    """Raised when an invalid voice state transition is attempted."""


_CONFIRM_PHRASE_RE = re.compile(
    r"^\s*(?:yes[,\s]+confirm|confirm\s+(?:it|action|that)|approve\s+(?:it|action|that))\s*[.!?]*\s*$",
    re.IGNORECASE,
)
_CANCEL_PHRASE_RE = re.compile(
    r"^\s*(?:no[,\s]+cancel|cancel(?:\s+(?:it|action|that))?|deny(?:\s+(?:it|action|that))?|stop\s+it)\s*[.!?]*\s*$",
    re.IGNORECASE,
)
_AMBIGUOUS_CONFIRM_RE = re.compile(
    r"^\s*(?:yes|yeah|yep|yup|ok|okay|sure|go\s+ahead|do\s+it|no|nope)\s*[.!?]*\s*$",
    re.IGNORECASE,
)
TRUSTED_VOICE_CONFIRMATION_SOURCES = frozenset({"voice"})
_VOICE_PROVENANCE_SECRET = secrets.token_hex(32)
_VOICE_PROVENANCE_TTL_S = 120.0
_provenance_lock = threading.Lock()
_consumed_provenance_markers: Dict[str, int] = {}  # nonce -> monotonic expiry_ms
_MAX_CONSUMED_MARKERS = 512


def _sign_provenance_payload(session_id: str, request_id: str, nonce: str, issued_ms: int) -> str:
    msg = f"{session_id or ''}|{request_id or ''}|{nonce}|{issued_ms}".encode("utf-8")
    return hmac.new(_VOICE_PROVENANCE_SECRET.encode("ascii"), msg, hashlib.sha256).hexdigest()


def _purge_expired_consumed_locked(now_ms: int) -> None:
    expired = [n for n, exp_ms in _consumed_provenance_markers.items() if exp_ms <= now_ms]
    for n in expired:
        _consumed_provenance_markers.pop(n, None)


def issue_voice_provenance_marker(
    session_id: str,
    request_id: str,
    *,
    _issued_ms: Optional[int] = None,
) -> str:
    """Issues a nonce+monotonic-timestamp HMAC marker bound to session_id and request_id."""
    nonce = secrets.token_hex(16)
    issued_ms = int(time.monotonic() * 1000) if _issued_ms is None else int(_issued_ms)
    sig = _sign_provenance_payload(session_id, request_id, nonce, issued_ms)
    return f"{nonce}.{issued_ms}.{sig}"


def _parse_and_verify_marker(
    marker: Optional[str],
    session_id: str,
    request_id: str,
    max_age_s: float = _VOICE_PROVENANCE_TTL_S,
) -> Optional[Tuple[str, int]]:
    if not isinstance(marker, str) or not marker:
        return None
    parts = marker.split(".")
    if len(parts) != 3:
        return None
    nonce, issued_str, sig = parts
    if not nonce or not issued_str.isdigit() or not sig:
        return None
    issued_ms = int(issued_str)
    expected = _sign_provenance_payload(session_id, request_id, nonce, issued_ms)
    if not hmac.compare_digest(sig, expected):
        return None
    now_ms = int(time.monotonic() * 1000)
    ttl_ms = max(1, int(float(max_age_s) * 1000))
    if issued_ms > now_ms + 1000 or (now_ms - issued_ms) > ttl_ms:
        return None
    return nonce, issued_ms + ttl_ms


def verify_voice_provenance_marker(
    marker: Optional[str],
    session_id: str,
    request_id: str,
    *,
    max_age_s: float = _VOICE_PROVENANCE_TTL_S,
) -> bool:
    """Constant-time verification (non-consuming) of marker signature and monotonic lifetime."""
    return _parse_and_verify_marker(marker, session_id, request_id, max_age_s=max_age_s) is not None


def consume_voice_provenance_marker(
    marker: Optional[str],
    session_id: str,
    request_id: str,
    *,
    max_age_s: float = _VOICE_PROVENANCE_TTL_S,
) -> bool:
    """
    Atomically verifies and consumes a nonce+monotonic-expiry voice provenance marker.
    Never evicts an unexpired consumed nonce; fails closed when capacity is reached.
    """
    parsed = _parse_and_verify_marker(marker, session_id, request_id, max_age_s=max_age_s)
    if parsed is None:
        return False
    nonce, expiry_ms = parsed
    now_ms = int(time.monotonic() * 1000)
    with _provenance_lock:
        _purge_expired_consumed_locked(now_ms)
        if nonce in _consumed_provenance_markers:
            return False
        if len(_consumed_provenance_markers) >= _MAX_CONSUMED_MARKERS:
            return False
        _consumed_provenance_markers[nonce] = expiry_ms
    return True


def is_trusted_voice_source(source: Optional[str]) -> bool:
    """Strict allowlist: only finalized voice pipeline transcripts may authorize confirmations."""
    if not isinstance(source, str):
        return False
    return source.strip().lower() in TRUSTED_VOICE_CONFIRMATION_SOURCES


def is_untrusted_voice_source(source: Optional[str]) -> bool:
    """Returns True for any missing, unknown, or non-voice source."""
    return not is_trusted_voice_source(source)


def is_ambiguous_confirmation(text: str) -> bool:
    """Returns True for bare yes/no/ok utterances that require explicit clarification."""
    if not text or not isinstance(text, str):
        return False
    return bool(_AMBIGUOUS_CONFIRM_RE.match(text)) and parse_voice_confirmation(text) is None


def format_task_speech_summary(record: Any) -> str:
    """
    Produces a concise, honest, non-leaking spoken status summary for a TaskRecord.
    Never speaks approval tokens, typed text, passwords, or private browser contents.
    """
    status_val = getattr(getattr(record, "status", None), "value", str(getattr(record, "status", "") or "")).lower()
    if status_val == "awaiting_approval":
        return "Waiting for your approval. Please say 'Yes, confirm' to approve or 'No, cancel' to cancel."
    if status_val == "completed":
        steps = list(getattr(record, "steps", None) or [])
        if steps:
            all_verified = all(
                bool(((getattr(s, "result", None) or {}).get("data") or {}).get("verified", True))
                for s in steps
                if getattr(getattr(s, "status", None), "value", "") == "completed"
            )
            if not all_verified:
                return "I couldn't verify that action."
        return "The operation completed successfully."
    if status_val == "cancelled":
        summary = str(getattr(record, "final_summary", "") or "")
        if "still finishing" in summary.lower():
            return "Cancellation requested; the current operation is still finishing."
        return "Task cancelled."
    if status_val == "failed":
        return "I couldn't complete that action."
    return "Working on your request."


def parse_voice_confirmation(text: str) -> Optional[str]:
    """
    Strictly parses explicit spoken confirmation/cancellation phrases.
    Never treats a bare 'yes', 'ok', or 'sure' as approval for a sensitive action.
    """
    if not text or not isinstance(text, str):
        return None
    if _CONFIRM_PHRASE_RE.match(text):
        return "confirm"
    if _CANCEL_PHRASE_RE.match(text):
        return "cancel"
    return None


def resolve_voice_confirmation(
    text: str,
    pending_token: Optional[str],
    permission_mgr=None,
    session_id: Optional[str] = None,
) -> Tuple[str, Optional[str]]:
    """
    Matches an explicit spoken confirmation/cancellation against a specific
    pending PermissionManager token. Returns (decision, message).
    """
    if not pending_token:
        return "no_pending", "There is no pending action awaiting confirmation."

    parsed = parse_voice_confirmation(text)
    if parsed is None:
        return "ambiguous", "Please say 'Yes, confirm' to approve or 'No, cancel' to cancel."

    from core.permissions import permission_manager as default_pm
    pm = permission_mgr or default_pm
    with pm._lock:
        pm._purge_expired_locked()
        entry = pm._pending_confirmations.get(pending_token)
        if entry is None:
            return "expired", "That pending approval has expired or is no longer valid."
        if session_id is not None and entry[3] != session_id:
            return "expired", "That pending approval does not belong to this session."

    if parsed == "cancel":
        pm.revoke_confirmation(pending_token)
        return "cancelled", "Action cancelled."

    return "confirmed", "Voice confirmation accepted for the pending action."


class VoiceSessionController:
    """
    Single authoritative voice-session state machine.
    Routes finalized transcripts into the Phase 3 TEXT_INPUT pipeline while
    preserving session_id continuity and handling barge-in interruptions.
    """

    def __init__(self, bus: AgentBus, session_id: Optional[str] = None):
        self.bus = bus
        self._lock = threading.Lock()
        self.state = VoiceState.IDLE
        self.session_id = conversation_context.resolve_session_id(session_id)
        self.active_request_id: Optional[str] = None
        self.muted = False
        self.last_error: Optional[str] = None
        self.last_transition_ts = time.time()

    def transition(self, target: VoiceState, reason: str = "") -> VoiceState:
        """Performs a validated state transition and emits VOICE_STATE."""
        with self._lock:
            if self.state == target:
                return self.state
            allowed = VALID_VOICE_TRANSITIONS.get(self.state, set())
            if target not in allowed:
                raise InvalidVoiceTransitionError(
                    f"Illegal voice transition: {self.state.value} -> {target.value}"
                )
            old = self.state
            self.state = target
            self.last_transition_ts = time.time()

        logger.info("VoiceState: %s -> %s (%s)", old.value, target.value, reason or "ok")
        self.bus.emit("VOICE_STATE", {
            "state": target.value,
            "previous": old.value,
            "session_id": self.session_id,
            "muted": self.muted,
            "request_id": self.active_request_id,
        })
        return target

    def set_muted(self, muted: bool) -> None:
        with self._lock:
            self.muted = bool(muted)
        if muted and self.state in (VoiceState.WAKE_LISTENING, VoiceState.RECORDING):
            self.transition(VoiceState.IDLE, reason="muted")

    def start_wake_listening(self) -> VoiceState:
        if self.muted:
            return self.state
        return self.transition(VoiceState.WAKE_LISTENING, reason="wake_listening_enabled")

    def on_wake_detected(self) -> VoiceState:
        if self.muted:
            return self.state
        if self.state == VoiceState.SPEAKING:
            return self.interrupt(reason="wake_barge_in")
        return self.transition(VoiceState.ACTIVATED, reason="wake_phrase_detected")

    def start_recording(self) -> VoiceState:
        if self.muted:
            return self.state
        return self.transition(VoiceState.RECORDING, reason="recording_started")

    def submit_transcript(self, text: str, request_id: Optional[str] = None) -> bool:
        """
        Hands finalized STT text into the authoritative Phase 3 TEXT_INPUT pipeline.
        Never creates a separate voice reasoning or planning engine.
        """
        cleaned = (text or "").strip()
        if not cleaned:
            self.transition(VoiceState.IDLE, reason="empty_transcript")
            return False

        self.active_request_id = request_id or f"voice_{int(time.time() * 1000)}"
        self.transition(VoiceState.THINKING, reason="transcript_submitted")
        self.bus.emit("TEXT_INPUT", {
            "text": cleaned,
            "source": "voice",
            "session_id": self.session_id,
            "request_id": self.active_request_id,
            "_voice_provenance": issue_voice_provenance_marker(self.session_id, self.active_request_id),
            "context": {"channel": "voice", "session_id": self.session_id},
        })
        return True

    def interrupt(self, reason: str = "user_barge_in") -> VoiceState:
        """Cancels current TTS output and listener activity cleanly (barge-in)."""
        req_id = self.active_request_id
        self.bus.emit("STOP_OUTPUT", {"request_id": req_id})
        self.bus.emit("STOP_LISTENER", {"request_id": req_id})
        if self.state in (VoiceState.SPEAKING, VoiceState.THINKING, VoiceState.RECORDING, VoiceState.TRANSCRIBING):
            return self.transition(VoiceState.INTERRUPTED, reason=reason)
        return self.state

    def recover_from_error(self, error_message: str) -> VoiceState:
        self.last_error = error_message
        if self.state != VoiceState.ERROR:
            self.transition(VoiceState.ERROR, reason=error_message)
        return self.transition(VoiceState.IDLE, reason="recovered")

    def stop(self) -> VoiceState:
        """Stops active voice activity cleanly and returns to IDLE."""
        if self.state == VoiceState.IDLE:
            return self.state
        self.bus.emit("STOP_OUTPUT", {"request_id": self.active_request_id})
        self.bus.emit("STOP_LISTENER", {"request_id": self.active_request_id})
        self.transition(VoiceState.STOPPING, reason="shutdown")
        return self.transition(VoiceState.IDLE, reason="stopped")

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "state": self.state.value,
                "session_id": self.session_id,
                "muted": self.muted,
                "active_request_id": self.active_request_id,
                "last_error": self.last_error,
            }
