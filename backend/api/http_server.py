import asyncio
import hmac
import json
import logging
import os
import secrets
import threading
import time
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, File, HTTPException, Query, UploadFile, WebSocket, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from core.agent_bus import bus_instance as bus
from core.config import ConfigError, LOGS_DIR, MEMORY_DIR, load_settings
from core.kernel_state import SystemState, kernel_state

logger = logging.getLogger("API_SERVER")

MAX_VOICE_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB

settings = load_settings()

app = FastAPI(title="MAX OS API Gateway")

# Global System State
latest_telemetry = {"cpu": 0, "ram": 0, "uptime": "0s", "battery": None}
agent_registry = {}
model_status = {"groq": "unknown", "max_core_v4": "unknown"}
server_loop = None

_bridge_initialized = False
_monatomic_seq_id = 0


def update_telemetry(payload: Dict[str, Any]):
    global latest_telemetry
    latest_telemetry["cpu"] = payload.get("cpu_percent", 0)
    latest_telemetry["ram"] = payload.get("ram_percent", 45)
    latest_telemetry["uptime"] = f"{payload.get('uptime', 0)}s"
    if "battery" in payload:
        latest_telemetry["battery"] = payload["battery"]


def update_agent_status(payload: Dict[str, Any]):
    agent_name = payload.get("agent", "unknown")
    agent_registry[agent_name] = {
        "status": payload.get("status", "active"),
        "last_seen": json.dumps(payload.get("timestamp", "")),
    }


# Security & authentication (no hardcoded fallback secret)
security = HTTPBearer()


class WebSocketTicketStore:
    """Short-lived, single-use WebSocket ticket store (never logs ticket values)."""

    def __init__(self, ttl_s: float = 30.0):
        self.ttl_s = ttl_s
        self._lock = threading.Lock()
        self._tickets: Dict[str, float] = {}

    def issue(self) -> tuple[str, float]:
        ticket = secrets.token_urlsafe(32)
        expires_at = time.time() + self.ttl_s
        with self._lock:
            self._purge_expired_locked()
            self._tickets[ticket] = expires_at
        return ticket, self.ttl_s

    def consume(self, ticket: Optional[str]) -> bool:
        if not ticket:
            return False
        now = time.time()
        with self._lock:
            self._purge_expired_locked()
            matched_key = None
            for candidate in list(self._tickets.keys()):
                if hmac.compare_digest(candidate, ticket):
                    matched_key = candidate
                    break
            if matched_key is None:
                return False
            expires_at = self._tickets.pop(matched_key)
            return now <= expires_at

    def _purge_expired_locked(self) -> None:
        now = time.time()
        expired = [t for t, exp in self._tickets.items() if now > exp]
        for t in expired:
            self._tickets.pop(t, None)


ws_ticket_store = WebSocketTicketStore(ttl_s=settings.ws_ticket_ttl_s)


def _get_configured_token() -> str:
    """Loads current access token from environment-backed settings; fails closed if missing."""
    current = load_settings(load_dotenv_file=False)
    return current.require_access_token()


def verify_token(credentials: HTTPAuthorizationCredentials = Depends(security)):
    """Validates Bearer token using constant-time comparison; never logs secrets."""
    try:
        expected = _get_configured_token()
    except ConfigError:
        logger.error("API authentication rejected: MAX_ACCESS_TOKEN is not configured.")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Server authentication is not configured",
        )

    if not hmac.compare_digest(credentials.credentials, expected):
        logger.warning("API: Denied request with invalid credentials.")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid authentication credentials",
        )
    return True


# WebSocket Management
class ConnectionManager:
    def __init__(self):
        self.active_connections: List[WebSocket] = []

    async def connect(self, websocket: WebSocket, ticket: Optional[str] = None) -> bool:
        """Accepts connection and validates single-use ticket (never logs ticket value)."""
        await websocket.accept()

        if not ws_ticket_store.consume(ticket):
            logger.warning("WS: Denied connection attempt with missing, expired, or reused ticket.")
            await websocket.close(code=4003)
            return False

        self.active_connections.append(websocket)
        logger.info("WS: Client connected with valid single-use ticket.")
        return True

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)

    async def broadcast(self, message: str):
        for connection in list(self.active_connections):
            try:
                await connection.send_text(message)
            except Exception:
                pass


manager = ConnectionManager()


# Neural Bridge: Bus -> WebSocket (Singleton)
class NeuralBridge:
    _instance = None
    _initialized = False
    _monatomic_seq_id = 0
    _last_bridge_time = {}
    _stream_buffers = {}

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(NeuralBridge, cls).__new__(cls)
        return cls._instance

    def initialize(self):
        if self._initialized:
            logger.info("Neural Bridge: Already active. Skipping subscription phase.")
            return

        events_to_bridge = [
            "RESPONSE_START", "RESPONSE_STREAM", "INTERACTION_FINAL",
            "TELEMETRY_UPDATE", "AGENT_STATUS", "SYSTEM_ERROR",
            "UI_TEXT", "AGENT_READY", "AUDIO_LEVEL", "VISION_CAPTURE_REQUEST",
            "VOICE_STATE",
        ]

        for etype in events_to_bridge:
            bus.subscribe(etype, lambda p, et=etype: self.forward_event(et, p))

        kernel_state.subscribe(
            lambda state: self.forward_event("SYSTEM_STATE", {"status": state.value})
        )

        self._initialized = True
        logger.info("Neural Bridge: Initialized (Singleton Guard Active).")

    def forward_event(self, event_type: str, payload: Dict[str, Any]):
        try:
            current_time = time.time()
            curr_state = kernel_state.get_state()
            is_degraded = curr_state == SystemState.DEGRADED

            if event_type == "SYSTEM_STATE":
                if current_time - self._last_bridge_time.get("SYSTEM_STATE", 0) < 2.0:
                    return
                self._last_bridge_time["SYSTEM_STATE"] = current_time

            if event_type == "TELEMETRY_UPDATE":
                update_telemetry(payload)
                limit = 15.0 if is_degraded else 5.0
                if current_time - self._last_bridge_time.get("TELEMETRY_UPDATE_UI", 0) < limit:
                    return
                self._last_bridge_time["TELEMETRY_UPDATE_UI"] = current_time

            if event_type == "AUDIO_LEVEL":
                limit = 0.2 if is_degraded else 0.05
                if current_time - self._last_bridge_time.get("AUDIO_LEVEL", 0) < limit:
                    return
                self._last_bridge_time["AUDIO_LEVEL"] = current_time

            if event_type == "RESPONSE_STREAM":
                req_id = payload.get("response_id") or payload.get("request_id")
                if req_id:
                    limit = 0.3 if is_degraded else 0.15
                    if current_time - self._stream_buffers.get(req_id, 0) < limit:
                        return
                    self._stream_buffers[req_id] = current_time

            if event_type in ["AGENT_STATUS", "TELEMETRY_HEARTBEAT"]:
                update_agent_status(payload)

            self._monatomic_seq_id += 1
            req_id = payload.get("response_id") or payload.get("request_id")

            envelope = json.dumps({
                "type": event_type,
                "payload": payload,
                "timestamp": current_time,
                "request_id": req_id,
                "seq_id": self._monatomic_seq_id,
            })

            global server_loop
            if server_loop and server_loop.is_running():
                asyncio.run_coroutine_threadsafe(manager.broadcast(envelope), server_loop)
        except Exception as e:
            logger.error("Neural Bridge Dispatch Failure: %s", e)


neural_bridge = NeuralBridge()
neural_bridge.initialize()

# Explicit local CORS origins (no wildcard '*' with credentials)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


class CommandRequest(BaseModel):
    text: str
    context: dict = {}
    session_id: Optional[str] = None


class VisionRequest(BaseModel):
    image: str
    text: Optional[str] = "What is this?"
    request_id: Optional[str] = None


@app.post("/ws/ticket", dependencies=[Depends(verify_token)])
async def issue_ws_ticket():
    """Issues a short-lived, single-use WebSocket authentication ticket."""
    ticket, expires_in = ws_ticket_store.issue()
    return {"ticket": ticket, "expires_in": expires_in}


@app.post("/input", dependencies=[Depends(verify_token)])
async def receive_text(request: CommandRequest):
    """Entry point for text commands. Uses an isolated ephemeral session if none supplied."""
    from core.conversation_context import conversation_context

    session_id = conversation_context.resolve_session_id(request.session_id)
    logger.info("API: Received text command (length=%d)", len(request.text))

    result = await bus.request(
        "TEXT_INPUT",
        {
            "text": request.text,
            "context": request.context,
            "session_id": session_id,
        },
        response_type="INTERACTION_FINAL",
        timeout=45.0,
    )

    if result:
        return {
            "status": "ok",
            "response": result.get("text"),
            "response_id": result.get("request_id"),
            "session_id": session_id,
        }
    return {"status": "ok", "response": "Task dispatched, Sir.", "session_id": session_id}


@app.post("/vision", dependencies=[Depends(verify_token)])
async def receive_vision(request: VisionRequest):
    """Entry point for image-based reasoning."""
    logger.info("API: Received Vision Request (bytes=%d)", len(request.image))

    bus.emit("VISION_ANALYSIS_REQUEST", {
        "image": request.image,
        "text": request.text,
        "request_id": request.request_id or f"vis_{int(time.time())}",
    })

    return {"status": "optical_link_engaged"}


@app.post("/voice-input", dependencies=[Depends(verify_token)])
async def receive_voice(file: UploadFile = File(...)):
    """Slow-path audio upload with size limit and anchored storage path."""
    content = await file.read(MAX_VOICE_UPLOAD_BYTES + 1)
    if len(content) > MAX_VOICE_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="Audio upload exceeds maximum allowed size (10 MB).",
        )

    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    temp_path = LOGS_DIR / f"temp_voice_{os.urandom(8).hex()}.webm"
    with open(temp_path, "wb") as f:
        f.write(content)

    logger.info("API: Queued audio for background archival (bytes=%d).", len(content))

    bus.emit(
        "AUDIO_INPUT",
        {"path": str(temp_path), "context": {"purpose": "archival"}},
        sender="api_gate",
    )

    return {"status": "queued", "message": "Audio ingested for memory."}


@app.get("/health", dependencies=[Depends(verify_token)])
async def health_check():
    """Authenticated system vitals."""
    mem_size = 0
    long_term_path = MEMORY_DIR / "long_term.json"
    try:
        if long_term_path.exists():
            mem_size = long_term_path.stat().st_size
    except OSError:
        pass

    current_settings = load_settings(load_dotenv_file=False)
    models = {
        "groq": "configured" if current_settings.has_groq_key() else "missing_key",
        "whisper": "local-lazy-load",
    }

    return {
        "status": kernel_state.get_state().value,
        "timestamp": time.time(),
        "agents": {name: data["status"] for name, data in agent_registry.items()},
        "memory_size_bytes": mem_size,
        "vitals": latest_telemetry,
        "models": models,
    }


@app.get("/audit", dependencies=[Depends(verify_token)])
async def system_audit():
    """Authenticated security/configuration summary (never exposes secret values)."""
    current_settings = load_settings(load_dotenv_file=False)
    warnings = []
    if not current_settings.access_token:
        warnings.append("MAX_ACCESS_TOKEN is not configured")
    if not current_settings.memory_key:
        warnings.append("Using local key file for memory encryption vault")
    if current_settings.enable_code_lab:
        warnings.append("CodeLab arbitrary Python execution is explicitly enabled")

    return {
        "config": current_settings.safe_summary(),
        "risks": {
            "level": "low" if not warnings else "medium",
            "warnings": warnings,
        },
    }


@app.get("/introspection", dependencies=[Depends(verify_token)])
async def system_introspection():
    """Authenticated internal event-bus state."""
    return {
        "active_agents": list(agent_registry.keys()),
        "current_focus_id": bus.latest_focus_id,
        "is_speaking": bus.is_speaking,
        "pending_events": bus.event_queue.qsize(),
        "active_subscriptions": {etype: len(subs) for etype, subs in bus.subscribers.items()},
    }


@app.get("/debug/snapshot", dependencies=[Depends(verify_token)])
async def debug_snapshot():
    """Authenticated live debug snapshot."""
    return {
        "kernel_state": kernel_state.get_state().value,
        "active_agents": agent_registry,
        "event_log": bus.get_event_history(),
        "system_vitals": latest_telemetry,
    }


@app.get("/status")
async def get_system_status():
    """Public minimal liveness endpoint (exposes no config, secrets, or internals)."""
    return {"status": "ok"}


@app.get("/system/stats", dependencies=[Depends(verify_token)])
async def get_system_stats():
    """Authenticated system vitals."""
    return latest_telemetry


@app.get("/voice/status", dependencies=[Depends(verify_token)])
async def get_voice_status():
    """Authenticated snapshot of the authoritative VoiceSessionController."""
    controller = getattr(app.state, "voice_session", None)
    if controller is None:
        return {"available": False, "state": "IDLE", "muted": False, "reason": "Voice controller not initialized."}
    return {"available": True, **controller.snapshot()}


class VoiceMuteRequest(BaseModel):
    muted: bool


@app.post("/voice/mute", dependencies=[Depends(verify_token)])
async def set_voice_mute(request: VoiceMuteRequest):
    controller = getattr(app.state, "voice_session", None)
    if controller is None:
        raise HTTPException(status_code=503, detail="Voice controller not initialized.")
    controller.set_muted(request.muted)
    return {"status": "ok", **controller.snapshot()}


@app.post("/voice/stop", dependencies=[Depends(verify_token)])
async def stop_voice():
    pipeline = getattr(app.state, "audio_pipeline", None)
    if pipeline is not None and hasattr(pipeline, "stop"):
        pipeline.stop()
    controller = getattr(app.state, "voice_session", None)
    if controller is None:
        raise HTTPException(status_code=503, detail="Voice controller not initialized.")
    controller.stop()
    return {"status": "ok", **controller.snapshot()}


@app.post("/voice/interrupt", dependencies=[Depends(verify_token)])
async def interrupt_voice():
    controller = getattr(app.state, "voice_session", None)
    if controller is None:
        raise HTTPException(status_code=503, detail="Voice controller not initialized.")
    controller.interrupt(reason="api_interrupt")
    return {"status": "ok", **controller.snapshot()}


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket, ticket: str = Query(None)):
    """WebSocket authenticated via short-lived, single-use ticket (no reusable token in URL)."""
    logger.info("WS: Incoming connection attempt.")
    is_allowed = await manager.connect(websocket, ticket)
    if not is_allowed:
        return

    await websocket.send_text(json.dumps({
        "type": "SYSTEM_STATE",
        "payload": {"status": kernel_state.get_state().value},
    }))

    from core.conversation_context import conversation_context

    ws_session_id = conversation_context.new_ephemeral_session_id()

    try:
        while True:
            raw_msg = await websocket.receive_text()
            try:
                data = json.loads(raw_msg)
            except json.JSONDecodeError:
                continue
            if not isinstance(data, dict):
                continue
            msg_type = data.get("type")
            if msg_type in ("input", "TEXT_INPUT") and isinstance(data.get("text"), str) and data["text"].strip():
                raw_sid = data.get("session_id")
                session_id = (
                    raw_sid.strip()
                    if conversation_context.is_valid_session_id(raw_sid)
                    else ws_session_id
                )
                context = data.get("context") if isinstance(data.get("context"), dict) else {}
                result = await bus.request(
                    "TEXT_INPUT",
                    {"text": data["text"], "context": context, "session_id": session_id},
                    response_type="INTERACTION_FINAL",
                    timeout=45.0,
                )
                if result:
                    await websocket.send_text(json.dumps({
                        "type": "INTERACTION_FINAL",
                        "payload": {"text": result.get("text"), "session_id": session_id},
                        "request_id": result.get("request_id"),
                    }))
    except WebSocketDisconnect:
        manager.disconnect(websocket)
        logger.info("API: Client disconnected. Stopping all output.")
        if bus.loop:
            bus.emit("STOP_OUTPUT", {}, sender="api_gate")
