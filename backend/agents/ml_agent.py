import logging
import asyncio
from typing import Dict, Any
from core.agent_bus import AgentBus
from core.predictor import SystemPredictor
from core.capabilities import capability_manager

logger = logging.getLogger("ML_AGENT")

class MLPredictorAgent:
    """
    MAX OS ML Agent
    Wraps the SystemPredictor to provide predictive intelligence service.
    """
    def __init__(self, bus: AgentBus):
        self.bus = bus
        self.predictor = SystemPredictor()
        
        # 1. Listen for patterns
        self.bus.subscribe("PROCESS_INTENT", self.handle_intent)
        self.bus.subscribe("TASK_COMPLETED", self.handle_task_complete)
        self.bus.subscribe("GET_PREDICTION", self.handle_prediction_request)
        self.bus.subscribe("DISABLE_ANALYTICS", self.handle_opt_out)
        
        # 2. Expose Prediction Capability
        capability_manager.register(
            skill_id="get_system_prediction",
            description="Get the predicted next user action based on history.",
            parameters={},
            internal_event="GET_PREDICTION"
        )
        
        # 3. Opt-out command
        capability_manager.register(
            skill_id="disable_analytics",
            description="Disable data collection and predictions.",
            parameters={},
            internal_event="DISABLE_ANALYTICS"
        )
        
        logger.info("🔮 MLPredictorAgent: Online.")

    async def handle_intent(self, payload: Dict[str, Any]):
        """Capture User Intent (if mapped)."""
        intent = payload.get("intent")
        if intent and intent != "GENERAL_REASONING":
            self.predictor.record_interaction(intent)

    async def handle_task_complete(self, payload: Dict[str, Any]):
        """Capture completed tasks."""
        # Maybe capture successful tasks as reinforcement
        pass

    async def handle_prediction_request(self, params: Dict[str, Any]):
        pred = self.predictor.predict_next()
        if pred:
            return f"Based on historical patterns, the user might want to: {pred}"
        return "Not enough data to predict action."

    async def handle_opt_out(self, params: Dict[str, Any]):
        self.predictor.opt_out()
        return "Analytics disabled. No further data will be collected."

    def heartbeat(self):
        pass
