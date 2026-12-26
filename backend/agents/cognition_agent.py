import asyncio
from collections import OrderedDict
import time
from typing import Dict, Any
from core.agent_bus import AgentBus
from core.logger import AgentLogger
from core.capabilities import capability_manager

logger = AgentLogger("COGNITION_AGENT")

class CognitionAgent:
    """
    MAX OS v3.0 Cognition Agent (The Thinking Layer)
    Handles Layer 4 Intelligence using local LLM fallback.
    """
    def __init__(self, bus: AgentBus, llm_client):
        self.bus = bus
        self.llm = llm_client
        
        from core.neural_brain import NeuralBrain
        self.local_brain = NeuralBrain()
        logger.info("🧠 CognitionAgent: Local Neural Core initialized.")
        
        from core.semantic_memory import SemanticMemory
        self.semantic = SemanticMemory(storage_dir="backend/memory/vectors")
        
        # Cancellation, deduplication, and debounce
        self.active_tasks: Dict[str, asyncio.Task] = {}
        self.last_request_time = 0.0
        self._seen_request_ids: OrderedDict[str, float] = OrderedDict()
        self._max_seen_requests = 256
        
        # 👁️ Vision Bridge: Passive perception storage
        self.latest_vision_signal = None
        self.last_vision_acknowledgement = 0.0
        self.acknowledged_summaries = set() # Track unique summaries to avoid spam
        
        # Subscribe to reasoning requests
        self.bus.subscribe("REASONING_REQUEST", self.handle_reasoning)
        self.bus.subscribe("VISION_ANALYSIS_REQUEST", self.handle_vision_analysis)
        self.bus.subscribe("SEMANTIC_INTENT_REQUEST", self.handle_semantic_request)
        self.bus.subscribe("EXECUTE_COGNITION_AGENT", self.handle_task)
        self.bus.subscribe("VISION_SIGNAL", self._update_vision_context)
        
        # 🏁 Execution Monitoring (Narration)
        self.bus.subscribe("STEP_RESULT", self.handle_step_result)
        self.bus.subscribe("PLAN_FINALIZED", self.handle_plan_finalized)
        
        # 🧩 Register Strategic Capabilities
        capability_manager.register(
            "think",
            "Perform deep reasoning, knowledge retrieval, or chat.",
            {"text": "The reasoning prompt/query"},
            "EXECUTE_COGNITION_AGENT"
        )

    def _update_vision_context(self, payload: Dict[str, Any]):
        """Caches the latest passive vision signal for context injection."""
        summary = payload.get("summary")
        if not summary: return
        
        self.latest_vision_signal = summary
        
        # Periodic debug logging
        if time.time() % 60 < 1:
            logger.debug(f"👁️ Cognition: Linked to vision signal -> {summary}")

    def handle_step_result(self, payload: Dict[str, Any]):
        """Narrates background task progress if significant."""
        status = payload.get("status")
        result = payload.get("result")
        req_id = payload.get("request_id")
        
        # Rule: Only narrate failures or major completions to avoid noise
        if status == "failure":
             msg = f"Sir, I've encountered an issue: {result}. I'm attempting to resolve it."
             self.bus.emit("RESPONSE_STREAM", {"chunk": f"\n[System]: {msg}\n", "request_id": req_id})
        elif status == "throttled":
             # Already handled by agent usually, but good to have here
             pass
        elif status == "success" and result and len(str(result)) < 100:
             # Fast-narrate small deterministic results
             self.bus.emit("RESPONSE_STREAM", {"chunk": f"\n(Task Update: {result})\n", "request_id": req_id})

    def handle_plan_finalized(self, payload: Dict[str, Any]):
        """Closure for the multi-step execution loop."""
        outcome = payload.get("outcome")
        req_id = payload.get("request_id")
        
        if outcome == "success":
            msg = "The objective has been achieved, Sir."
        else:
            msg = f"The operation was finalized with status: {outcome}."
            
        self.bus.emit("AGENT_RESPONSE_COMPLETE", {
            "text": msg,
            "request_id": req_id,
            "final": True
        })

    def _start_thinking_task(self, payload: Dict[str, Any], is_background: bool = False):
        current_time = time.time()
        request_id = payload.get("request_id", "N/A")

        # Duplicate execution guard for identical explicit request_ids
        if request_id and request_id != "N/A":
            rid = str(request_id)
            if rid in self._seen_request_ids:
                logger.info(f"CognitionAgent: Dropping duplicate request_id={rid}.", request_id=rid)
                return
            self._seen_request_ids[rid] = current_time
            while len(self._seen_request_ids) > self._max_seen_requests:
                self._seen_request_ids.popitem(last=False)

        # Debounce check (User only)
        if not is_background and (current_time - self.last_request_time < 0.5): # 500ms debounce
            logger.info(f"🧠 CognitionAgent: Debouncing rapid request.", request_id=request_id)
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "My thoughts are still processing, please wait a moment.",
                "request_id": request_id, 
                "debounced": True
            }, sender="cognition_agent")
            return

        # 🛑 FOREGROUND INTERRUPT: New User Input cancels EVERYTHING
        if not is_background:
            if self.active_tasks:
                logger.warning(f"🛑 CognitionAgent: Focus Switch! Cancelling {len(self.active_tasks)} active tasks.", request_id=request_id)
                for tid, task in list(self.active_tasks.items()):
                    if not task.done():
                        task.cancel()
                self.active_tasks.clear()
        
        # Create and store the new task safely on the bus loop
        task_name = f"cognition_{'bg' if is_background else 'fg'}_{request_id}"
        if not self.bus.loop or not self.bus.loop.is_running():
            logger.warning("CognitionAgent: Bus loop unavailable; cannot schedule task.")
            return
        future = asyncio.run_coroutine_threadsafe(self._think(payload), self.bus.loop)
        self.active_tasks[request_id] = future
        future.add_done_callback(lambda t: self.active_tasks.pop(request_id, None))
        
        if not is_background:
            self.last_request_time = current_time
            
        logger.debug(f"🧠 CognitionAgent: Started {'Background' if is_background else 'Foreground'} task: {task_name}", request_id=request_id)

    def handle_reasoning(self, payload: Dict[str, Any]):
        """User Input -> Foreground (Supersedes all)."""
        text = payload.get("text", "").lower()
        if "hard reset" in text or "clear memory" in text:
            logger.info("🗑️ Neural Purge Triggered: Flushing context.")
            from core.conversation_context import conversation_context
            session_id = payload.get("session_id") or (payload.get("context") or {}).get("session_id")
            conversation_context.clear_session(session_id)
            self.latest_vision_signal = None
            self.acknowledged_summaries = set()
            # We also tell the MemoryAgent to clear STM by sending a special update
            self.bus.emit("STM_UPDATE", {"role": "system", "content": "CLEAR_CONTEXT_ALL"})
            
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Neural state purged, Sir. Context buffers cleared and vision cortex re-initialized.",
                "request_id": payload.get("request_id")
            })
            return

        self._start_thinking_task(payload, is_background=False)

    def handle_task(self, payload: Dict[str, Any]):
        """Plan Execution -> Background/Parallel (Coexists)."""
        # 🧩 Parameter Mapping: Execution Engine sends {action, params} format
        # Cognition expects {text} at root level
        params = payload.get("params", {})
        
        # Extract text from various possible keys
        text = params.get("text") or params.get("query") or payload.get("text")
        
        # Build mapped payload for _think
        mapped_payload = {
            "text": text,
            "context": payload.get("context", []),
            "request_id": payload.get("request_id"),
            "plan_id": payload.get("plan_id"),
            "task_id": payload.get("task_id")
        }
        
        self._start_thinking_task(mapped_payload, is_background=True)

    def handle_vision_analysis(self, payload: Dict[str, Any]):
        """Specialized gate for multi-modal visual reasoning."""
        self.bus.loop.create_task(self._process_vision(payload))

    async def _process_vision(self, payload: Dict[str, Any]):
        image_data = payload.get("image")
        prompt = payload.get("text", "What do you see?")
        req_id = payload.get("request_id")

        if not image_data:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {"text": "Sir, I don't have a visual feed to analyze.", "request_id": req_id})
            return

        self.bus.emit("AGENT_STATUS", {"agent": "cognition", "status": "thinking", "request_id": req_id})
        self.bus.emit("RESPONSE_START", {"request_id": req_id})

        # 🟢 Context Anchoring (Fetch Truth from Memory)
        reality_context = ""
        try:
            memory_data = await self.bus.request("GET_MEMORY_SNAPSHOT", {"request_id": req_id}, "MEMORY_SNAPSHOT_RESULT", timeout=0.5)
            if memory_data and "context" in memory_data:
                reality_context = memory_data["context"]
        except: pass

        try:
            # Multi-modal call with context
            analysis = await self.llm.analyze_image(image_data, prompt, extra_context=reality_context)
            
            # Emit result
            self.bus.emit("RESPONSE_STREAM", {"chunk": analysis, "request_id": req_id})
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {"text": analysis, "request_id": req_id})
        except Exception as e:
            logger.error(f"❌ Vision Analysis Error: {e}")
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {"text": "My visual cortex encountered a synchronization error, Sir.", "request_id": req_id})
        finally:
            self.bus.emit("AGENT_STATUS", {"agent": "cognition", "status": "idle"})

    def handle_semantic_request(self, payload: Dict[str, Any]):
        """Direct semantic recall gate."""
        self._start_thinking_task(payload)

    async def _think(self, payload: Dict[str, Any]):
        prompt = payload.get("text")
        context = payload.get("context", [])
        request_id = payload.get("request_id")
        
        logger.info(f"🧠 CognitionAgent: Thinking about: '{prompt}'", request_id=request_id)

        try:
            # 0. LOCAL BRAIN CHECK (Fast-Path)
            try:
                local_response = self.local_brain.process(prompt)
                if local_response:
                     logger.info(f"⚡ Local Brain: Instant Reply -> '{local_response}'", request_id=request_id)
                     self.bus.emit("RESPONSE_START", {"request_id": request_id}, sender="cognition_agent")
                     self.bus.emit("AGENT_RESPONSE_COMPLETE", {"text": local_response, "request_id": request_id}, sender="cognition_agent")
                     self.bus.emit("TASK_COMPLETED", {
                        "plan_id": payload.get("plan_id"),
                        "task_id": payload.get("task_id"),
                        "status": "success",
                        "request_id": request_id
                     })
                     return
            except Exception as e:
                logger.warning(f"⚠️ Local Brain Skip: {e}", request_id=request_id)
            
            # 0.1 DETERMINISTIC SYSTEM INTELLIGENCE FAST-PATH (no LLM load for direct hardware queries)
            try:
                from core.system_intel import get_system_intelligence
                sys_intel = get_system_intelligence()
                low_prompt = (prompt or "").strip().lower()
                direct_sys_triggers = (
                    "battery level", "battery percent", "how much battery", "my battery",
                    "how much ram", "free memory", "memory usage", "available memory",
                    "cpu usage", "cpu load", "storage space", "disk space", "free storage",
                )
                if any(trig in low_prompt for trig in direct_sys_triggers):
                    snap = sys_intel.get_overview(force=False)
                    hw = snap.get("hardware") or {}
                    parts = []
                    if "battery" in low_prompt:
                        b = hw.get("battery") or {}
                        parts.append(
                            f"Battery is at {b.get('percent')}% ({b.get('power_source') or 'unknown'} power)."
                            if b.get("available") else "Battery status is unavailable on this Mac."
                        )
                    if any(k in low_prompt for k in ("ram", "memory")):
                        m = hw.get("memory") or {}
                        if m.get("available"):
                            free_gb = m.get("available_bytes", 0) / (1024 ** 3)
                            total_gb = m.get("total_bytes", 0) / (1024 ** 3)
                            parts.append(f"Memory: {free_gb:.1f} GB available of {total_gb:.1f} GB ({m.get('percent')}% used).")
                        else:
                            parts.append("Memory status is currently unavailable.")
                    if "cpu" in low_prompt:
                        c = hw.get("cpu") or {}
                        parts.append(
                            f"CPU usage is {c.get('percent')}% ({c.get('logical_cores')} logical cores)."
                            if c.get("available") else "CPU status is currently unavailable."
                        )
                    if any(k in low_prompt for k in ("storage", "disk")):
                        s = hw.get("storage") or {}
                        if s.get("available"):
                            free_gb = s.get("free_bytes", 0) / (1024 ** 3)
                            parts.append(f"Storage: {free_gb:.1f} GB free ({s.get('free_percent')}% available).")
                        else:
                            parts.append("Storage status is currently unavailable.")
                    if parts:
                        reply = " ".join(parts)
                        self.bus.emit("RESPONSE_START", {"request_id": request_id}, sender="cognition_agent")
                        self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                            "text": reply,
                            "request_id": request_id,
                            "source": "system_intel_deterministic",
                        }, sender="cognition_agent")
                        return
            except Exception as sys_fast_exc:
                logger.warning("SystemIntelligence fast-path skipped: %s", type(sys_fast_exc).__name__, request_id=request_id)

            # 0.1b CAPABILITY DISCOVERY (Prevent Hallucination)
            capability_context = capability_manager.get_manifest_prompt()

            # 0.2 MULTI-STEP AUTONOMOUS TASK ROUTING (strictly validated; never runs on ordinary chat)
            try:
                from core.tasks import get_task_engine
                task_engine = get_task_engine()
                if task_engine.is_multi_step_task_request(prompt):
                    task_sid = payload.get("session_id") or (payload.get("context") or {}).get("session_id") or ""
                    rec = task_engine.plan_request(prompt, session_id=task_sid)
                    if rec.status.value == "pending":
                        rec = task_engine.run_task(rec.task_id, session_id=task_sid)
                    reply = self._format_task_reply(rec)
                    approval_meta = self._task_approval_meta(rec)
                    self.bus.emit("RESPONSE_START", {"request_id": request_id}, sender="cognition_agent")
                    self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                        "text": reply,
                        "task_id": rec.task_id,
                        "task_status": rec.status.value,
                        "task_session_id": task_sid,
                        **approval_meta,
                        "request_id": request_id,
                    }, sender="cognition_agent")
                    return
            except Exception as task_exc:
                logger.warning("Autonomous task routing skipped: %s", type(task_exc).__name__, request_id=request_id)

            # 0.3 AMBIGUOUS FOLLOW-UP & STRUCTURED ACTION PROPOSAL BRIDGE
            from core.structured_reasoning import (
                is_action_proposal_candidate,
                is_ambiguous_followup,
            )
            if is_ambiguous_followup(prompt):
                self.bus.emit("RESPONSE_START", {"request_id": request_id}, sender="cognition_agent")
                self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                    "text": "Could you clarify which specific action and target you want me to perform?",
                    "needs_clarification": True,
                    "request_id": request_id,
                }, sender="cognition_agent")
                return

            if is_action_proposal_candidate(prompt):
                handled = await self._try_structured_action_proposal(prompt, payload, request_id)
                if handled:
                    return
            
            # 0.5 SHORT-TERM MEMORY RETRIEVAL
            stm_context_str = ""
            try:
                stm_data = await self.bus.request("STM_QUERY", {"request_id": request_id}, "STM_CONTEXT", timeout=0.5)
                if stm_data and "context" in stm_data:
                    stm_list = stm_data["context"]
                    if stm_list:
                        stm_context_str = "RELAVANT CONVERSATION HISTORY:\n"
                        for msg in stm_list:
                            # Format: [Role] Content
                            stm_context_str += f"[{msg['role'].upper()}]: {msg['content']}\n"
                        logger.info(f"🧠 STM Context Injection: {len(stm_list)} turns.", request_id=request_id)
            except asyncio.CancelledError:
                raise # Re-raise for outer handler
            except Exception as e:
                logger.warning(f"⚠️ STM Fetch Failed: {e}", request_id=request_id)

            # 0.7 SELF-DIAGNOSIS INJECTION (New Feature)
            diag_context = ""
            diag_triggers = ["what's wrong", "what is wrong", "status", "system health", "why are you slow", "diagnose"]
            
            # 0.8 CAUSALITY TRACE (New Feature: Interaction Replay)
            trace_context = ""
            why_triggers = ["why did you", "what happened", "trace", "explain that", "how did you"]
            
            if any(t in prompt.lower() for t in diag_triggers):
                try:
                    logger.info("🩺 System Health Query detected. Performing handshake...")
                    diag_data = await self.bus.request("DIAGNOSTIC_QUERY", {"request_id": request_id}, "DIAGNOSTIC_RESULT", timeout=0.8)
                    if diag_data and "text" in diag_data:
                         diag_context = f"\nSYSTEM DIAGNOSTIC REPORT:\n{diag_data['text']}\n"
                         logger.info("🧠 Diagnostic Snapshot Injected.")
                except Exception as e:
                    logger.warning(f"⚠️ Diagnostic Handshake failed: {e}")

            elif any(t in prompt.lower() for t in why_triggers) and getattr(self, 'last_interaction_id', None):
                try:
                    logger.info(f"🔍 Causality Trace requested for {self.last_interaction_id}...")
                    trace = self.bus.get_trace(self.last_interaction_id)
                    if trace:
                        trace_summary = "\n".join([f"[{time.strftime('%H:%M:%S', time.localtime(e['ts']))}] {e['sender'] or 'sys'} -> {e['type']}" for e in trace[-15:]])
                        trace_context = f"\nINTERNAL EVENT TRACE (Last Interaction):\n{trace_summary}\n"
                        trace_context += "Rule: Use this trace to explain the sequence of events and why the previous response occurred.\n"
                        logger.info(f"🧠 Causality Trace Injected ({len(trace)} events).")
                except Exception as e:
                    logger.warning(f"⚠️ Trace fetching failed: {e}")

            # Update last interaction ID for next turn
            self.last_interaction_id = request_id

            # 1. SEMANTIC RECALL & LONG-TERM SNAPSHOT
            semantic_context = ""
            try:
                # Part A: Vector Search (Fluid Facts)
                results = self.semantic.query(prompt, n_results=3)
                if results:
                    facts = [f["content"] for f in results]
                    semantic_context = "FLUID FACTS:\n" + "\n".join([f"- {f}" for f in facts])
                
                # Part B: Structured Neural Snapshot (Decrypted Truth)
                # This fetches the plain-text profile from MemoryAgent
                memory_data = await self.bus.request("GET_MEMORY_SNAPSHOT", {"request_id": request_id}, "MEMORY_SNAPSHOT_RESULT", timeout=0.5)
                if memory_data and "context" in memory_data:
                    semantic_context += f"\nLONG-TERM NEURAL RECORDS:\n{memory_data['context']}"
                    logger.info("🧠 Decrypted Neural Records Injected.", request_id=request_id)
            except Exception as e:
                logger.warning(f"⚠️ Memory Recall failed: {e}", request_id=request_id)
            
            # 3. VISION SIGNAL (Passive Perception with HYSTERESIS)
            vision_context = ""
            if self.latest_vision_signal:
                is_new = self.latest_vision_signal not in self.acknowledged_summaries
                cooldown_passed = (time.time() - self.last_vision_acknowledgement > 600) # 10 min
                
                # Only inject into prompt core if it's new or long time since last mention
                if is_new or cooldown_passed:
                    vision_context = f"CURRENT VISUAL SENSORY FEED: {self.latest_vision_signal}\n"
                    vision_context += "Rule: Briefly acknowledge this visual change to the user.\n"
                    
                    # Update hysteresis state
                    if is_new:
                        self.acknowledged_summaries.add(self.latest_vision_signal)
                    self.last_vision_acknowledgement = time.time()
                else:
                    # Passive context (LLM knows but doesn't have to speak)
                    vision_context = f"(Passive Vision: {self.latest_vision_signal})\n"

            # 0.9 SYSTEM INTELLIGENCE CONTEXT (local, read-only, timestamped; only on system queries)
            system_intel_context = ""
            try:
                from core.system_intel import get_system_intelligence
                sys_intel = get_system_intelligence()
                if sys_intel.is_system_query(prompt):
                    system_intel_context = sys_intel.format_context_for_query(prompt)
            except Exception as sys_exc:
                logger.warning("SystemIntelligence unavailable during reasoning: %s", type(sys_exc).__name__, request_id=request_id)

            # context check
            full_context_str = f"{stm_context_str}\n{diag_context}\n{trace_context}\n{system_intel_context}\n{capability_context}\n{semantic_context}\n{vision_context}".strip()

            # Signal UI that we are thinking
            self.bus.emit("AGENT_STATUS", {"agent": "cognition", "status": "thinking", "request_id": request_id})
            self.bus.emit("RESPONSE_START", {"request_id": request_id}, sender="cognition_agent")
            
            full_response = ""
            tts_buf = ""
            tts_streamed = False
            import re as _re
            _sent_re = _re.compile(r"(.{12,}?[.!?])(?:\s+|$)")
            
            # Stream the response with extra semantic context & bounded read-only personal memory
            from core.conversation_context import conversation_context
            session_id = payload.get("session_id") or (payload.get("context") or {}).get("session_id")
            session_history = conversation_context.get_context(session_id)
            effective_context = session_history if session_history else context

            personal_mem_store = None
            try:
                from core.memory import get_personal_memory_store
                personal_mem_store = get_personal_memory_store()
            except Exception as mem_exc:
                logger.warning("PersonalMemoryStore unavailable during reasoning: %s", type(mem_exc).__name__)

            async for chunk in self.llm.generate_stream(
                prompt,
                effective_context,
                extra_context=full_context_str,
                memory_store=personal_mem_store,
                session_id=session_id,
            ):
                full_response += chunk
                tts_buf += chunk
                self.bus.emit("RESPONSE_STREAM", {"chunk": chunk, "request_id": request_id}, sender="cognition_agent")
                while True:
                    m = _sent_re.match(tts_buf)
                    if not m:
                        break
                    sentence = m.group(1).strip()
                    tts_buf = tts_buf[m.end():]
                    if sentence:
                        tts_streamed = True
                        self.bus.emit("TTS_SPEAK_CHUNK", {"text": sentence, "request_id": request_id}, sender="cognition_agent")

            if tts_streamed and tts_buf.strip():
                self.bus.emit("TTS_SPEAK_CHUNK", {"text": tts_buf.strip(), "request_id": request_id}, sender="cognition_agent")

            clean_response = full_response.strip()
            if not clean_response:
                raise RuntimeError("Model provider returned an empty response.")

            conversation_context.append_turn(session_id, "user", prompt)
            conversation_context.append_turn(session_id, "assistant", clean_response)

            # No automatic background reflection LLM calls or unconfirmed memory writes.
            # Personal memory is explicit user opt-in only via PersonalMemoryStore.

            # Finalize response (no unconfirmed regex auto-save side-effects)
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": clean_response,
                "request_id": request_id
            }, sender="cognition_agent")

            # Single TASK_COMPLETED emitted on success
            if payload.get("plan_id"):
                self.bus.emit("TASK_COMPLETED", {
                    "plan_id": payload.get("plan_id"),
                    "task_id": payload.get("task_id"),
                    "status": "success",
                    "request_id": request_id
                })

        except asyncio.CancelledError:
            logger.warning(f"🛑 Cognition Task Cancelled: {request_id}")
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "... [Thought Interrupted]",
                "request_id": request_id,
                "cancelled": True
            }, sender="cognition_agent")
            if payload.get("plan_id"):
                self.bus.emit("TASK_COMPLETED", {
                    "plan_id": payload.get("plan_id"),
                    "task_id": payload.get("task_id"),
                    "status": "cancelled",
                    "request_id": request_id
                })
            raise

        except Exception as e:
            from core.model_provider import OfflineModeError, ProviderUnavailableError
            error_msg = str(e)
            logger.error("Cognition Error: %s", type(e).__name__)
            self.bus.emit("SYSTEM_ERROR", {"source": "cognition", "message": error_msg})

            if isinstance(e, OfflineModeError):
                user_msg = "Cloud models are blocked because MAX is in local_only mode."
            elif isinstance(e, ProviderUnavailableError):
                user_msg = (
                    "The local offline AI model is currently unavailable "
                    "(missing runtime/model, insufficient RAM, or paused for thermal pressure). "
                    "Deterministic commands still work."
                )
            else:
                user_msg = "I encountered an error generating a response. Please try again."

            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": user_msg,
                "request_id": request_id,
                "error": True
            }, sender="cognition_agent")

            if payload.get("plan_id"):
                self.bus.emit("TASK_COMPLETED", {
                    "plan_id": payload.get("plan_id"),
                    "task_id": payload.get("task_id"),
                    "status": "failure",
                    "error": error_msg,
                    "request_id": request_id
                })
        finally:
            self.bus.emit("AGENT_STATUS", {"agent": "cognition", "status": "idle"})
            logger.info(f"🧠 CognitionAgent: Thinking session finalized for {request_id}")

    @staticmethod
    def _task_approval_meta(rec) -> Dict[str, Any]:
        if rec.status.value != "awaiting_approval":
            return {}
        for step in getattr(rec, "steps", []) or []:
            if getattr(step, "status", None) and step.status.value == "awaiting_approval" and getattr(step, "approval_token", None):
                return {
                    "approval_token": step.approval_token,
                    "step_description": getattr(step, "description", "") or getattr(step, "tool_id", ""),
                    "tool_id": getattr(step, "tool_id", ""),
                }
        return {}

    @staticmethod
    def _format_task_reply(rec) -> str:
        if rec.status.value == "awaiting_approval":
            return f"Task {rec.task_id} is awaiting your explicit approval before executing a sensitive step."
        if rec.status.value == "completed":
            return rec.final_summary or f"Task {rec.task_id} completed."
        if rec.status.value == "needs_clarification":
            return rec.final_summary or "Please clarify the requested task."
        return f"Task {rec.task_id} ended with status '{rec.status.value}': {rec.error or rec.final_summary}"

    async def _try_structured_action_proposal(
        self,
        prompt: str,
        payload: Dict[str, Any],
        request_id: str,
    ) -> bool:
        """
        Narrowly scoped production bridge:
        LLM structured JSON proposal -> strict validation (bounded retry, same model)
        -> ToolRegistry mapping -> AutonomousTaskEngine -> PermissionManager -> response.
        Never executes unvalidated model output or bypasses permissions.
        """
        from core.structured_reasoning import (
            map_proposal_to_task_step,
            parse_reasoning_with_retry,
        )
        from core.tasks import get_task_engine

        sys_prompt = (
            "Return ONLY valid JSON with keys: intent, action, target, parameters, "
            "requires_confirmation, confidence, explanation. "
            "Allowed intents: chat, open_app, close_app, open_url, file_operation, system_status, memory_recall, clarification, unsupported. "
            "Allowed actions: respond, ask_clarification, open_app, close_app, open_url, find_file, read_file, move_file, delete_file, system_status, memory_search. "
            "Never output shell commands."
        )
        raw_out = await self.llm.generate(prompt, extra_context=sys_prompt, timeout_s=30.0)

        async def _retry(err: str) -> str:
            retry_ctx = f"{sys_prompt}\nPrevious output was invalid ({err}). Return ONLY a corrected JSON object."
            return await self.llm.generate(prompt, extra_context=retry_ctx, timeout_s=30.0)

        proposal, err = await parse_reasoning_with_retry(raw_out, retry_fn=_retry, max_retries=1)
        if proposal is None:
            self.bus.emit("RESPONSE_START", {"request_id": request_id}, sender="cognition_agent")
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "I could not validate a safe action for that request. Please rephrase with the exact action and target.",
                "needs_clarification": True,
                "request_id": request_id,
            }, sender="cognition_agent")
            return True

        if proposal.action in ("respond", "none"):
            return False

        if proposal.action == "ask_clarification":
            self.bus.emit("RESPONSE_START", {"request_id": request_id}, sender="cognition_agent")
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": proposal.explanation or "Could you clarify what action and target you mean?",
                "needs_clarification": True,
                "request_id": request_id,
            }, sender="cognition_agent")
            return True

        step, map_err = map_proposal_to_task_step(proposal)
        if step is None:
            self.bus.emit("RESPONSE_START", {"request_id": request_id}, sender="cognition_agent")
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": map_err or "Please clarify which supported action you would like to run.",
                "needs_clarification": True,
                "request_id": request_id,
            }, sender="cognition_agent")
            return True

        task_sid = payload.get("session_id") or (payload.get("context") or {}).get("session_id") or ""
        task_engine = get_task_engine()
        rec = task_engine.plan_request(prompt, session_id=task_sid, explicit_steps=[step])
        if rec.status.value == "pending":
            rec = task_engine.run_task(rec.task_id, session_id=task_sid)
        reply = self._format_task_reply(rec)
        approval_meta = self._task_approval_meta(rec)
        self.bus.emit("RESPONSE_START", {"request_id": request_id}, sender="cognition_agent")
        self.bus.emit("AGENT_RESPONSE_COMPLETE", {
            "text": reply,
            "task_id": rec.task_id,
            "task_status": rec.status.value,
            "task_session_id": task_sid,
            **approval_meta,
            "source": "structured_reasoning_task",
            "request_id": request_id,
        }, sender="cognition_agent")
        return True

    async def _analyze_memory_consequences(self, user_text: str, assistant_text: str, request_id: str):
        """
        Reflective step: Did the user share something worth remembering?
        Uses a cheap/fast LLM call to extract structured facts.
        """
        try:
            # Quick check for obvious memory triggers (heuristic optimization)
            trigger_words = ["my name", "i like", "i am", "phone", "wifi", "remember", "save"]
            if not any(w in user_text.lower() for w in trigger_words):
                return

            reflection_prompt = f"""
            Analyze this interaction for ONE new permanent fact about the USER.
            USER: "{user_text}"
            ASSISTANT: "{assistant_text}"
            
            Rules:
            1. Extract only EXPLICIT facts (Name, Preferences, Hardware).
            2. Ignore casual chat or questions.
            3. If nothing new, output "NO_MEMORY".
            4. Output format: "FACT: <The fact>"
            """
            
            # Using generate() (non-streaming)
            memory_decision = await self.llm.generate(reflection_prompt)
            
            if "FACT:" in memory_decision:
                fact = memory_decision.split("FACT:")[1].strip()
                if fact and "NO_MEMORY" not in fact:
                    logger.info(f"🧠 Reflection: Decided to learn -> '{fact}'", request_id=request_id)
                    self.bus.emit("SAVE_MEMORY", {
                        "text": fact,
                        "request_id": request_id, 
                        "source": "inference"
                    }, sender="cognition_agent")
                    
        except Exception as e:
            logger.warning(f"⚠️ Memory Reflection Error: {e}")

    def heartbeat(self):
        self.bus.emit("AGENT_HEARTBEAT", {"agent": "cognition_agent"})
