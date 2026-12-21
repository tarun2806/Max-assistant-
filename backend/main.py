import logging
import asyncio
import threading
import os
import sys

# Ensure backend root is in path
sys.path.append(os.path.join(os.getcwd(), 'backend'))

from core.orchestrator import Orchestrator
from api.http_server import app
from core.llm_orchestrator import LLMOrchestrator
from core.kernel_state import kernel_state, SystemState
import uvicorn

# Global Nervous System
orchestrator = Orchestrator()

def initialize_swarm():
    """
    Asynchronous swarm initialization.
    Runs in the background to prevent blocking the API gateway.
    """
    logger = logging.getLogger("SWARM_INIT")
    logger.info("📡 Swarm: Initiating background synchronization...")
    
    # BOOT PHASE 1: BOOTING - Kernel initialized, loading subsystems
    kernel_state.set_state(SystemState.BOOTING)
    
    try:
        # 0. Shared Engines
        brain = LLMOrchestrator()
        bus = orchestrator.bus
        readiness_tracker = set()
        
        # BOOT PHASE 2: CONNECTING - Establishing neural connections
        kernel_state.set_state(SystemState.CONNECTING)
        
        # 1. Initialize Core Infrastructure (Sequential - Critical Path)
        from core.intent_router import IntentRouter
        from core.planner_agent import PlannerAgent
        from core.execution_engine import ExecutionEngine
        
        IntentRouter(bus)
        PlannerAgent(bus, brain)
        ExecutionEngine(bus)
        logger.info("📡 Core Infrastructure: Online")
        
        # 2. Parallel Agent & Skill Initialization (Non-Blocking)
        from concurrent.futures import ThreadPoolExecutor
        
        def init_agent(name, factory_func):
            try:
                factory_func()
                logger.info(f"✨ Agent Online: {name}")
                readiness_tracker.add(name)
                # Emit discrete readiness for granular UI updates if needed
                bus.emit("AGENT_READY", {"agent": name}, sender="kernel")
            except Exception as e:
                logger.error(f"❌ Agent Failure [{name}]: {e}")

        # Imports must remain here or be globally available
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
        from core.workflow_engine import workflow_engine # Import global instance implementation
        
        critical_agents = {
            "cognition": lambda: CognitionAgent(bus, brain),
            "command": lambda: CommandAgent(bus),
            "memory": lambda: MemoryAgent(bus),
            "tts": lambda: TTSAgent(bus),
            "telemetry": lambda: TelemetryAgent(bus).start(),
            "vision": lambda: VisionAgent(bus),
            "diagnosis": lambda: SelfDiagnosisAgent(bus),
            "image_gen": lambda: ImageGenerationAgent(bus),
            "presentation": lambda: PresentationGenAgent(bus, brain),
            "ml_predictor": lambda: MLPredictorAgent(bus),
            "gui_orchestrator": lambda: GUIOrchestrator(bus),
            "skills_bundle": lambda: (
                AppSkill(bus), 
                FileSkill(bus), 
                BrowserSkill(bus),
                ScraperSkill(bus),
                OCRSkill(bus),
                CodeLabSkill(bus),
                GUISkill(bus),
                YouTubeSkill(bus)
            )
        }

        # Initialize critical swarm in parallel
        with ThreadPoolExecutor(max_workers=5) as executor:
            futures = [executor.submit(init_agent, name, func) for name, func in critical_agents.items()]
            for future in futures:
                future.result() # Wait for criticals to ensure stability before READY
        
        # 3. Initialize Workflow Engine
        workflow_engine.load_workflows()
        bus.emit("WORKFLOW_ENGINE_READY", {"count": len(workflow_engine.workflows)})
        
        # Store agents for clean shutdown if needed
        # (This is a simplified registry for this v4.2 implementation)
        app.state.telemetry = next((v for k,v in critical_agents.items() if k == "telemetry"), None)
        
        # 4. Boot Orchestrator
        orchestrator.start()
        
        # BOOT PHASE 3: READY - Critical Systems Online
        kernel_state.set_state(SystemState.READY)
        bus.emit("SYSTEM_BOOT", {"status": "online", "version": "v4.2"}, sender="kernel")
        logger.info("✨ MAX OS: Critical Systems Online. Neural fabric stabilized.")

        # 5. Lazy Load Heavy Modules (ListenerAgent / Whisper)
        def lazy_load_listener():
            try:
                from agents.listener_agent import ListenerAgent
                app.state.listener = ListenerAgent(bus)
                logger.info("🎙️ ListenerAgent (Whisper) Online (Lazy Loaded)")
            except Exception as e:
                logger.error(f"❌ ListenerAgent Lazy Load Failed: {e}")

        threading.Thread(target=lazy_load_listener, name="LazyLoader", daemon=True).start()
        
    except Exception as e:
        logger.critical(f"🛑 BOOT CRITICAL FAILURE: {e}")
        kernel_state.set_state(SystemState.ERROR)
        try:
            bus.emit("SYSTEM_ERROR", {"message": f"Boot failure: {str(e)}", "fatal": True}, sender="kernel")
        except: pass
        # In a production environment, we might sys.exit(1) here if it's truly unrecoverable
        # For now, we allow the API to stay up for diagnostics

from contextlib import asynccontextmanager
from fastapi import FastAPI

@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Global system lifecycle manager.
    Ensures background threads and neural loops shut down before Python exit.
    """
    # --- STARTUP ---
    import api.http_server
    try:
        api.http_server.server_loop = asyncio.get_running_loop()
    except RuntimeError:
        api.http_server.server_loop = asyncio.get_event_loop()
    
    # Launch swarm in background
    boot_thread = threading.Thread(target=initialize_swarm, name="SwarmBoot", daemon=True)
    boot_thread.start()
    
    yield
    
    # --- SHUTDOWN ---
    logger.warning("🛑 MAX OS: Shutdown sequence initiated...")
    
    # 1. Authoritative State Update
    try:
        kernel_state.set_state(SystemState.SHUTTING_DOWN)
    except: pass
    
    # 2. Stop Vision (Camera release etc)
    try:
        orchestrator.bus.emit("STOP_VISION", {}, sender="kernel")
    except: pass

    # 3. Stop Orchestrator & Bus (Critical)
    try:
        orchestrator.stop() # Signals bus to stop
        # Wait slightly for events to flush
        await asyncio.sleep(0.5)
        orchestrator.bus.stop()
    except Exception as e:
        logger.error(f"Error during bus shutdown: {e}")
    
    # 4. Final log flush
    logging.shutdown()
    print("👋 MAX OS: Kernel offline.")

app.router.lifespan_context = lifespan

if __name__ == "__main__":
    # Setup Logging
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )
    
    # Launch API Bridge immediately
    port = int(os.getenv("PORT", 8000))
    logger = logging.getLogger("MAIN")
    logger.info(f"🌐 MAX OS API Gateway launching on port {port}")
    
    # Start the bus basic loop before uvicorn (minimal block)
    orchestrator.bus.start() 
    if not orchestrator.bus.wait_for_loop():
        logger.error("❌ Neural Loop failed to stabilize. System may be unresponsive.")
    
    uvicorn.run(app, host="0.0.0.0", port=port)
