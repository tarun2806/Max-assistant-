import os
import yaml
import logging
import asyncio
from typing import Dict, Any, List, Optional
from core.agent_bus import bus_instance as bus
from core.capabilities import capability_manager
from core.config import BACKEND_DIR

logger = logging.getLogger("WORKFLOW_ENGINE")

class WorkflowEngine:
    """
    MAX OS Workflow Engine
    Executes declarative YAML workflows by orchestrating existing skills.
    """
    def __init__(self, workflow_dir: str = str(BACKEND_DIR / "workflows")):
        self.workflow_dir = workflow_dir
        self.workflows: Dict[str, Dict[str, Any]] = {}
        self._running_tasks = {}
        
        # Register Capability for Cognition Agent
        capability_manager.register(
            skill_id="run_workflow",
            description="Execute a predefined multi-step workflow by its ID.",
            parameters={"workflow_id": "The ID of the workflow"},
            internal_event="RUN_WORKFLOW"
        )
        
        # Subscribe to run requests
        bus.subscribe("RUN_WORKFLOW", self.handle_bus_event)

    async def handle_capability_call(self, params: Dict[str, Any]):
        """Handler for direct capability invocation."""
        workflow_id = params.get("workflow_id")
        if workflow_id:
            logger.info(f"🦾 Capability invoked: run_workflow({workflow_id})")
            # We must run this async without awaiting if called from a sync context, 
            # but capabilities are usually awaited by agents.
            # Assuming handle_capability_call is awaited.
            await self.execute_workflow(workflow_id)
            return f"Workflow '{workflow_id}' started."
        return "Error: workflow_id missing."

    async def handle_bus_event(self, payload: Dict[str, Any]):
        """Handler for bus events."""
        workflow_id = payload.get("id") or payload.get("workflow_id")
        if workflow_id:
            await self.execute_workflow(workflow_id)

    def load_workflows(self):
        """Scans the workflow directory and loads valid YAML files."""
        if not os.path.exists(self.workflow_dir):
            os.makedirs(self.workflow_dir)
            
        loaded_count = 0
        for filename in os.listdir(self.workflow_dir):
            if filename.endswith(".yaml") or filename.endswith(".yml"):
                path = os.path.join(self.workflow_dir, filename)
                try:
                    with open(path, 'r') as f:
                        data = yaml.safe_load(f)
                        if "name" in data and "steps" in data:
                            # Normalize ID
                            workflow_id = filename.replace(".yaml", "").replace(".yml", "")
                            self.workflows[workflow_id] = data
                            loaded_count += 1
                except Exception as e:
                    logger.error(f"❌ Failed to load workflow {filename}: {e}")
        
        logger.info(f"📜 WorkflowEngine: Loaded {loaded_count} workflows.")

    async def execute_workflow(self, workflow_id: str, context: Optional[Dict] = None):
        """Executes a workflow step-by-step."""
        if workflow_id not in self.workflows:
            logger.warning(f"⚠️ Workflow '{workflow_id}' not found.")
            return

        workflow = self.workflows[workflow_id]
        logger.info(f"▶️ Starting Workflow: {workflow['name']}")
        
        # Emit Start Event
        bus.emit("WORKFLOW_STARTED", {"id": workflow_id, "name": workflow['name']})

        for step in workflow['steps']:
            step_name = step.get('name', 'Unnamed Step')
            action = step.get('action')
            params = step.get('params', {})
            
            # Merge context into params if needed (simple string replacement could go here)
            
            logger.info(f"  👉 Step: {step_name} [{action}]")
            
            try:
                from core.permissions import PermissionAction, PermissionDecision, RiskLevel, permission_manager

                # Map actions to Bus Events using standardized producer/consumer payloads
                if action == "open_app":
                    app_target = str(params.get("app_name") or params.get("app") or "").strip()
                    perm = permission_manager.check(
                        PermissionAction(
                            tool_id="workflow_engine",
                            action="open_app",
                            risk_level=RiskLevel.LOW,
                            target=app_target,
                        )
                    )
                    if perm.decision != PermissionDecision.ALLOW:
                        logger.warning("Workflow step '%s' blocked by permission policy: %s", step_name, perm.reason)
                        bus.emit("WORKFLOW_ERROR", {"id": workflow_id, "error": perm.reason})
                        return
                    bus.emit("OPEN_APP", {"app": params.get("app_name") or params.get("app")})

                elif action == "tts_speak":
                    bus.emit("AGENT_RESPONSE_COMPLETE", {
                        "text": params.get("text"),
                        "sender": "workflow_engine"
                    })

                elif action == "search_web":
                    query_target = str(params.get("query") or "").strip()
                    perm = permission_manager.check(
                        PermissionAction(
                            tool_id="workflow_engine",
                            action="search_web",
                            risk_level=RiskLevel.READ_ONLY,
                            target=query_target,
                        )
                    )
                    if perm.decision != PermissionDecision.ALLOW:
                        logger.warning("Workflow step '%s' blocked by permission policy: %s", step_name, perm.reason)
                        bus.emit("WORKFLOW_ERROR", {"id": workflow_id, "error": perm.reason})
                        return
                    bus.emit("EXECUTE_COMMAND_AGENT", {
                        "action": "search_web",
                        "params": {"query": params.get("query")},
                    })
                    
                elif action == "delay":
                    await asyncio.sleep(params.get("seconds", 1))

                # Wait a bit between steps to prevent race conditions
                await asyncio.sleep(0.5)

            except Exception as e:
                logger.error(f"❌ Step Failed: {step_name} - {e}")
                bus.emit("WORKFLOW_ERROR", {"id": workflow_id, "error": str(e)})
                return

        logger.info(f"✅ Workflow Complete: {workflow['name']}")
        bus.emit("WORKFLOW_COMPLETED", {"id": workflow_id})

    def get_registered_workflows(self) -> List[Dict[str, Any]]:
        """Returns list of workflows for the Planner/Cognition agent."""
        return [
            {
                "id": k, 
                "name": v["name"], 
                "description": v.get("description", ""),
                "keywords": v.get("trigger", {}).get("keywords", [])
            }
            for k, v in self.workflows.items()
        ]

# Create Global Instance
workflow_engine = WorkflowEngine()
