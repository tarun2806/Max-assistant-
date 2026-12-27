import asyncio
from collections import OrderedDict
import re
import logging
import time
from typing import Dict, Any, List, Optional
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
        self._pending_message_target: Dict[str, Dict[str, Any]] = {}
        self._active_chat: Dict[str, Dict[str, Any]] = {}
        self._seen_request_ids: OrderedDict[str, float] = OrderedDict()
        self._max_seen_requests = 256
        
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

        # Duplicate execution guard: drop repeated non-empty request_id
        if request_id:
            rid = str(request_id)
            if rid in self._seen_request_ids:
                logger.info("IntentRouter: Dropping duplicate request_id=%s.", rid)
                return
            self._seen_request_ids[rid] = time.time()
            while len(self._seen_request_ids) > self._max_seen_requests:
                self._seen_request_ids.popitem(last=False)

        logger.info("IntentRouter: Routing request (id=%s, length=%d).", request_id, len(raw_text))

        # Structured intent check (cancellation, clarification, unsupported, multi-step)
        from core.conversation_context import conversation_context
        from core.intent import IntentCategory, IntentClassifier
        from core.voice.session import (
            consume_voice_provenance_marker,
            format_task_speech_summary,
            is_ambiguous_confirmation,
            is_untrusted_voice_source,
            parse_voice_confirmation,
            resolve_voice_confirmation,
        )

        source = str(payload.get("source") or "").strip().lower()
        valid_sid: Optional[str] = session_id.strip() if conversation_context.is_valid_session_id(session_id) else None
        session_history = conversation_context.get_context(valid_sid)
        structured = IntentClassifier().classify_sync(raw_text, context=session_history)

        # Session-scoped voice confirmation/rejection for an active awaiting_approval task.
        # Requires allowlisted source='voice' AND single-use process-local HMAC provenance marker.
        if (
            valid_sid is not None
            and not is_untrusted_voice_source(source)
            and (parse_voice_confirmation(raw_text) is not None or is_ambiguous_confirmation(raw_text))
            and consume_voice_provenance_marker(payload.get("_voice_provenance"), valid_sid, str(request_id or ""))
        ):
            try:
                from core.tasks import get_task_engine
                engine = get_task_engine()
                recent = engine.list_tasks(session_id=valid_sid, limit=10)
                awaiting_list = [t for t in recent if t.get("status") == "awaiting_approval"]
            except Exception:
                engine = None
                awaiting_list = []

            if engine is not None and len(awaiting_list) > 1:
                self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                    "text": "There are multiple actions awaiting approval. Please confirm the specific task in the interface.",
                    "task_status": "awaiting_approval",
                    "needs_clarification": True,
                    "request_id": request_id,
                })
                return

            awaiting = awaiting_list[0] if len(awaiting_list) == 1 else None
            if engine is not None and awaiting is not None:
                task_id = awaiting.get("task_id", "")
                pending_tok = engine.get_pending_approval_token(task_id, session_id=valid_sid)
                decision, msg = resolve_voice_confirmation(
                    raw_text,
                    pending_tok,
                    permission_mgr=engine.permissions,
                    session_id=valid_sid,
                )
                if decision == "confirmed" and pending_tok:
                    resumed = engine.approve_step(task_id, pending_tok, session_id=valid_sid)
                    gen = engine.get_task_generation(resumed.task_id, session_id=valid_sid)
                    engine.publish_if_current(
                        resumed.task_id,
                        session_id=valid_sid,
                        generation=gen,
                        publish=lambda: self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                            "text": format_task_speech_summary(resumed),
                            "task_id": resumed.task_id,
                            "task_status": resumed.status.value,
                            "task_session_id": valid_sid,
                            "task_generation": gen,
                            "request_id": request_id,
                        }),
                    )
                    return
                if decision == "cancelled":
                    engine.cancel_task(task_id, session_id=valid_sid)
                    self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                        "text": "Action cancelled.",
                        "task_id": task_id,
                        "task_status": "cancelled",
                        "cancelled": True,
                        "request_id": request_id,
                    })
                    return
                if decision in ("ambiguous", "expired", "no_pending"):
                    self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                        "text": msg or "Please say 'Yes, confirm' to approve or 'No, cancel' to cancel.",
                        "task_id": task_id,
                        "task_status": "awaiting_approval",
                        "needs_clarification": True,
                        "request_id": request_id,
                    })
                    return

        if structured.category == IntentCategory.CANCELLATION:
            cancelled_summary = "Cancelled, Sir."
            cancelled_task_id = None
            if valid_sid is not None:
                self._pending_message_target.pop(valid_sid, None)
                try:
                    from core.tasks import get_task_engine
                    engine = get_task_engine()
                    recent = engine.list_tasks(session_id=valid_sid, limit=10)
                    active = next(
                        (t for t in recent if t.get("status") in ("pending", "running", "awaiting_approval")),
                        None,
                    )
                    if active is not None:
                        cancelled_task_id = active.get("task_id")
                        c_rec = engine.cancel_task(cancelled_task_id, session_id=valid_sid)
                        if c_rec is not None:
                            cancelled_summary = format_task_speech_summary(c_rec)
                except Exception:
                    pass
            self.bus.emit("STOP_LISTENER", {"request_id": request_id})
            self.bus.emit("STOP_OUTPUT", {"request_id": request_id})
            resp_payload: Dict[str, Any] = {
                "text": cancelled_summary,
                "request_id": request_id,
                "cancelled": True,
            }
            if cancelled_task_id:
                resp_payload["task_id"] = cancelled_task_id
                resp_payload["task_status"] = "cancelled"
            self.bus.emit("AGENT_RESPONSE_COMPLETE", resp_payload)
            return

        # Multi-turn messaging follow-up: strictly scoped to validated session_id (never shared default)
        pending_msg = self._pending_message_target.get(valid_sid) if valid_sid is not None else None
        if pending_msg and valid_sid is not None:
            if time.time() - pending_msg["ts"] > 120.0:
                self._pending_message_target.pop(valid_sid, None)
            elif not re.match(r"^\s*(?:open|launch|start|close|quit|kill|take|capture|search)\b", text):
                self._pending_message_target.pop(valid_sid, None)
                self._active_chat[valid_sid] = {
                    "contact": pending_msg["contact"],
                    "app_name": pending_msg["app_name"],
                    "ts": time.time(),
                }
                self.bus.emit("SEND_MESSAGE", {
                    "contact": pending_msg["contact"],
                    "app_name": pending_msg["app_name"],
                    "message": raw_text,
                    "type_only": True,
                    "auto_send": True,
                    "session_id": valid_sid,
                    "request_id": request_id,
                })
                return
            else:
                self._pending_message_target.pop(valid_sid, None)

        # Follow-up in already-open chat: strictly scoped to validated session_id
        active_chat = self._active_chat.get(valid_sid) if valid_sid is not None else None
        if active_chat and valid_sid is not None and time.time() - active_chat["ts"] <= 300.0:
            followup_match = re.match(
                r"^\s*(?:send\s+(?:another\s+)?(?:message|msg|text)?(?:\s+as|\s+saying|\s+that)?|reply(?:\s+with)?|say)\s+(.+)$",
                raw_text,
                re.I,
            )
            if followup_match and not re.search(r"\bto\s+[a-z0-9]", followup_match.group(1), re.I):
                active_chat["ts"] = time.time()
                self.bus.emit("SEND_MESSAGE", {
                    "contact": active_chat["contact"],
                    "app_name": active_chat["app_name"],
                    "message": followup_match.group(1).strip(),
                    "type_only": True,
                    "auto_send": True,
                    "session_id": valid_sid,
                    "request_id": request_id,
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
            # Authoritative execution path: route multi-step requests through
            # CognitionAgent -> AutonomousTaskEngine instead of legacy PLAN_REQUEST.
            self.bus.emit("REASONING_REQUEST", {
                "text": raw_text,
                "session_id": session_id,
                "context": context,
                "intent": {
                    "name": structured.name,
                    "category": structured.category.value,
                    "confidence": structured.confidence,
                    "requires_planning": True,
                },
                "request_id": request_id,
            })
            return

        # TIER-0: Deterministic reflexes (time, date, greetings, status, screenshot)
        prior_refs = conversation_context.get_references(valid_sid) if valid_sid else {}
        allow_tz_followup = prior_refs.get("last_topic") == "world_time"
        reflex = check_reflex(text, allow_world_time_followup=allow_tz_followup)
        if reflex and reflex.action == "TAKE_SCREENSHOT":
            self.bus.emit("TAKE_SCREENSHOT", {"request_id": request_id})
            return
        if reflex and reflex.response:
            if valid_sid and reflex.params.get("world_time"):
                conversation_context.update_references(valid_sid, last_topic="world_time")
            conversation_context.append_turn(session_id, "user", raw_text)
            conversation_context.append_turn(session_id, "assistant", reflex.response)
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": reflex.response,
                "request_id": request_id,
                "fast": True,
            })
            return

        # TIER-1: Local heuristic command routing (only when unambiguous)
        intent = await self.max_brain.classify_intent(raw_text)
        params = await self.max_brain.execute_command(intent, raw_text)

        if intent == "TAKE_SCREENSHOT":
            self.bus.emit("TAKE_SCREENSHOT", {"request_id": request_id})
            return

        if intent == "SEND_MESSAGE":
            contact = (params.get("contact") or "").strip()
            msg_body = (params.get("message") or "").strip()
            app_name = params.get("app_name") or "WhatsApp"
            if valid_sid is not None:
                if contact:
                    self._active_chat[valid_sid] = {
                        "contact": contact,
                        "app_name": app_name,
                        "ts": time.time(),
                    }
                if contact and not msg_body:
                    self._pending_message_target[valid_sid] = {
                        "contact": contact,
                        "app_name": app_name,
                        "ts": time.time(),
                    }
            self.bus.emit("SEND_MESSAGE", {
                **params,
                "auto_send": bool(msg_body),
                "session_id": valid_sid or "",
                "request_id": request_id,
            })
            return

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

        if intent == "CLOSE_APP":
            app_name = (params.get("app_name") or "").strip()
            if app_name:
                from core.platform.macos import MacOSAdapter
                from core.tasks import get_task_engine
                from core.tasks.models import TaskStep

                check = MacOSAdapter().verify_app_running(app_name, timeout_s=8.0)
                if check.get("ok") and not check.get("running"):
                    self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                        "text": f"{app_name} is not currently running.",
                        "request_id": request_id,
                    })
                    return

                task_sid = session_id or ""
                step = TaskStep(
                    step_id="s1",
                    tool_id="app.close",
                    params={"app_name": app_name},
                    description=f"Close {app_name}",
                    max_retries=0,
                )
                engine = get_task_engine()
                rec = engine.plan_request(raw_text, session_id=task_sid, explicit_steps=[step])
                if rec.status.value == "pending":
                    rec = engine.run_task(rec.task_id, session_id=task_sid)
                approval_meta = {}
                if rec.status.value == "awaiting_approval":
                    for st in rec.steps:
                        if st.status.value == "awaiting_approval" and st.approval_token:
                            approval_meta = {
                                "approval_token": st.approval_token,
                                "step_description": st.description or st.tool_id,
                                "tool_id": st.tool_id,
                            }
                            break
                reply = (
                    f"Task {rec.task_id} is awaiting your explicit approval before closing {app_name}."
                    if rec.status.value == "awaiting_approval"
                    else (rec.final_summary or f"Task {rec.task_id} ended with status '{rec.status.value}'.")
                )
                self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                    "text": reply,
                    "task_id": rec.task_id,
                    "task_status": rec.status.value,
                    "task_session_id": task_sid,
                    **approval_meta,
                    "request_id": request_id,
                })
                return

        if intent == "CAMERA_QUERY":
            self.bus.emit("CAMERA_ANALYZE_REQUEST", {
                "question": raw_text,
                "session_id": session_id or "",
                "request_id": request_id,
            })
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
