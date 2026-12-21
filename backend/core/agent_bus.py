import asyncio
import inspect
import logging
import os
import queue
import threading
import time
import uuid
from collections import deque, defaultdict
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Set
from .idle_controller import idle_guard

# 🧠 Re-entrancy Guard (Thread Local)
_local_state = threading.local()

logger = logging.getLogger("AGENT_BUS")

class AgentBus:
    """
    MAX OS v4.0 Central Nervous System (Event Bus)
    Rule: Single source of truth. Agents emit, never call.
    Supports Priority Routing and Loop Prevention.
    """
    MAX_HOPS = 10 # Prevent event storms

    def __init__(self):
        self.event_queue = queue.PriorityQueue()
        self.subscribers: Dict[str, List[Callable]] = {}
        self.response_waiters: Dict[str, threading.Event] = {}
        self.waiter_types: Dict[str, str] = {}
        self.results: Dict[str, Any] = {}
        self.resolved_requests:set = set() # LOCK: Prevent loop re-entry
        self.finalized_responses: set = set() # UNIQUE: Prevent duplicate RESPONSE_FINAL
        self.latest_focus_id = None # INTERRUPT: Track latest active response_id
        self.is_speaking = False # ECHO CANCEL: Track TTS state
        self.running = False
        self._stopped = False
        self.loop = None
        self._queue_task = None
        self._dispatch_thread = None
        self._watchdog_thread = None
        self._lifecycle_lock = threading.Lock()
        self._tasks_lock = threading.Lock()
        self._pending_futures: Set[Any] = set()
        self._sub_lock = threading.Lock()
        self._executor_shutdown = False
        # 🧵 Optimize: Pool for handler execution (increased for performance)
        self.executor = ThreadPoolExecutor(max_workers=30, thread_name_prefix="AgentWorker")
        
        # 🛡️ Resilience: Circuit Breaker Logic
        self.failure_tracker = {}     # event_type -> count
        self.circuit_breakers = set() # event_types that are blocked
        self.failure_lock = threading.Lock()
        self.FAILURE_THRESHOLD = 5

        # 📜 Event History (For Debugging/HUD)
        # Key: Sender (or 'system'), Value: Rolling list of last N events
        # 📜 Event History (For Debugging/HUD)
        # Key: Sender (or 'system'), Value: Rolling list of last N events
        self.event_history: Dict[str, deque] = defaultdict(lambda: deque(maxlen=20))
        # Global chronological timeline (for causality tracing)
        self.global_event_timeline: deque = deque(maxlen=200)

        # 🛡️ Watchdog: Detect stalled dispatch loop
        self.last_tick = time.time()
        self.watchdog_running = False
        
        # ⚡ Limits (Calibrated for v4.2 high-freq sensory data)
        self.QUEUE_STRESS_THRESHOLD = 200
        self.QUEUE_PANIC_THRESHOLD = 1000

        # 📊 System Vitals (Rolling window)
        self.vitals = {
            "processed_count": 0,
            "avg_latency": 0.0,
            "peak_latency": 0.0,
            "velocity": 0.0, # events per second
            "start_time": time.time(),
            "last_reset": time.time()
        }
        self._latency_window = deque(maxlen=50) # Rolling 50-event window

    def get_vitals(self) -> Dict[str, Any]:
        """Provides a snapshot of the nervous system health."""
        # Calculate velocity since last reset
        now = time.time()
        duration = now - self.vitals["last_reset"]
        if duration > 1.0: # Calculate velocity every second
            self.vitals["velocity"] = self.vitals["processed_count"] / duration
            self.vitals["processed_count"] = 0
            self.vitals["last_reset"] = now
            
        if self._latency_window:
            self.vitals["avg_latency"] = sum(self._latency_window) / len(self._latency_window)
            
        return {
            "queue_size": self.event_queue.qsize(),
            "avg_latency_ms": round(self.vitals["avg_latency"] * 1000, 2),
            "peak_latency_ms": round(self.vitals["peak_latency"] * 1000, 2),
            "events_per_sec": round(self.vitals["velocity"], 1),
            "circuit_breakers": list(self.circuit_breakers)
        }

    def subscribe(self, event_type: str, handler: Callable, sender_filter: Optional[str] = None):
        if not event_type or not isinstance(event_type, str):
            raise ValueError("event_type must be a non-empty string.")
        if not callable(handler):
            raise TypeError(f"Handler for '{event_type}' must be callable.")
        with self._sub_lock:
            subs = self.subscribers.setdefault(event_type, [])
            entry = (handler, sender_filter)
            if entry in subs:
                logger.debug("Ignoring duplicate subscription for '%s'.", event_type)
                return False
            subs.append(entry)
        handler_name = getattr(handler, "__name__", repr(handler))
        logger.info(f"👂 Subscribed: {handler_name} to '{event_type}' (Filter: {sender_filter or 'None'})")
        return True

    def unsubscribe(self, event_type: str, handler: Callable, sender_filter: Optional[str] = None) -> bool:
        with self._sub_lock:
            subs = self.subscribers.get(event_type)
            if not subs:
                return False
            entry = (handler, sender_filter)
            if entry in subs:
                subs.remove(entry)
                return True
        return False

    def emit(self, event_type: str, payload: Dict[str, Any], priority: int = 10, sender: Optional[str] = None):
        """
        Emits an event to the bus.
        priority: Lower is higher (0 = Emergency/System, 5 = Reflex, 10 = Normal, 20 = Low)
        sender: Optional name of the originating agent.
        """
        if self._stopped:
            logger.debug("Bus stopped; ignoring event '%s'.", event_type)
            return

        # Wake the system on any event
        idle_guard.heartbeat()

        # 🛡️ RE-ENTRANCY & BACKPRESSURE
        if not hasattr(_local_state, 'depth'): _local_state.depth = 0
        if _local_state.depth > 5:
            logger.warning(f"🔄 Bus: Deep recursion detected ({_local_state.depth}) on '{event_type}'. Truncating.")
            return

        # 🌊 Light Backpressure: Slow down emitter if queue is backing up
        q_size = self.event_queue.qsize()
        if q_size > self.QUEUE_STRESS_THRESHOLD:
            # Sleep slightly to throttle the producer (1ms - 50ms depending on load)
            sleep_time = min(0.001 * (q_size - self.QUEUE_STRESS_THRESHOLD), 0.05)
            time.sleep(sleep_time)

        if q_size > self.QUEUE_PANIC_THRESHOLD:
            logger.error(f"🛑 Bus: Panic threshold reached ({q_size}). Dropping event '{event_type}'.")
            return

        _local_state.depth += 1
        try:
            self._emit_internal(event_type, payload, priority, sender)
        finally:
            _local_state.depth -= 1

    def _emit_internal(self, event_type: str, payload: Dict[str, Any], priority: int, sender: Optional[str]):
        """Internal emit logic with neural safety envelope."""
        payload["_sender"] = sender
        # Standardize ID: response_id is current v4.1 standard, fallback to request_id
        res_id = payload.get("response_id") or payload.get("request_id")
        payload["response_id"] = res_id # Ensure it's present
        
        hops = payload.get("_hops", 0)
        
        if hops > self.MAX_HOPS:
            logger.warning(f"🛑 Bus: Dropping event '{event_type}' - Hop limit exceeded ({hops})")
            return
        payload["_hops"] = hops + 1
        
        # 🛡️ GLOBAL INTERRUPT: Update focus on new input
        if event_type in ["TEXT_INPUT", "VOICE_TEXT", "AUDIO_INPUT"]:
             self.latest_focus_id = res_id
             priority = 2 # Elevate input priority
             logger.info(f"⚡ Bus: Switch Focus -> {res_id}")
             
        # 🛡️ GHOST FILTER: Drop outputs from old responses (Zombie packets)
        if event_type in ["TTS_SPEAK", "RESPONSE_STREAM", "RESPONSE_FINAL", "RESPONSE_START", "SPEAK_REQUEST"]:
            if res_id and self.latest_focus_id and res_id != self.latest_focus_id:
                logger.warning(f"👻 Bus: Dropping Zombie Event '{event_type}' from old req {res_id}")
                return
        
        # 🛡️ PROTECT: Ignore re-triggering requests that are already 'DONE'
        if res_id and res_id in (self.resolved_requests | self.finalized_responses):
            if event_type in ["TEXT_INPUT", "PLAN_REQUEST", "PROCESS_INTENT"]:
                logger.info(f"🛡️ Bus Lockdown: Blocking re-trigger of resolved request {res_id}")
                return

        # 🛡️ PROTECT: Track TTS state for echo cancellation
        if event_type == "TTS_START": 
            self.is_speaking = True
            self.last_speech_time = time.time()
            priority = 1 # High priority for state changes
            
        if event_type == "TTS_END": 
            self.is_speaking = False
            priority = 1

        # SAFETY RESET: If stuck in 'speaking' mode for > 15s, force reset
        if self.is_speaking and (time.time() - getattr(self, 'last_speech_time', 0) > 15.0):
            logger.warning("⚠️ Bus Safety: Force-resetting 'is_speaking' lock (stuck > 15s)")
            self.is_speaking = False
        
        # 🛡️ RESPONSE FINALIZATION RULES
        # Rule: AGENT_RESPONSE_COMPLETE is the internal signal, INTERACTION_FINAL is the authoritative one.
        if event_type in ["RESPONSE_FINAL", "AGENT_RESPONSE_COMPLETE", "INTERACTION_FINAL"]:
            # Rule 1: Only authoritative sources (Orchestrator for INTERACTION_FINAL)
            if event_type == "INTERACTION_FINAL" and sender != "orchestrator":
                 logger.error(f"🚫 Bus Security: Agent '{sender}' is NOT allowed to finalize interactive loop.")
                 return

            if res_id and res_id in self.finalized_responses:
                # Still allow INTERACTION_FINAL to pass once
                if event_type != "INTERACTION_FINAL":
                    logger.warning(f"🚫 Bus Security: Response {res_id} already finalized. Blocking duplicate {event_type}.")
                    return
                
            if res_id and event_type == "INTERACTION_FINAL":
                logger.info(f"🏁 Bus: Interaction {res_id} finalized by {sender}.")
                self.finalized_responses.add(res_id)
                self.resolved_requests.add(res_id)
            
        # 🧠 Track knowledge for ongoing requests
        if res_id in self.response_waiters:
            if event_type == "VOICE_TEXT":
                if res_id not in self.results: self.results[res_id] = {}
                self.results[res_id]["transcription"] = payload.get("text")
            
        # 📦 PUSH TO PRIORITY QUEUE
        event_id = f"evt_{uuid.uuid4().hex[:12]}"
        safe_payload = dict(payload)
        safe_payload.setdefault("event_id", event_id)
        self.event_queue.put((priority, time.time(), {
            "event_id": event_id,
            "type": event_type,
            "payload": safe_payload,
        }))

        # 📜 HISTORY: Log event for Debug HUD
        # Optimized for speed - no deep copies, just metadata
        try:
             sender_key = sender or "system"
             # Lightweight preview string
             preview = str(payload)[:150] + "..." if len(str(payload)) > 150 else str(payload)
             self.event_history[sender_key].append({
                 "type": event_type,
                 "ts": time.time(),
                 "preview": preview,
                 "id": res_id
             })

             # 📜 Timeline
             self.global_event_timeline.append({
                  "type": event_type,
                  "ts": time.time(),
                  "preview": preview,
                  "id": res_id,
                  "sender": sender_key
             })
        except Exception:
             pass # Never fail emit due to logging

        if res_id in self.response_waiters and event_type == self.waiter_types.get(res_id):
            self.results[res_id] = payload
            self.response_waiters[res_id].set()

    async def request(self, event_type: str, payload: Dict[str, Any], response_type: str, timeout: float = 10.0) -> Optional[Dict[str, Any]]:
        res_id = f"res_{int(time.time() * 1000)}_{os.urandom(4).hex()}"
        payload["response_id"] = res_id
        payload["request_id"] = res_id # Compatibility
        
        event = threading.Event()
        self.response_waiters[res_id] = event
        self.waiter_types[res_id] = response_type
        
        self.emit(event_type, payload)
        
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = self.loop or asyncio.get_event_loop()
            
        try:
            await loop.run_in_executor(None, lambda: event.wait(timeout))
            return self.results.pop(res_id, None)
        finally:
            self.response_waiters.pop(res_id, None)
            self.waiter_types.pop(res_id, None)

    # --- DEBUGGING & HISTORY ---
    def get_event_history(self):
        """Safely retrieves event history for UI."""
        try:
            # Create a snapshot to avoid "dictionary changed size during iteration"
            # Return format: {sender: [events]}
            snapshot = {}
            for sender, history in list(self.event_history.items()):
                 snapshot[sender] = list(history)
            
            # Include global timeline
            snapshot["_global_timeline"] = list(self.global_event_timeline)
            return snapshot
        except Exception as e:
            logger.error(f"❌ History Snapshot Error: {e}")
            return {}

    def get_trace(self, trace_id: str) -> List[Dict[str, Any]]:
        """Filters the timeline to show the exact 'Life of a Request'."""
        if not trace_id: return []
        
        trace = []
        # Trace is chronological
        for evt in list(self.global_event_timeline):
            if evt.get("id") == trace_id:
                trace.append(evt)
        return trace

    def start(self):
        """Neural Activation: Spawns core processing loops cleanly (supports restart)."""
        with self._lifecycle_lock:
            if self.running:
                return
            self._stopped = False
            self.running = True
            self.watchdog_running = True
            self.loop = None
            self._queue_task = None
            # Recreate executor if previously shut down
            if self._executor_shutdown:
                self.executor = ThreadPoolExecutor(max_workers=30, thread_name_prefix="AgentWorker")
                self._executor_shutdown = False

            self._dispatch_thread = threading.Thread(
                target=self._dispatch_loop, name="BusDispatcher", daemon=True
            )
            self._dispatch_thread.start()

            self._watchdog_thread = threading.Thread(
                target=self._watchdog_loop, name="BusWatchdog", daemon=True
            )
            self._watchdog_thread.start()

            logger.info("⚡ AgentBus Active: Nervous system online.")

    def stop(self, timeout: float = 2.0):
        """Deterministic shutdown: stop intake, wake queue, cancel & await tasks, close loop."""
        with self._lifecycle_lock:
            if not self.running and self._stopped:
                return

            logger.warning("🛑 Bus: Shutdown requested.")
            self._stopped = True
            self.running = False
            self.watchdog_running = False

            # Wake _process_queue immediately via high-priority sentinel
            self.event_queue.put((0, time.time(), {"type": "__BUS_STOP__", "payload": {}}))

            loop = self.loop
            queue_task = self._queue_task
            dispatch_thread = self._dispatch_thread
            watchdog_thread = self._watchdog_thread

        if loop and loop.is_running():
            async def _graceful_shutdown():
                # 1. Wait briefly for queue processor to exit on sentinel
                if queue_task and not queue_task.done():
                    try:
                        await asyncio.wait_for(asyncio.shield(queue_task), timeout=min(timeout / 2, 1.0))
                    except (asyncio.TimeoutError, asyncio.CancelledError):
                        queue_task.cancel()
                        await asyncio.gather(queue_task, return_exceptions=True)

                # 2. Cancel and await all remaining tracked async tasks
                with self._tasks_lock:
                    pending = list(self._pending_futures)
                    self._pending_futures.clear()

                asyncio_tasks = []
                for fut in pending:
                    if isinstance(fut, asyncio.Future):
                        if not fut.done():
                            fut.cancel()
                        asyncio_tasks.append(fut)
                    elif not fut.done():
                        try:
                            fut.cancel()
                        except Exception:
                            pass

                if asyncio_tasks:
                    await asyncio.gather(*asyncio_tasks, return_exceptions=True)

                # 3. Stop the loop only after managed work is finished
                loop.stop()

            try:
                shutdown_fut = asyncio.run_coroutine_threadsafe(_graceful_shutdown(), loop)
                shutdown_fut.result(timeout=timeout)
            except Exception as exc:
                logger.warning("Bus shutdown coroutine error: %s", exc)
                if loop.is_running():
                    loop.call_soon_threadsafe(loop.stop)

        # Join background threads cleanly
        if dispatch_thread and dispatch_thread is not threading.current_thread():
            dispatch_thread.join(timeout=timeout)
        if watchdog_thread and watchdog_thread is not threading.current_thread():
            watchdog_thread.join(timeout=timeout)

        # Close loop only after dispatcher thread has exited
        if loop and not loop.is_closed() and not loop.is_running():
            try:
                loop.close()
            except Exception as exc:
                logger.warning("Bus loop close warning: %s", exc)

        # Clear stale queue entries so restart begins cleanly
        self.flush_queue()

        # Shut down worker pool cleanly
        self.executor.shutdown(wait=False, cancel_futures=True)
        self._executor_shutdown = True

        with self._lifecycle_lock:
            self.loop = None
            self._queue_task = None
            self._dispatch_thread = None
            self._watchdog_thread = None

        logger.info("🛑 Bus: Shutdown complete.")

    def _dispatch_loop(self):
        """Internal worker thread for heavy lifting and coroutine execution."""
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self.loop = loop

        self._queue_task = loop.create_task(self._process_queue())
        logger.info("⚡ AGENT_BUS: Neural loop running in background thread.")

        try:
            loop.run_forever()
        finally:
            # Ensure any remaining loop tasks are cancelled before exit
            pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))

    def _get_next_event(self, timeout: float = 0.1):
        """Returns next queue item or None on timeout (avoids unretrieved Empty exceptions)."""
        try:
            return self.event_queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def wait_for_loop(self, timeout=5.0):
        """Blocks until the background loop is ready."""
        start_time = time.time()
        while (self.loop is None or not self.loop.is_running()) and (time.time() - start_time) < timeout:
            time.sleep(0.02)
        return self.loop is not None and self.loop.is_running()

    async def _process_queue(self):
        """
        Asynchronous queue consumer with WATCHDOG Supervision & Exponential Backoff.
        Prevents death spirals and log storms.
        """
        from .kernel_state import kernel_state, SystemState # Delayed import to avoid circular dep

        consecutive_errors = 0
        MAX_BACKOFF = 30.0
        
        while self.running:
            # 🛡️ Update Watchdog: Pulse
            self.last_tick = time.time()
            
            try:
                # 🛡️ WATCHDOG: Monitor System Health 🛡️
                q_size = self.event_queue.qsize()
                try:
                    current_sys_state = kernel_state.get_state()
                except Exception as state_err:
                    logger.error(f'❌ Bus Watchdog: Failed to read Kernel State: {state_err}')
                    current_sys_state = None
                
                # 1. DEGRADED MODE (Backpressure)
                if q_size > 150 and current_sys_state != SystemState.DEGRADED:
                    logger.warning(f"⚠️ High Load ({q_size} events). Entering DEGRADED mode.")
                    self._safe_transition("DEGRADED")
                
                # 2. RECOVERY
                if q_size < 30 and current_sys_state == SystemState.DEGRADED:
                    logger.info("✅ Load Stabilized. Returning to READY.")
                    self._safe_transition("READY")

                # Unpack: (priority, timestamp, event) or None on timeout
                loop = self.loop
                if loop is None:
                    break
                prio_item = await loop.run_in_executor(None, self._get_next_event, 0.1)
                if prio_item is None:
                    await asyncio.sleep(0.01)
                    continue
                priority, timestamp, event = prio_item

                # Context info
                event_type = event.get("type", "UNKNOWN")
                if event_type == "__BUS_STOP__":
                    break

                # Reset error count on successful fetch
                consecutive_errors = 0
                res_id = event["payload"].get("response_id") or "sys_evt"

                # Latency Check
                latency = time.time() - timestamp
                self._latency_window.append(latency)
                self.vitals["processed_count"] += 1
                if latency > self.vitals["peak_latency"]:
                    self.vitals["peak_latency"] = latency

                if latency > 2.0:
                    logger.warning(f"🐢 Slow Event: '{event_type}' [ID: {res_id}] took {latency:.2f}s to process")

                # 🛡️ CIRCUIT BREAKER: Drop events if they are repeatedly failing
                if event_type in self.circuit_breakers:
                    if time.time() % 10 < 0.1: # Throttled logging
                       logging.getLogger("AGENT_BUS").warning(f"🛡️ Circuit Breaker Active: Dropping event '{event_type}'")
                    continue

                with self._sub_lock:
                    handlers = list(self.subscribers.get(event_type, []))
                for handler, sender_filter in handlers:
                    # Check if Kernel is in Panic Mode (Only allow RECOVERY handlers)
                    curr_state = kernel_state.get_state()
                    if curr_state == SystemState.ERROR:
                        if event_type not in ["SYSTEM_RECOVERING", "SYSTEM_READY", "RESET"]:
                            continue

                    if sender_filter and event["payload"].get("_sender") != sender_filter:
                        continue

                    if inspect.iscoroutinefunction(handler):
                        self._dispatch_async(handler, event["payload"], event_type)
                    else:
                        self.executor.submit(self._isolated_dispatch, handler, event["payload"], event_type)

            except queue.Empty:
                # 🧊 SLEEP GUARD: Throttle the loop if idle
                await asyncio.sleep(0.01) # Yield to event loop
                
            except Exception as e:
                consecutive_errors += 1
                
                # Exponential Backoff
                backoff_time = min(0.1 * (2 ** (consecutive_errors - 1)), MAX_BACKOFF)
                
                # Log Storm Prevention - Only log fast failures occasionally
                if consecutive_errors == 1 or consecutive_errors % 5 == 0:
                     logger.error(f"❌ Bus Loop Error ({consecutive_errors} consecutive): {e} -- Backing off for {backoff_time:.2f}s")
                
                # Sleep to prevent burning CPU
                await asyncio.sleep(backoff_time)
                
                # Safety Valve: Emergency State
                if consecutive_errors > 10:
                     logger.critical("🚨 BUS FAILURE: Too many consecutive errors. Putting Global System in ERROR state.")
                     self._safe_transition("ERROR")

    def _watchdog_loop(self):
        """
        Independent thread that monitors the health of the neural loop.
        Does not use asyncio to ensure it survives event loop stalls.
        """
        STALL_THRESHOLD = 5.0 # Seconds
        RECOVERY_TIMEOUT = 30.0 # Seconds
        
        logger.info("🛡️ AgentBus Watchdog: Monitoring enabled.")
        
        while self.watchdog_running:
            time.sleep(1.0)
            
            # Check if processing has stalled
            elapsed = time.time() - self.last_tick
            
            if elapsed > STALL_THRESHOLD:
                # 🚨 POTENTIAL STALL DETECTED 🚨
                # Only warn if the queue is actually NOT empty (otherwise it's just idling)
                if self.event_queue.qsize() > 0:
                    logger.error(f"🚨 BUS STALL DETECTED: No activity for {elapsed:.1f}s. Attempting graceful recovery.")
                    
                    # 1. Emit warning to UI if possible
                    self._safe_transition("DEGRADED")
                    
                    # 2. Safety Valve: Reset logic if stuck too long
                    if elapsed > RECOVERY_TIMEOUT:
                        logger.critical("🚨 BUS DEADLOCK: Recovery timeout exceeded. Flushing queue to prevent system hang.")
                        self.flush_queue()
                        # Force a "pulse" to reset the timer
                        self.last_tick = time.time() 
                        self._safe_transition("ERROR")

    def flush_queue(self):
        """Panic Button: Wipes pending events."""
        with self.event_queue.mutex:
            self.event_queue.queue.clear()
        logger.warning("🧹 AgentBus Flushed.")

    def _record_handler_failure(self, handler: Callable, event_type: str, exc: Exception):
        handler_name = getattr(handler, "__name__", repr(handler))
        logger.error(f"❌ Handler '{handler_name}' failed on '{event_type}': {exc}")
        with self.failure_lock:
            count = self.failure_tracker.get(event_type, 0) + 1
            self.failure_tracker[event_type] = count
            if count >= self.FAILURE_THRESHOLD and event_type not in self.circuit_breakers:
                self.circuit_breakers.add(event_type)
                logger.critical(
                    f"🛑 CIRCUIT BREAKER TRIGGERED: Event '{event_type}' failed {count} times. Isolation mode active."
                )
                self._safe_transition("DEGRADED")

    def _dispatch_async(self, handler: Callable, payload: Dict[str, Any], event_type: str):
        """Executes an async coroutine handler safely on the bus event loop with isolation."""
        if self._stopped or not self.loop or not self.loop.is_running():
            return

        async def _runner():
            start_ts = time.time()
            try:
                await handler(payload)
                elapsed = time.time() - start_ts
                if elapsed > 1.0:
                    handler_name = getattr(handler, "__name__", repr(handler))
                    logger.warning(f"🐢 Async handler '{handler_name}' blocked for {elapsed:.2f}s on '{event_type}'")
            except asyncio.CancelledError:
                logger.debug("Async handler cancelled on '%s'.", event_type)
                raise
            except Exception as exc:
                self._record_handler_failure(handler, event_type, exc)

        fut = self.loop.create_task(_runner())
        with self._tasks_lock:
            self._pending_futures.add(fut)
        fut.add_done_callback(lambda f: self._untrack_future(f))

    def _untrack_future(self, fut):
        with self._tasks_lock:
            self._pending_futures.discard(fut)

    def _isolated_dispatch(self, handler: Callable, payload: Dict[str, Any], event_type: str):
        """Executes a synchronous handler with exception isolation and timing monitor."""
        start_ts = time.time()
        try:
            result = handler(payload)
            # Safety net: if a sync wrapper returned a coroutine object, schedule it safely.
            if inspect.iscoroutine(result):
                if self.loop and self.loop.is_running() and not self._stopped:
                    fut = asyncio.run_coroutine_threadsafe(result, self.loop)
                    with self._tasks_lock:
                        self._pending_futures.add(fut)
                    fut.add_done_callback(lambda f: self._untrack_future(f))
                else:
                    result.close()
                return
            elapsed = time.time() - start_ts
            if elapsed > 1.0:
                handler_name = getattr(handler, "__name__", repr(handler))
                logger.warning(f"🐢 Handler '{handler_name}' blocked for {elapsed:.2f}s on '{event_type}'")
        except Exception as e:
            self._record_handler_failure(handler, event_type, e)


    def _safe_transition(self, state_name: str):
        """AUTHORITATIVE STATE TRANSITION: Ensures the bus never crashes on bad state calls."""
        try:
            from .kernel_state import kernel_state, SystemState
            target = getattr(SystemState, state_name, None)
            if target:
                kernel_state.set_state(target)
            else:
                logging.getLogger("AGENT_BUS").error(f'⚠️ Bus: Attempted transition to UNDEFINED state "{state_name}". Ignored.')
        except Exception as e:
            logging.getLogger("AGENT_BUS").error(f'❌ Bus State Crash Prevention triggered: {e}')

# Singleton Instance for system-wide access
bus_instance = AgentBus()
