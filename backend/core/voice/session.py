import logging
import re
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
