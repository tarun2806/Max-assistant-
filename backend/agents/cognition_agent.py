import asyncio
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
        
        # Cancellation and Debounce
        self.active_tasks: Dict[str, asyncio.Task] = {}
        self.last_request_time = 0.0
        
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
        
        # Create and store the new task
        task_name = f"cognition_{'bg' if is_background else 'fg'}_{request_id}"
        new_task = self.bus.loop.create_task(self._think(payload), name=task_name)
        
        self.active_tasks[request_id] = new_task
        new_task.add_done_callback(lambda t: self.active_tasks.pop(request_id, None))
        
        if not is_background:
            self.last_request_time = current_time
            
        logger.debug(f"🧠 CognitionAgent: Started {'Background' if is_background else 'Foreground'} task: {task_name}", request_id=request_id)

    def handle_reasoning(self, payload: Dict[str, Any]):
        """User Input -> Foreground (Supersedes all)."""
        text = payload.get("text", "").lower()
        if "hard reset" in text or "clear memory" in text:
            logger.info("🗑️ Neural Purge Triggered: Flushing context.")
            self.latest_vision_signal = None
            self.acknowledged_summaries = []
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
            
            # 0.1 CAPABILITY DISCOVERY (Prevent Hallucination)
            capability_context = capability_manager.get_manifest_prompt()
            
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

            # context check
            full_context_str = f"{stm_context_str}\n{diag_context}\n{trace_context}\n{capability_context}\n{semantic_context}\n{vision_context}".strip()

            # Signal UI that we are thinking
            self.bus.emit("AGENT_STATUS", {"agent": "cognition", "status": "thinking", "request_id": request_id})
            self.bus.emit("RESPONSE_START", {"request_id": request_id}, sender="cognition_agent")
            
            full_response = ""
            
            # Stream the response with extra semantic context
            async for chunk in self.llm.generate_stream(prompt, context, extra_context=full_context_str):
                full_response += chunk
                self.bus.emit("RESPONSE_STREAM", {"chunk": chunk, "request_id": request_id}, sender="cognition_agent")
            
            # 🧠 NEURAL MEMORY ANALYSIS (Explicit Side-Effect)
            # We assume the response logic was pure. Now we reflect to see if we learned anything.
            # This decouples speaking from remembering.
            clean_response = full_response
            
            if len(prompt) > 10: # Only analyze substantial inputs
                self.bus.loop.create_task(
                    self._analyze_memory_consequences(prompt, clean_response, request_id)
                )

            # Fallback: If for some reason response is empty (shouldn't be)
            if not clean_response and full_response:
                 clean_response = full_response

            # 🧠 SMART FILE AUTO-SAVE: If prompt mentions writing to a file, save the generated content
            import re
            import os
            from core.security_manager import SecurityManager
            file_keywords = ['write to', 'save to', 'create file', 'write a summary to']
            if any(kw in prompt.lower() for kw in file_keywords):
                # Extract file path using regex
                path_match = re.search(r'(?:to|called?)\s+([\/\w\-\.]+\.txt)', prompt, re.IGNORECASE)
                if path_match:
                    filename = path_match.group(1)
                    # If just a filename, assume Desktop
                    if '/' not in filename:
                        full_path = os.path.join(os.path.expanduser('~/Desktop'), filename)
                    else:
                        full_path = os.path.expanduser(filename)

                    if not SecurityManager.validate_path(full_path, "write"):
                        logger.warning("🧠 Smart Save blocked by security policy: %s", full_path)
                    else:
                        logger.info(f"🧠 Smart Save: Auto-saving generated content to {full_path}")

                        # Emit file creation event
                        self.bus.emit("FILE_CREATE_REQUEST", {
                            "path": full_path,
                            "content": clean_response,
                            "request_id": request_id
                        })

            # Finalize response

            # Finalize response
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": clean_response,
                "request_id": request_id
            }, sender="cognition_agent")
            
            # RULE: Confirm achievement to Execution Engine
            self.bus.emit("TASK_COMPLETED", {
                "plan_id": payload.get("plan_id"),
                "task_id": payload.get("task_id"),
                "status": "success",
                "request_id": request_id
            })

        except asyncio.CancelledError:
            logger.warning(f"🛑 Cognition Task Cancelled: {request_id}")
            # Emit cancellation notice so UI doesn't hang
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "... [Thought Interrupted]",
                "request_id": request_id, 
                "cancelled": True
            }, sender="cognition_agent")
            # Also inform the execution engine that the task was cancelled
            self.bus.emit("TASK_COMPLETED", {
                "plan_id": payload.get("plan_id"),
                "task_id": payload.get("task_id"),
                "status": "cancelled",
                "request_id": request_id
            })
            raise # Re-raise to ensure the task is properly cancelled

        except Exception as e:
            error_msg = str(e)
            logger.error(f"❌ Cognition Error: {error_msg}")
            self.bus.emit("SYSTEM_ERROR", {"source": "cognition", "message": error_msg})
            
            # Fallback response so user isn't stuck
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "My neural link is currently unstable, Sir. I apologize for the delay.",
                "request_id": request_id,
                "error": True
            }, sender="cognition_agent")
            
            self.bus.emit("TASK_COMPLETED", {
                "plan_id": payload.get("plan_id"),
                "task_id": payload.get("task_id"),
                "status": "failure",
                "error": error_msg,
                "request_id": request_id
            })
        finally:
            # Inform Execution Engine of finality (even if failed)
            self.bus.emit("TASK_COMPLETED", {
                "plan_id": payload.get("plan_id"),
                "task_id": payload.get("task_id"),
                "request_id": request_id
            })
            # RULE: Always reset status to idle
            self.bus.emit("AGENT_STATUS", {"agent": "cognition", "status": "idle"})
            logger.info(f"🧠 CognitionAgent: Thinking session finalized for {request_id}")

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
