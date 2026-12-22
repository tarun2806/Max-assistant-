import asyncio
import re
import logging
from typing import Dict, Any, List
from .agent_bus import AgentBus
from .system_reflex import check_reflex
from core.llm_engine.local_brain import MaxBrain

logger = logging.getLogger("INTENT_ROUTER")

class IntentRouter:
    """
    MAX OS v4.0 Intent Router (Brainstem)
    Handles Tier-0 (Reflexes) and Layer 2 (Cognitive Routing).
    Consolidated to use the Tier-0 Reflex Engine for sub-10ms bypass.
    """
    def __init__(self, bus: AgentBus):
        self.bus = bus
        self.max_brain = MaxBrain()
        self.pending_requests = {} 
        
        # Core Intent Subscriptions
        self.bus.subscribe("PROCESS_INTENT", self.route)
        self.bus.subscribe("VOICE_TEXT", self.route)
        self.bus.subscribe("TEXT_INPUT", self.route)
        self.bus.subscribe("PARTIAL_TRANSCRIPT", self.handle_partial)

    def route(self, payload: Dict[str, Any]):
        """Thread-safe async wrapper for routing onto the bus event loop."""
        if self.bus.loop and self.bus.loop.is_running():
            asyncio.run_coroutine_threadsafe(self._async_route(payload), self.bus.loop)
        else:
            logger.warning("IntentRouter: Bus event loop unavailable; cannot route request.")

    async def _async_route(self, payload: Dict[str, Any]):
        raw_text = (payload.get("text") or "").strip()
        text = raw_text.lower()
        context = payload.get("context") or {}
        if not isinstance(context, dict):
            context = {}
        session_id = payload.get("session_id") or context.get("session_id")
        request_id = payload.get("request_id")

        if not raw_text:
            return

        logger.info("IntentRouter: Routing request (id=%s, length=%d).", request_id, len(raw_text))

        # Structured intent check (cancellation, clarification, unsupported, multi-step)
        from core.conversation_context import conversation_context
        from core.intent import IntentCategory, IntentClassifier

        session_history = conversation_context.get_context(session_id)
        structured = IntentClassifier().classify_sync(raw_text, context=session_history)

        if structured.category == IntentCategory.CANCELLATION:
            self.bus.emit("STOP_LISTENER", {"request_id": request_id})
            self.bus.emit("STOP_OUTPUT", {"request_id": request_id})
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Cancelled, Sir.",
                "request_id": request_id,
                "cancelled": True,
            })
            return

        if structured.needs_clarification and structured.clarification_prompt:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": structured.clarification_prompt,
                "request_id": request_id,
                "needs_clarification": True,
            })
            return

        if structured.category == IntentCategory.UNSUPPORTED:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "I cannot perform that request due to safety and security policy.",
                "request_id": request_id,
                "unsupported": True,
            })
            return

        if structured.requires_planning:
            self.bus.emit("PLAN_REQUEST", {
                "goal": raw_text,
                "session_id": session_id,
                "context": context,
                "request_id": request_id,
            })
            return

        # TIER-0: Deterministic reflexes (time, date, greetings, status)
        reflex = check_reflex(text)
        if reflex and reflex.response:
            conversation_context.append_turn(session_id, "user", raw_text)
            conversation_context.append_turn(session_id, "assistant", reflex.response)
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": reflex.response,
                "request_id": request_id,
                "fast": True,
            })
            return

        # TIER-1: Local heuristic command routing (only when unambiguous)
        intent = await self.max_brain.classify_intent(text)
        params = await self.max_brain.execute_command(intent, text)

        if intent == "GENERATE_IMAGE":
            self.bus.emit("GENERATE_IMAGE", {**params, "request_id": request_id})
            return

        if intent == "CREATE_PRESENTATION":
            self.bus.emit("GENERATE_PRESENTATION", {**params, "request_id": request_id})
            return

        if intent == "SYSTEM_DIAGNOSIS":
            self.bus.emit("DIAGNOSTIC_QUERY", {"request_id": request_id})
            return

        if intent == "OPEN_APP":
            self.bus.emit("OPEN_APP", {"app": params.get("app_name"), "request_id": request_id})
            return

        if intent == "CAMERA_CONTROL":
            if params.get("action") == "on":
                self.bus.emit("START_VISION", {"request_id": request_id})
            else:
                self.bus.emit("STOP_VISION", {"request_id": request_id})
            return

        # Vision capture cue
        if any(kw in text for kw in ["look at", "what do you see"]):
            self.bus.emit("VISION_CAPTURE_REQUEST", {"text": raw_text, "request_id": request_id})
            return

        # Authoritative reasoning path (propagates session_id and structured intent)
        self.bus.emit("REASONING_REQUEST", {
            "text": raw_text,
            "session_id": session_id,
            "context": context,
            "intent": {
                "name": structured.name,
                "category": structured.category.value,
                "confidence": structured.confidence,
                "requires_planning": structured.requires_planning,
            },
            "request_id": request_id,
        })

    def handle_partial(self, payload: Dict[str, Any]):
        """Special handling for streaming transcripts: Reflex Only."""
        text = payload.get("text", "").lower().strip()
        request_id = payload.get("request_id")
        
        reflex = check_reflex(text)
        if reflex:
             logger.info(f"⚡ Partial Reflex Hit: '{text}'")
             # Full execution or partial? For now, we only execute STOP on partials
             if reflex.action == "STOP_SPEECH":
                 self.bus.emit("STOP_LISTENER", {"request_id": request_id})
                 self.bus.emit("STOP_OUTPUT", {})
                 return

    def heartbeat(self):
        self.bus.emit("AGENT_HEARTBEAT", {"agent": "intent_router"})
