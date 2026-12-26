import asyncio
import logging
import os
import re
import threading
import time
from typing import Any, Dict, Optional

import cv2

from core.agent_bus import AgentBus
from core.config import DATA_DIR
from core.passive_vision import PassiveVisionController

logger = logging.getLogger("VISION_AGENT")

_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_-]")


class VisionAgent:
    """
    MAX OS Vision Agent (Visual Cortex).
    Camera capture is strictly opt-in (never auto-started on boot).
    Snapshot files are anchored under DATA_DIR/vision_cache with sanitized IDs.
    """

    def __init__(self, bus: AgentBus):
        self.bus = bus
        self._lock = threading.Lock()
        self.active = False
        self.interval = 1.0
        self.stream_task: Optional[asyncio.Future] = None
        self.model = None
        self.passive_ctrl = PassiveVisionController()
        self.cache_dir = DATA_DIR / "vision_cache"

        self.bus.subscribe("START_VISION", self.start_stream)
        self.bus.subscribe("STOP_VISION", self.stop_stream)
        self.bus.subscribe("VISION_SNAPSHOT_REQUEST", self.handle_snapshot)

    @staticmethod
    def _resource_policy() -> Dict[str, Any]:
        try:
            from core.llm_engine.model_manager import get_local_model_manager
            return get_local_model_manager().resource_policy() or {"allow_inference": True}
        except Exception:
            return {"allow_inference": True}

    def start_stream(self, payload: Dict[str, Any]):
        payload = payload or {}
        from core.permissions import PermissionAction, PermissionDecision, RiskLevel, permission_manager

        perm = permission_manager.check(
            PermissionAction(
                tool_id="vision_agent",
                action="camera_stream",
                risk_level=RiskLevel.MEDIUM,
                target="camera_0",
                session_id=str(payload.get("session_id") or ""),
            )
        )
        if perm.decision != PermissionDecision.ALLOW:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Camera stream denied by permission policy.",
                "error": "permission_denied",
                "request_id": payload.get("request_id"),
            })
            return

        policy = self._resource_policy()
        if not policy.get("allow_inference", True):
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": policy.get("reason") or "Camera stream paused due to thermal pressure.",
                "error": "thermal_paused",
                "request_id": payload.get("request_id"),
            })
            return

        # Atomic single camera owner lease shared with browser camera sessions
        from core.vision.engine import camera_ownership
        if not camera_ownership.acquire("native:vision_agent"):
            logger.warning("VisionAgent: Refusing native camera capture while another camera owner holds the lease.")
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Browser camera is already active; refusing duplicate camera capture.",
                "error": "camera_busy",
                "request_id": payload.get("request_id"),
            })
            return

        with self._lock:
            if self.active:
                return
            self.active = True
            if self.bus.loop and self.bus.loop.is_running():
                self.stream_task = asyncio.run_coroutine_threadsafe(self._stream_loop(), self.bus.loop)
            else:
                self.active = False
                camera_ownership.release("native:vision_agent")
        logger.info("VisionAgent: Explicit camera stream started.")

    async def _stream_loop(self):
        cap = await asyncio.to_thread(cv2.VideoCapture, 0)
        try:
            if not cap.isOpened():
                logger.warning("VisionAgent: Camera unavailable or permission denied.")
                with self._lock:
                    self.active = False
                return
            for _ in range(5):
                await asyncio.to_thread(cap.read)
            while self.active:
                try:
                    policy = self._resource_policy()
                    if not policy.get("allow_inference", True):
                        logger.warning("VisionAgent: Stopping camera stream due to thermal pressure.")
                        break
                    ret, frame = await asyncio.to_thread(cap.read)
                    if not ret:
                        await asyncio.sleep(1.0)
                        continue
                    if self.passive_ctrl.should_run_inference(frame) and self.model:
                        results = await asyncio.to_thread(self.model, frame, verbose=False)
                        detected = []
                        for r in results:
                            for box in r.boxes:
                                cls = int(box.cls[0])
                                name = self.model.names[cls]
                                conf = float(box.conf[0])
                                if conf > 0.5:
                                    detected.append({"object": name, "confidence": conf})
                        semantic_events = self.passive_ctrl.summarize_inference(detected)
                        if semantic_events:
                            self.bus.emit("VISION_EVENTS", {
                                "events": semantic_events,
                                "timestamp": time.time(),
                            })
                            summary_text = ", ".join(e["object"] for e in semantic_events)
                            self.bus.emit("VISION_SIGNAL", {
                                "summary": f"Observed: {summary_text}",
                                "timestamp": time.time(),
                            })
                    await asyncio.sleep(self.interval)
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    logger.error("Vision loop error: %s", type(exc).__name__)
                    await asyncio.sleep(5.0)
        finally:
            await asyncio.to_thread(cap.release)
            try:
                from core.vision.engine import camera_ownership
                camera_ownership.release("native:vision_agent")
            except Exception:
                pass
            with self._lock:
                self.active = False

    def stop_stream(self, payload: Optional[Dict[str, Any]] = None):
        with self._lock:
            self.active = False
            task = self.stream_task
            self.stream_task = None
        try:
            from core.vision.engine import camera_ownership
            camera_ownership.release("native:vision_agent")
        except Exception:
            pass
        if task is not None and not task.done():
            try:
                task.cancel()
            except Exception:
                pass
        logger.info("VisionAgent: Visual Cortex Deactivated.")

    def stop(self):
        """Lifecycle cleanup hook for ResourceRegistry."""
        self.stop_stream()

    def handle_snapshot(self, payload: Dict[str, Any]):
        """Captures an on-demand frame. Does NOT persist to disk unless persist=True is explicitly requested."""
        payload = payload or {}
        raw_id = str(payload.get("request_id") or f"snap_{int(time.time())}")
        safe_id = _SAFE_ID_RE.sub("_", raw_id)[:48] or "snapshot"
        persist = bool(payload.get("persist", False))

        from core.permissions import PermissionAction, PermissionDecision, RiskLevel, permission_manager

        perm = permission_manager.check(
            PermissionAction(
                tool_id="vision_agent",
                action="camera_snapshot",
                risk_level=RiskLevel.MEDIUM if persist else RiskLevel.READ_ONLY,
                target="camera_0",
                session_id=str(payload.get("session_id") or ""),
            )
        )
        if perm.decision != PermissionDecision.ALLOW:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Camera snapshot denied by permission policy.",
                "error": "permission_denied",
                "request_id": payload.get("request_id"),
            })
            return

        cap = cv2.VideoCapture(0)
        try:
            if not cap.isOpened():
                self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                    "text": "Camera is unavailable or permission was denied.",
                    "error": "camera_unavailable",
                    "request_id": payload.get("request_id"),
                })
                return
            ret, frame = cap.read()
        finally:
            cap.release()

        if ret:
            if not persist:
                ok_enc, buf = cv2.imencode(".jpg", frame)
                if ok_enc:
                    self.bus.emit("VISION_FRAME_AVAILABLE", {
                        "source": "camera_0",
                        "timestamp": time.time(),
                        "in_memory": True,
                        "byte_size": int(buf.nbytes),
                        "request_id": payload.get("request_id"),
                    })
                return
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            target = (self.cache_dir / f"snapshot_{safe_id}.jpg").resolve(strict=False)
            root = self.cache_dir.resolve(strict=False)
            if os.path.commonpath([str(target), str(root)]) != str(root):
                logger.warning("VisionAgent: blocked invalid snapshot path.")
                return
            cv2.imwrite(str(target), frame)
            self.bus.emit("VISION_FRAME_AVAILABLE", {
                "source": "camera_0",
                "timestamp": time.time(),
                "file_path": str(target),
                "request_id": payload.get("request_id"),
            })

    def heartbeat(self):
        self.bus.emit("AGENT_HEARTBEAT", {"agent": "vision_agent"})
