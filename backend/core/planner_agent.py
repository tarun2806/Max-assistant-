import json
import asyncio
import logging
from typing import Dict, Any
from core.agent_bus import AgentBus
from core.capabilities import capability_manager
from core.config import LLMMode, load_settings
from core.llm_orchestrator import LLMOrchestrator
from core.model_provider import OfflineModeError, ProviderUnavailableError

logger = logging.getLogger("PLANNER_AGENT")

class PlannerAgent:
    """
    MAX OS v4.5 Strategic Planner
    Universal Capability Discovery + DAG Generation
    """
    def __init__(self, bus: AgentBus, llm_client=None):
        self.bus = bus
        if llm_client is not None:
            self.llm = llm_client
        else:
            settings = load_settings(load_dotenv_file=True)
            self.llm = LLMOrchestrator(llm_mode=settings.llm_mode)
        
        # Subscribe to planning requests
        self.bus.subscribe("PLAN_REQUEST", self.handle_plan_request)
        self.bus.subscribe("REPLAN_REQUEST", self.handle_replan_request)
        
    def handle_plan_request(self, payload: Dict[str, Any]):
        goal = payload.get("goal")
        request_id = payload.get("request_id")
        
        logger.info(f"📡 Planner: Received PLAN_REQUEST for goal: {goal}")
        
        # Execute planning in async context
        if self.bus.loop:
            asyncio.run_coroutine_threadsafe(self._plan_neural(payload), self.bus.loop)
        else:
            logger.error("❌ Planner: Bus event loop not available.")
    
    async def _plan_neural(self, payload: Dict[str, Any]):
        goal = payload.get("goal")
        request_id = payload.get("request_id")
        
        # 🧩 TIER-0: CAPABILITY DISCOVERY
        import os
        manifest = capability_manager.get_manifest_prompt()
        os_context = f"""
        OS_ENVIRONMENT:
        - CURRENT_USER: {os.getenv('USER', 'System')}
        - HOME_DIR: {os.path.expanduser('~')}
        - DESKTOP_PATH: {os.path.expanduser('~/Desktop')}
        - DOCUMENTS_PATH: {os.path.expanduser('~/Documents')}
        """
        
        prompt = f"""
        TASK: Generate an OS execution DAG for: "{goal}"
        
        {os_context}
        {manifest}
        
        SYSTEM LIMITATIONS:
        - MAX can OPEN browsers but CANNOT scrape/extract web content
        - For web info → use cognition_agent.think (has LLM knowledge)
        
        STRICT RULES:
        1. CONSERVATIVE: Only tasks EXPLICITLY in goal
        2. Greetings/Farewells ("hi","bye") → ONLY cognition_agent.think
        3. NEVER create files unless goal says "create"/"write"/"save"
        4. NEVER open apps unless goal says "open"/"launch"/"start"
        
        OUTPUT FORMAT (JSON only):
        {{"tasks": {{"T1": {{"agent": "cognition_agent", "action": "think", "params": {{"text": "..."}}}}}}, "dependencies": {{}}}}
        
        EXAMPLES:
        - "bye" → {{"tasks": {{"T1": {{"agent": "cognition_agent", "action": "think", "params": {{"text": "bye"}}}}}}, "dependencies": {{}}}}
        - "search SpaceX, write to file.txt" → {{"tasks": {{
            "T1": {{"agent": "cognition_agent", "action": "think", "params": {{"text": "Generate SpaceX launch summary"}}}},
            "T2": {{"agent": "file_skill", "action": "create_file", "params": {{"path": "{os.path.expanduser('~/Desktop')}/file.txt", "content": "Content from T1"}}}}
          }}, "dependencies": {{"T2": ["T1"]}}}}
        """
        
        dag = await self._get_llm_dag(prompt, goal)
        self.bus.emit("PLAN_READY", {"dag": dag, "request_id": request_id})

    def handle_replan_request(self, payload: Dict[str, Any]):
        if self.bus.loop and self.bus.loop.is_running():
            asyncio.run_coroutine_threadsafe(self._replan_neural(payload), self.bus.loop)
        else:
            logger.error("Planner: Bus event loop not available for REPLAN_REQUEST.")

    async def _replan_neural(self, payload: Dict[str, Any]):
        plan_id = payload.get("plan_id")
        failed_task_id = payload.get("failed_task_id")
        error_context = payload.get("error", "Unknown failure")
        original_dag = payload.get("original_dag") or {}
        if not isinstance(original_dag, dict):
            original_dag = {}
        tasks = original_dag.get("tasks") if isinstance(original_dag.get("tasks"), dict) else {}
        completed_tasks = payload.get("completed_tasks", [])

        failed_task = tasks.get(failed_task_id, {}) if failed_task_id else {}
        
        import os
        os_context = f"""
        OS_ENVIRONMENT (CRITICAL):
        - HOME_DIR: {os.path.expanduser('~')}
        - DESKTOP_PATH: {os.path.expanduser('~/Desktop')}
        """

        prompt = f"""
        RECOVERY MODE: A task failed.
        FAILED TASK: {failed_task_id} ({failed_task.get('action')})
        ERROR: {error_context}
        GOAL: {original_dag.get('goal')}
        
        {os_context}
        
        COMPLETED (DO NOT REDO): {json.dumps(completed_tasks)}
        
        Generate SURGICAL RECOVERY DAG:
        1. Do NOT re-include completed tasks
        2. Fix the failed task approach
        3. Use EXACT paths like {os.path.expanduser('~/Desktop')}/file.txt
        
        OUTPUT: Raw JSON DAG only
        """
        
        recovery_dag = await self._get_llm_dag(prompt, f"Recovery for {plan_id}")
        
        self.bus.emit("PLAN_UPDATED", {
            "plan_id": plan_id,
            "dag": recovery_dag,
            "request_id": payload.get("request_id")
        })

    async def _get_llm_dag(self, prompt: str, goal: str) -> Dict:
        try:
            classification = await asyncio.wait_for(self.llm.generate(prompt), timeout=8.0)
            
            # Extract JSON
            import re
            json_match = re.search(r'\{.*\}', classification, re.DOTALL)
            if json_match:
                dag = json.loads(json_match.group())
                dag["goal"] = goal
                logger.info(f"✅ Planner: DAG generated with {len(dag.get('tasks', {}))} tasks.")
                return dag
        except (OfflineModeError, ProviderUnavailableError) as e:
            logger.info("Planner local LLM unavailable (%s); delegating to CognitionAgent.", type(e).__name__)
        except asyncio.TimeoutError:
            logger.error("Planner LLM Timeout (8s). Falling back.")
        except Exception as e:
            logger.error("Planner LLM Error: %s", type(e).__name__)
        
        # Fallback: Delegate to reasoning
        logger.warning(f"🛡️ Planner Fallback: Delegating to CognitionAgent for: {goal}")
        return {
            "goal": goal,
            "tasks": {"T1": {"agent": "cognition_agent", "action": "think", "params": {"text": goal}}},
            "dependencies": {}
        }

    def heartbeat(self):
        self.bus.emit("AGENT_HEARTBEAT", {"agent": "planner_agent"})
