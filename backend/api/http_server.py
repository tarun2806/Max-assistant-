import logging
import os
from fastapi import FastAPI, UploadFile, File, HTTPException, WebSocket, WebSocketDisconnect, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Dict, Any, Optional, List
import json
import asyncio
import time
from core.kernel_state import kernel_state, SystemState

logger = logging.getLogger("API_SERVER")

app = FastAPI(title="MAX OS v3.0 API Gate")

# Global System State
latest_telemetry = {"cpu": 0, "ram": 0, "uptime": "0s", "battery": None}
agent_registry = {}  # Tracks last seen status of all core agents
model_status = {"groq": "unknown", "max_core_v4": "unknown"}
server_loop = None # Global loop for bridging async tasks from sync context

from core.agent_bus import bus_instance as bus
# --- BRIDGE STATE (Singleton-Safe) ---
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
        "last_seen": json.dumps(payload.get("timestamp", "")) # Non-sensitive timestamp
    }

# 🔐 SECURITY & AUTHENTICATION
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi import Depends, status

security = HTTPBearer()
ACCESS_TOKEN = os.getenv("MAX_ACCESS_TOKEN", "max_secure_v4_2026") # Fallback for dev

def verify_token(credentials: HTTPAuthorizationCredentials = Depends(security)):
    """Validates the Bearer token."""
    if credentials.credentials != ACCESS_TOKEN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid authentication credentials"
        )
    return credentials.credentials

# WebSocket Management
class ConnectionManager:
    def __init__(self):
        self.active_connections: List[WebSocket] = []

    async def connect(self, websocket: WebSocket, token: Optional[str] = None):
        """Accepts connection and then validates token."""
        await websocket.accept()
        
        if token != ACCESS_TOKEN:
            logger.warning(f"⛔ WS: Denied connection attempt with invalid token: '{token}' (Expected: '{ACCESS_TOKEN}')")
            await websocket.close(code=4003)
            return False
            
        self.active_connections.append(websocket)
        logger.info("🔌 WS: Client Connected Securely.")
        return True

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)

    async def broadcast(self, message: str):
        for connection in self.active_connections:
            try:
                await connection.send_text(message)
            except:
                pass

manager = ConnectionManager()

# --- NEURAL BRIDGE: Bus -> WebSocket (Singleton v4.2) ---
class NeuralBridge:
    """
    Stateful bridge between the backend AgentBus and the UI via WebSocket.
    Guarantees 'Subscribe Once' semantics using a singleton pattern.
    """
    _instance = None
    _initialized = False
    _monatomic_seq_id = 0
    _last_bridge_time = {} # event_type -> timestamp
    _stream_buffers = {}   # req_id -> timestamp (last emitted)

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(NeuralBridge, cls).__new__(cls)
        return cls._instance

    def initialize(self):
        """
        Idempotent discovery and attachment of Neural Bridge listeners.
        Rule: AgentBus subscribers must be attached EXACTLY ONCE per process.
        """
        if self._initialized:
            logger.info("🧠 Neural Bridge: Already active. Skipping subscription phase.")
            return

        # 1. Register Core Events
        events_to_bridge = [
            "RESPONSE_START", "RESPONSE_STREAM", "INTERACTION_FINAL",
            "TELEMETRY_UPDATE", "AGENT_STATUS", "SYSTEM_ERROR",
            "UI_TEXT", "AGENT_READY", "AUDIO_LEVEL", "VISION_CAPTURE_REQUEST"
        ]

        for etype in events_to_bridge:
            bus.subscribe(etype, lambda p, et=etype: self.forward_event(et, p))

        # 2. Register Kernel State (Special Case)
        kernel_state.subscribe(lambda state: self.forward_event("SYSTEM_STATE", {"status": state.value}))

        self._initialized = True
        logger.info("🧠 Neural Bridge: Initialized (Singleton Guard Active).")

    def forward_event(self, event_type: str, payload: Dict[str, Any]):
        """
        Throttles and envelopes events before broadcasting to active WebSockets.
        Implements BACKPRESSURE based on Kernel State.
        """
        try:
            current_time = time.time()
            curr_state = kernel_state.get_state()
            is_degraded = (curr_state == SystemState.DEGRADED)
            
            # --- THROTTLE LOGIC ---
            # Factor: Double throttles if degraded
            multiplier = 2.0 if is_degraded else 1.0

            # 1. State Jitter Mitigation (2s cooldown)
            if event_type == "SYSTEM_STATE":
                if current_time - self._last_bridge_time.get("SYSTEM_STATE", 0) < 2.0:
                    return
                self._last_bridge_time["SYSTEM_STATE"] = current_time

            # 2. Telemetry Updates (5s normal, 15s degraded)
            if event_type == "TELEMETRY_UPDATE":
                update_telemetry(payload)
                limit = 15.0 if is_degraded else 5.0
                if current_time - self._last_bridge_time.get("TELEMETRY_UPDATE_UI", 0) < limit:
                    return
                self._last_bridge_time["TELEMETRY_UPDATE_UI"] = current_time

            # 3. Audio Levels (20Hz normal, 5Hz if degraded)
            if event_type == "AUDIO_LEVEL":
                limit = 0.2 if is_degraded else 0.05 
                if current_time - self._last_bridge_time.get("AUDIO_LEVEL", 0) < limit:
                    return
                self._last_bridge_time["AUDIO_LEVEL"] = current_time

            # 4. Response Stream (Governor: 150ms cooldown, 300ms if degraded)
            if event_type == "RESPONSE_STREAM":
                req_id = payload.get("response_id") or payload.get("request_id")
                if req_id:
                    limit = 0.3 if is_degraded else 0.15
                    if current_time - self._stream_buffers.get(req_id, 0) < limit:
                        return
                    self._stream_buffers[req_id] = current_time

            # 5. Status Tracking
            if event_type in ["AGENT_STATUS", "TELEMETRY_HEARTBEAT"]:
                update_agent_status(payload)

            # --- ENVELOPE & DISPATCH ---
            self._monatomic_seq_id += 1
            req_id = payload.get("response_id") or payload.get("request_id")
            
            envelope = json.dumps({
                "type": event_type,
                "payload": payload,
                "timestamp": current_time,
                "request_id": req_id,
                "seq_id": self._monatomic_seq_id
            })
            
            global server_loop
            if server_loop and server_loop.is_running():
                asyncio.run_coroutine_threadsafe(manager.broadcast(envelope), server_loop)
                
        except Exception as e:
            logger.error(f"❌ Neural Bridge Dispatch Failure: {e}")

# Instantiate Singleton and Launch Bridge
neural_bridge = NeuralBridge()
neural_bridge.initialize()

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class CommandRequest(BaseModel):
    text: str
    context: dict = {}

@app.post("/input", dependencies=[Depends(verify_token)])
async def receive_text(request: CommandRequest):
    """Entry point for text commands."""
    logger.info(f"📥 API: Received text -> '{request.text}'")
    
    result = await bus.request("TEXT_INPUT", {
        "text": request.text,
        "context": request.context
    }, response_type="INTERACTION_FINAL", timeout=45.0)
    
    if result:
        return {
            "status": "ok", 
            "response": result.get("text"),
            "response_id": result.get("request_id")
        }
    return {"status": "ok", "response": "Task dispatched, Sir."}

class VisionRequest(BaseModel):
    image: str
    text: Optional[str] = "What is this?"
    request_id: Optional[str] = None

@app.post("/vision", dependencies=[Depends(verify_token)])
async def receive_vision(request: VisionRequest):
    """Entry point for image-based reasoning."""
    logger.info(f"📸 API: Received Vision Request. Image bytes: {len(request.image)}")
    
    # Emit to vision analysis handlers
    bus.emit("VISION_ANALYSIS_REQUEST", {
        "image": request.image,
        "text": request.text,
        "request_id": request.request_id or f"vis_{int(time.time())}"
    })
    
    return {"status": "optical_link_engaged"}

@app.post("/voice-input", dependencies=[Depends(verify_token)])
async def receive_voice(file: UploadFile = File(...)):
    """
    Slow-Path: Receives audio for memory/semantic archival ONLY.
    Does NOT trigger immediate response (Frontend Text path handles that).
    """
    temp_path = f"backend/logs/temp_voice_{os.urandom(4).hex()}.webm"
    with open(temp_path, "wb") as f:
        content = await file.read()
        f.write(content)
    
    logger.info("🎙️ API: Queued audio for background archival.")
    
    # 🔥 Fire-and-forget (Non-blocking)
    bus.emit("AUDIO_INPUT", {
        "path": temp_path,
        "context": {"purpose": "archival"} 
    }, sender="api_gate")

    return {"status": "queued", "message": "Audio ingested for memory."}

@app.get("/health", dependencies=[Depends(verify_token)])
async def health_check():
    """High-level system vitals: Agents, Memory, CPU/RAM, Models."""
    # Memory Profiling (Safe)
    mem_size = 0
    try:
        if os.path.exists("backend/memory/long_term.json"):
            # Check size without full read to avoid lock overhead
            mem_size = os.path.getsize("backend/memory/long_term.json")
    except: pass

    # Model Detection
    models = {
        "groq": "online" if os.getenv("GROQ_API_KEY") else "missing_key",
        "whisper": "local-lazy-load", 
        "ollama": "unknown"
    }

    return {
        "status": kernel_state.get_state().value,
        "timestamp": time.time(),
        "agents": {name: data["status"] for name, data in agent_registry.items()},
        "memory_size_bytes": mem_size,
        "vitals": latest_telemetry,
        "models": models
    }

@app.get("/audit", dependencies=[Depends(verify_token)])
async def system_audit():
    """Security and Architectural Audit of MAX OS Subsystems."""
    
    # Check for critical security warnings
    warnings = []
    if not os.getenv("MAX_ACCESS_TOKEN"): warnings.append("Using default insecure Access Token")
    if not os.getenv("MAX_MEMORY_KEY"): warnings.append("Using local ephemeral encryption key (vault)")
    
    return {
        "architecture": {
            "kernel": "MAX OS v4.0",
            "pattern": "Asynchronous Neural Event Bus (Scatter-Gather)",
            "safety": "Strict Access Control (SAC) + Thread Sandboxing"
        },
        "subsystems": {
            "security": "active (SecurityManager + SecureMemoryVault)",
            "cognition": "active (Think-Debounce-Cancel)",
            "memory": "active (Hybrid: AES-256 JSON + ChromaDB Vector)",
            "motor": "active (Safe Execution Sandbox)",
            "telemetry": "active (Structured JSON Logger)"
        },
        "risks": {
            "level": "low" if not warnings else "high",
            "warnings": warnings,
            "active_mitigations": ["Request Debouncing", "Execution Sandboxing", "Input Sanitization"]
        },
        "compliance": {
            "logs": "Traceable (Request ID correlated)",
            "storage": "Encrypted at Rest (AES-256)",
            "api": "Token Authenticated (Bearer)"
        }
    }

@app.get("/introspection", dependencies=[Depends(verify_token)])
async def system_introspection():
    """Deep-dive state analysis: Active subs, Focus ID, Pending events."""
    return {
        "active_agents": list(agent_registry.keys()),
        "current_focus_id": bus.latest_focus_id,
        "is_speaking": bus.is_speaking,
        "pending_events": bus.event_queue.qsize(),
        "active_subscriptions": {etype: len(subs) for etype, subs in bus.subscribers.items()}
    }

@app.get("/debug/snapshot", dependencies=[Depends(verify_token)])
async def debug_snapshot():
    """Live System HUD Snapshot."""
    return {
        "kernel_state": kernel_state.get_state().value,
        "active_agents": agent_registry,
        "event_log": bus.get_event_history(), 
        "system_vitals": latest_telemetry
    }

@app.get("/status")
async def get_system_status():
    return {"status": "ok", "kernel": "MAX OS v4.0", "ready": True}

@app.get("/system/stats", dependencies=[Depends(verify_token)])
async def get_system_stats():
    """Returns the latest captured system vitals."""
    return latest_telemetry

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket, token: str = Query(None)):
    # Authenticate Handshake
    logger.info(f"🔌 WS: Connection attempt with token: {token}")
    is_allowed = await manager.connect(websocket, token)
    if not is_allowed:
        return # Connection closed by manager

    # Push current kernel state immediately on connect (Sync Phase)
    await websocket.send_text(json.dumps({
        "type": "SYSTEM_STATE", 
        "payload": {"status": kernel_state.get_state().value}
    }))

    try:
        while True:
            await websocket.receive_text() # Hold the connection
    except WebSocketDisconnect:
        manager.disconnect(websocket)
        logger.info("🔌 API: Client Disconnected. Stopping all output.")
        # Kill speech on refresh/close
        if bus.loop:
            bus.emit("STOP_OUTPUT", {}, sender="api_gate")
