import asyncio
import logging
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from typing import Any, Callable, Dict, List, Optional, Tuple

# Ensure backend root is in path (anchored to __file__, never cwd)
_BACKEND_PATH = os.path.dirname(os.path.abspath(__file__))
if _BACKEND_PATH not in sys.path:
    sys.path.append(_BACKEND_PATH)

import uvicorn
from fastapi import FastAPI

from api.http_server import app
from core.config import load_settings
from core.kernel_state import SystemState, kernel_state
from core.llm_orchestrator import LLMOrchestrator
from core.orchestrator import Orchestrator

# Global Nervous System
logger = logging.getLogger("MAIN")
orchestrator = Orchestrator()


class ResourceRegistry:
    """Tracks successfully initialized startup resources for deterministic LIFO cleanup."""

    def __init__(self):
        self._lock = threading.Lock()
        self._entries: List[Tuple[str, Any, Optional[Callable[[], Any]], str]] = []
        self._names = set()

    def register(
        self,
        name: str,
        instance: Any,
        cleanup: Optional[Callable[[], Any]] = None,
        owner: str = "kernel",
    ) -> bool:
        """Registers a resource once. If cleanup is omitted, detects stop/close/cleanup."""
        if cleanup is None:
            for method in ("stop", "close", "cleanup"):
                fn = getattr(instance, method, None)
                if callable(fn):
                    cleanup = fn
                    break
        with self._lock:
            if name in self._names:
                return False
            self._names.add(name)
            self._entries.append((name, instance, cleanup, owner))
        return True

    def has(self, name: str) -> bool:
        with self._lock:
            return name in self._names

    def names(self) -> List[str]:
        with self._lock:
            return [name for name, _, _, _ in self._entries]

    def cleanup_all(self, logger: Optional[logging.Logger] = None) -> List[Tuple[str, str]]:
        """
        Cleans up all registered resources once in reverse registration order.
        Each cleanup is attempted even if another raises. Returns [(name, error)].
        """
        log = logger or logging.getLogger("SWARM_INIT")
        with self._lock:
            entries = list(reversed(self._entries))
            self._entries.clear()
            self._names.clear()

        errors: List[Tuple[str, str]] = []
        for name, _, cleanup, owner in entries:
            if cleanup is None:
                continue
            try:
                cleanup()
            except Exception as exc:
                err_msg = f"{type(exc).__name__}: {exc}"
                log.error("Cleanup failure for resource '%s' (owner=%s): %s", name, owner, err_msg)
                errors.append((name, err_msg))
        return errors


class LifecycleController:
    """Owns SwarmBoot and LazyLoader threads and enforces idempotent shutdown."""

    def __init__(self):
        self._lock = threading.Lock()
        self.shutdown_event = threading.Event()
        self.registry = ResourceRegistry()
        self.boot_thread: Optional[threading.Thread] = None
        self.lazy_thread: Optional[threading.Thread] = None
        self._shutting_down = False
        self._shutdown_done = False

    def reset(self) -> None:
        """Resets lifecycle state for clean restart/testing."""
        with self._lock:
            self.shutdown_event.clear()
            self.registry = ResourceRegistry()
            self.boot_thread = None
            self.lazy_thread = None
            self._shutting_down = False
            self._shutdown_done = False

    def is_shutting_down(self) -> bool:
        return self.shutdown_event.is_set()

    def start_boot(self, target: Callable[[], Any]) -> Optional[threading.Thread]:
        """Starts SwarmBoot thread once; refuses if shutting down or already running."""
        with self._lock:
            if self.shutdown_event.is_set():
                return None
            if self.boot_thread is not None and self.boot_thread.is_alive():
                return self.boot_thread
            t = threading.Thread(target=target, name="SwarmBoot", daemon=True)
            self.boot_thread = t
            t.start()
            return t

    def start_lazy_loader(self, target: Callable[[], Any]) -> Optional[threading.Thread]:
        """Starts LazyLoader thread once; refuses if shutting down or already running."""
        with self._lock:
            if self.shutdown_event.is_set():
                return None
            if self.lazy_thread is not None and self.lazy_thread.is_alive():
                return self.lazy_thread
            t = threading.Thread(target=target, name="LazyLoader", daemon=True)
            self.lazy_thread = t
            t.start()
            return t

    def wait_threads(self, timeout: float = 5.0) -> List[str]:
        """Joins managed boot/lazy threads with bounded timeout. Returns still-alive names."""
        with self._lock:
            threads = [
                (name, t)
                for name, t in (("SwarmBoot", self.boot_thread), ("LazyLoader", self.lazy_thread))
                if t is not None and t is not threading.current_thread()
            ]
        alive: List[str] = []
        for name, t in threads:
            t.join(timeout=timeout)
            if t.is_alive():
                alive.append(name)
        return alive

    def shutdown_sync(
        self,
        target_app: Any,
        orch: Any,
        state_mgr: Any = kernel_state,
        thread_timeout: float = 5.0,
    ) -> List[Tuple[str, str]]:
        """
        Ordered, idempotent shutdown:
        1. Signal shutdown (blocks new boot/lazy work)
        2. Set SHUTTING_DOWN state
        3. Join SwarmBoot and LazyLoader within timeout
        4. Clean up registered resources in reverse order
        5. Emit STOP_VISION
        6. Stop Orchestrator
        7. Stop AgentBus
        """
        log = logging.getLogger("MAIN")
        with self._lock:
            if self._shutdown_done:
                return []
            self._shutting_down = True
            self.shutdown_event.set()

        errors: List[Tuple[str, str]] = []

        try:
            state_mgr.set_state(SystemState.SHUTTING_DOWN)
        except Exception as exc:
            errors.append(("kernel_state", str(exc)))

        alive = self.wait_threads(timeout=thread_timeout)
        if alive:
            msg = f"Threads still alive after shutdown timeout: {alive}"
            log.warning(msg)
            errors.append(("threads", msg))

        # Clean up owned resources (telemetry, skills, late-registered items)
        errors.extend(self.registry.cleanup_all(logger=log))
        if hasattr(target_app, "state"):
            target_app.state.telemetry = None

        try:
            from core.system_intel import get_system_intelligence
            get_system_intelligence().stop(timeout=2.0)
        except Exception as exc:
            log.error("Error stopping SystemIntelligence during shutdown: %s", exc)
            errors.append(("system_intel", str(exc)))

        try:
            from core.proactive import get_proactive_engine
            get_proactive_engine().stop(timeout=2.0)
        except Exception as exc:
            log.error("Error stopping ProactiveInsightEngine during shutdown: %s", exc)
            errors.append(("proactive", str(exc)))

        try:
            orch.bus.emit("STOP_VISION", {}, sender="kernel")
        except Exception as exc:
            log.error("Error emitting STOP_VISION during shutdown: %s", exc)
            errors.append(("stop_vision", str(exc)))

        try:
            orch.stop()
        except Exception as exc:
            log.error("Error stopping Orchestrator during shutdown: %s", exc)
            errors.append(("orchestrator", str(exc)))

        try:
            orch.bus.stop()
        except Exception as exc:
            log.error("Error stopping AgentBus during shutdown: %s", exc)
            errors.append(("agent_bus", str(exc)))

        with self._lock:
            self._shutdown_done = True

        return errors


lifecycle = LifecycleController()


def init_skill_bundle(
    factories: List[Tuple[str, Callable[[], Any]]],
    registry: Optional[ResourceRegistry] = None,
) -> List[Tuple[str, Any]]:
    """
    Constructs skills sequentially; if any fails partway through, cleans up
    previously constructed skills in reverse order before re-raising.
    """
    constructed: List[Tuple[str, Any]] = []
    local_registry = ResourceRegistry()
    try:
        for skill_name, factory in factories:
            instance = factory()
            constructed.append((skill_name, instance))
            local_registry.register(f"skill:{skill_name}", instance, owner="skills_bundle")
            if registry is not None:
                registry.register(f"skill:{skill_name}", instance, owner="skills_bundle")
        return constructed
    except Exception:
        # Clean up already constructed skills inside this bundle
        if registry is None:
            local_registry.cleanup_all()
        else:
            # Clean up only this bundle's items that were registered
            for skill_name, instance in reversed(constructed):
                for method in ("stop", "close", "cleanup"):
                    fn = getattr(instance, method, None)
                    if callable(fn):
                        try:
                            fn()
                        except Exception as exc:
                            logging.getLogger("SWARM_INIT").error(
                                "Bundle cleanup failed for '%s': %s", skill_name, exc
                            )
                        break
        raise


def finalize_boot_state(
    failed_required,
    failed_optional,
    instances,
    bus,
    state_mgr=kernel_state,
    registry: Optional[ResourceRegistry] = None,
):
    """
    Deterministically computes and applies boot state.
    Cleans up already-started resources if a required agent fails.
    """
    log = logging.getLogger("SWARM_INIT")
    if failed_required:
        log.critical("Boot failed for required agents: %s", failed_required)
        if registry is not None:
            registry.cleanup_all(logger=log)
        else:
            telemetry = instances.get("telemetry")
            if telemetry is not None and hasattr(telemetry, "stop"):
                try:
                    telemetry.stop()
                except Exception as exc:
                    log.warning("Cleanup error stopping telemetry after boot failure: %s", exc)
        state_mgr.set_state(SystemState.ERROR)
        bus.emit(
            "SYSTEM_ERROR",
            {"message": f"Required agent failures: {[n for n, _ in failed_required]}", "fatal": True},
            sender="kernel",
        )
        return SystemState.ERROR

    if failed_optional:
        log.warning("MAX OS started in DEGRADED mode; optional failures: %s", [n for n, _ in failed_optional])
        state_mgr.set_state(SystemState.DEGRADED)
        bus.emit("SYSTEM_BOOT", {"status": "degraded", "version": "v4.2"}, sender="kernel")
        return SystemState.DEGRADED

    state_mgr.set_state(SystemState.READY)
    bus.emit("SYSTEM_BOOT", {"status": "online", "version": "v4.2"}, sender="kernel")
    log.info("✨ MAX OS: Critical Systems Online. Neural fabric stabilized.")
    return SystemState.READY


def initialize_swarm():
    """
    Asynchronous swarm initialization with explicit resource ownership.
    Checks shutdown_event so late completions clean up instead of registering.
    """
    log = logging.getLogger("SWARM_INIT")
    log.info("📡 Swarm: Initiating background synchronization...")

    if lifecycle.is_shutting_down():
        log.info("Swarm boot skipped: shutdown already requested.")
        return

    kernel_state.set_state(SystemState.BOOTING)

    try:
        brain = LLMOrchestrator()
        bus = orchestrator.bus
        readiness_tracker = set()

        kernel_state.set_state(SystemState.CONNECTING)

        from core.intent_router import IntentRouter

        IntentRouter(bus)
        if os.getenv("MAX_ENABLE_LEGACY_PLANNER") == "1":
            from core.planner_agent import PlannerAgent
            from core.execution_engine import ExecutionEngine

            PlannerAgent(bus, brain)
            ExecutionEngine(bus)
            log.warning("Legacy PlannerAgent/ExecutionEngine enabled via MAX_ENABLE_LEGACY_PLANNER=1.")
        else:
            log.info("Legacy PlannerAgent/ExecutionEngine disabled (AutonomousTaskEngine is authoritative).")
        log.info("Core Infrastructure: Online")

        def init_agent(name, factory_func):
            try:
                instance = factory_func()
                # If shutdown began while initializing, clean up immediately
                if lifecycle.is_shutting_down():
                    for method in ("stop", "close", "cleanup"):
                        fn = getattr(instance, method, None)
                        if callable(fn):
                            try:
                                fn()
                            except Exception:
                                pass
                            break
                    return name, None, "cancelled_by_shutdown"
                lifecycle.registry.register(name, instance, owner="swarm")
                log.info("✨ Agent Online: %s", name)
                readiness_tracker.add(name)
                bus.emit("AGENT_READY", {"agent": name}, sender="kernel")
                return name, instance, None
            except Exception as e:
                log.error("❌ Agent Failure [%s]: %s", name, e)
                return name, None, str(e)

        from agents.cognition_agent import CognitionAgent
        from agents.command_agent import CommandAgent
        from agents.memory_agent import MemoryAgent
        from agents.tts_agent import TTSAgent
        from agents.telemetry_agent import TelemetryAgent
        from agents.vision_agent import VisionAgent
        from agents.self_diagnosis_agent import SelfDiagnosisAgent
        from agents.gui_orchestrator import GUIOrchestrator
        from agents.image_generation_agent import ImageGenerationAgent
        from agents.presentation_agent import PresentationGenAgent
        from agents.ml_agent import MLPredictorAgent
        from skills.app_skill import AppSkill
        from skills.file_skill import FileSkill
        from skills.browser_skill import BrowserSkill
        from skills.scraper_skill import ScraperSkill
        from skills.ocr_skill import OCRSkill
        from skills.code_lab_skill import CodeLabSkill
        from skills.gui_skill import GUISkill
        from skills.youtube_skill import YouTubeSkill
        from core.workflow_engine import workflow_engine
        from core.tasks import get_task_engine

        critical_agents = {
            "cognition": lambda: CognitionAgent(bus, brain),
            "command": lambda: CommandAgent(bus),
            "memory": lambda: MemoryAgent(bus),
            "tts": lambda: TTSAgent(bus, task_engine=get_task_engine()),
            "telemetry": lambda: TelemetryAgent(bus).start(),
            "vision": lambda: VisionAgent(bus),
            "diagnosis": lambda: SelfDiagnosisAgent(bus),
            "image_gen": lambda: ImageGenerationAgent(bus),
            "presentation": lambda: PresentationGenAgent(bus, brain),
            "ml_predictor": lambda: MLPredictorAgent(bus),
            "skills_bundle": lambda: init_skill_bundle(
                [
                    ("app_skill", lambda: AppSkill(bus)),
                    ("file_skill", lambda: FileSkill(bus)),
                    ("browser_skill", lambda: BrowserSkill(bus)),
                    ("scraper_skill", lambda: ScraperSkill(bus)),
                    ("ocr_skill", lambda: OCRSkill(bus)),
                    ("code_lab_skill", lambda: CodeLabSkill(bus)),
                    ("gui_skill", lambda: GUISkill(bus)),
                    ("youtube_skill", lambda: YouTubeSkill(bus)),
                ],
                registry=lifecycle.registry,
            ),
        }

        if os.getenv("MAX_ENABLE_LEGACY_GUI_ORCHESTRATOR") == "1":
            critical_agents["gui_orchestrator"] = lambda: GUIOrchestrator(bus)
            log.warning("Legacy GUIOrchestrator enabled via MAX_ENABLE_LEGACY_GUI_ORCHESTRATOR=1.")
        else:
            log.info("Legacy GUIOrchestrator disabled (NativeAX/AutonomousTaskEngine is authoritative).")

        required_agents = {"cognition", "command", "memory", "tts"}
        failed_required = []
        failed_optional = []
        instances = {}

        with ThreadPoolExecutor(max_workers=5) as executor:
            futures = [executor.submit(init_agent, name, func) for name, func in critical_agents.items()]
            for future in futures:
                name, instance, err = future.result()
                if err is not None:
                    if name in required_agents:
                        failed_required.append((name, err))
                    else:
                        failed_optional.append((name, err))
                else:
                    instances[name] = instance

        if lifecycle.is_shutting_down():
            lifecycle.registry.cleanup_all(logger=log)
            app.state.telemetry = None
            return

        workflow_engine.load_workflows()
        bus.emit("WORKFLOW_ENGINE_READY", {"count": len(workflow_engine.workflows)})

        # 4. Boot Orchestrator
        app.state.telemetry = instances.get("telemetry")
        from core.voice.session import VoiceSessionController
        voice_session = VoiceSessionController(bus)
        app.state.voice_session = voice_session
        app.state.resource_registry = lifecycle.registry
        lifecycle.registry.register("voice_session", voice_session, owner="swarm")
        orchestrator.start()

        final_state = finalize_boot_state(
            failed_required,
            failed_optional,
            instances,
            bus,
            kernel_state,
            registry=lifecycle.registry,
        )
        if final_state == SystemState.ERROR:
            app.state.telemetry = None
            return

        def lazy_load_listener():
            if lifecycle.is_shutting_down():
                return
            try:
                from agents.listener_agent import ListenerAgent
                listener = ListenerAgent(bus)
                if lifecycle.is_shutting_down():
                    for method in ("stop", "close", "cleanup"):
                        fn = getattr(listener, method, None)
                        if callable(fn):
                            fn()
                            break
                    return
                app.state.listener = listener
                lifecycle.registry.register("listener", listener, owner="lazy_loader")
                log.info("🎙️ ListenerAgent (Whisper) Online (Lazy Loaded)")
            except Exception as e:
                log.error("❌ ListenerAgent Lazy Load Failed: %s", e)

        lifecycle.start_lazy_loader(lazy_load_listener)

    except Exception as e:
        log.critical("🛑 BOOT CRITICAL FAILURE: %s", e)
        lifecycle.registry.cleanup_all(logger=log)
        app.state.telemetry = None
        kernel_state.set_state(SystemState.ERROR)
        try:
            orchestrator.bus.emit(
                "SYSTEM_ERROR",
                {"message": f"Boot failure: {str(e)}", "fatal": True},
                sender="kernel",
            )
        except Exception:
            pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Global system lifecycle manager with non-blocking ordered shutdown."""
    import api.http_server

    try:
        api.http_server.server_loop = asyncio.get_running_loop()
    except RuntimeError:
        api.http_server.server_loop = asyncio.get_event_loop()

    lifecycle.reset()

    def _unload_local_llm():
        try:
            from core.llm_engine.model_manager import get_local_model_manager
            get_local_model_manager().unload()
        except Exception:
            pass

    def _cleanup_screen_recorder():
        try:
            from core.vision.engine import get_screen_recorder
            get_screen_recorder().cleanup()
        except Exception:
            pass

    def _clear_ocr_caches():
        try:
            from core.vision.engine import clear_all_ocr_caches
            clear_all_ocr_caches()
        except Exception:
            pass

    def _unload_local_vlm():
        try:
            from core.vision.engine import camera_ownership, local_vision_provider, temporal_frame_buffer, visual_session_memory
            local_vision_provider.unload()
            visual_session_memory.clear_all()
            temporal_frame_buffer.clear_all()
            camera_ownership.force_release()
        except Exception:
            pass

    def _cleanup_new_voice_temps():
        try:
            from api.http_server import cleanup_stale_voice_temp_files
            cleanup_stale_voice_temp_files()
        except Exception:
            pass

    def _cleanup_managed_browser():
        try:
            from core.control.browser_manager import shutdown_shared_browser_manager
            shutdown_shared_browser_manager()
        except Exception:
            pass

    lifecycle.registry.register("local_model_manager", object(), cleanup=_unload_local_llm, owner="kernel")
    lifecycle.registry.register("local_vision_provider", object(), cleanup=_unload_local_vlm, owner="kernel")
    lifecycle.registry.register("screen_recorder", object(), cleanup=_cleanup_screen_recorder, owner="kernel")
    lifecycle.registry.register("vision_ocr_cache", object(), cleanup=_clear_ocr_caches, owner="kernel")
    lifecycle.registry.register("voice_temp_cleanup", object(), cleanup=_cleanup_new_voice_temps, owner="kernel")
    lifecycle.registry.register("managed_chrome_browser", object(), cleanup=_cleanup_managed_browser, owner="kernel")
    lifecycle.start_boot(initialize_swarm)

    yield

    logger.warning("🛑 MAX OS: Shutdown sequence initiated...")
    await asyncio.to_thread(lifecycle.shutdown_sync, app, orchestrator, kernel_state, 5.0)
    logging.shutdown()
    print("👋 MAX OS: Kernel offline.")


app.router.lifespan_context = lifespan

class _TicketQueryRedactionFilter(logging.Filter):
    """Strips sensitive query parameters (e.g., WS ticket=...) from access logs."""

    _TICKET_RE = __import__("re").compile(r"([?&]ticket=)[^&\s\"']+")

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if isinstance(record.msg, str) and "ticket=" in record.msg:
                record.msg = self._TICKET_RE.sub(r"\1<REDACTED>", record.msg)
            if record.args:
                if isinstance(record.args, tuple):
                    record.args = tuple(
                        self._TICKET_RE.sub(r"\1<REDACTED>", a) if isinstance(a, str) and "ticket=" in a else a
                        for a in record.args
                    )
                elif isinstance(record.args, dict):
                    record.args = {
                        k: (self._TICKET_RE.sub(r"\1<REDACTED>", v) if isinstance(v, str) and "ticket=" in v else v)
                        for k, v in record.args.items()
                    }
        except Exception:
            # Fail closed: never allow an unredacted ticket to leak on unexpected record shapes.
            return False
        return True


def install_ws_ticket_log_redaction() -> _TicketQueryRedactionFilter:
    flt = _TicketQueryRedactionFilter()
    for logger_name in ("uvicorn.access", "uvicorn.error"):
        uv_logger = logging.getLogger(logger_name)
        if not any(isinstance(f, _TicketQueryRedactionFilter) for f in uv_logger.filters):
            uv_logger.addFilter(flt)
    return flt


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )
    install_ws_ticket_log_redaction()

    settings = load_settings()
    settings.validate(require_auth=True)

    logger.info(
        "MAX OS API Gateway launching on %s:%s (%s)",
        settings.host,
        settings.port,
        settings.environment.value,
    )

    orchestrator.bus.start()
    if not orchestrator.bus.wait_for_loop():
        logger.error("❌ Neural Loop failed to stabilize. System may be unresponsive.")

    uvicorn.run(app, host=settings.host, port=settings.port)
