from typing import Union, Optional, List
from enum import Enum
import logging
import threading
import time

logger = logging.getLogger("KERNEL_STATE")

class SystemState(str, Enum):
    """
    Authoritative System States for MAX OS v4.2.
    Standardized to uppercase strings for consistent cross-layer telemetry.
    """
    # 1. Lifecycle States
    BOOTING = "BOOTING"           # Kernel initialization
    CONNECTING = "CONNECTING"     # Neural Bridge / Auth handshake
    READY = "READY"               # Fully operational
    IDLE = "IDLE"                 # Operational but awaiting input
    
    # 2. Operational States
    THINKING = "THINKING"         # Cognition/LLM processing
    EXECUTING = "EXECUTING"       # Skill/Motor execution
    
    # 3. Resilience States
    DEGRADED = "DEGRADED"         # Stress/Partial failure (Backpressure active)
    RECOVERING = "RECOVERING"     # Post-error stabilization
    ERROR = "ERROR"               # Critical failure 
    
    # 4. Terminal States
    SHUTTING_DOWN = "SHUTTING_DOWN"
    DIAGNOSTIC = "DIAGNOSTIC"     # Maintenance mode (Read-Only)

class KernelStateManager:
    """
    State Synchronizer for MAX OS.
    Enforces strict transition logic and hysteresis to prevent UI thrashing.
    """
    _instance = None
    _lock = threading.Lock()
    
    # 🛡️ VALID TRANSITION MATRIX
    # Key: Current State -> Value: Set of allowed Next States
    VALID_TRANSITIONS = {
        SystemState.BOOTING: {SystemState.CONNECTING, SystemState.ERROR},
        SystemState.CONNECTING: {SystemState.READY, SystemState.DEGRADED, SystemState.ERROR},
        SystemState.READY: {SystemState.IDLE, SystemState.THINKING, SystemState.EXECUTING, SystemState.DEGRADED, SystemState.ERROR, SystemState.SHUTTING_DOWN, SystemState.DIAGNOSTIC},
        SystemState.IDLE: {SystemState.THINKING, SystemState.EXECUTING, SystemState.DEGRADED, SystemState.ERROR, SystemState.SHUTTING_DOWN},
        SystemState.THINKING: {SystemState.EXECUTING, SystemState.READY, SystemState.IDLE, SystemState.DEGRADED, SystemState.ERROR},
        SystemState.EXECUTING: {SystemState.READY, SystemState.IDLE, SystemState.THINKING, SystemState.DEGRADED, SystemState.ERROR},
        SystemState.DEGRADED: {SystemState.READY, SystemState.RECOVERING, SystemState.ERROR},
        SystemState.RECOVERING: {SystemState.READY, SystemState.DEGRADED, SystemState.ERROR},
        SystemState.ERROR: {SystemState.RECOVERING, SystemState.BOOTING},
        SystemState.DIAGNOSTIC: {SystemState.READY, SystemState.ERROR},
        SystemState.SHUTTING_DOWN: {SystemState.BOOTING} # Emergency restart
    }
    
    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super(KernelStateManager, cls).__new__(cls)
                cls._instance.current_state = SystemState.BOOTING
                cls._instance.subscribers = []
                cls._instance.state_history = []
                cls._instance._last_state_change = time.time()
                # 🛡️ Dwell times for hysteresis stabilization
                cls._instance.dwell_times = {
                    SystemState.DEGRADED: 3.0,
                    SystemState.RECOVERING: 2.0,
                    SystemState.READY: 1.0,
                    SystemState.IDLE: 0.5
                }
        return cls._instance

    def set_state(self, state: Union[SystemState, str]):
        """
        Transitions the system state with Validation, Hysteresis, and Logging.
        """
        # 1. Resolve to Enum member
        target_state = state if isinstance(state, SystemState) else self.resolve_state(str(state))
        
        if not target_state:
            logger.error(f"❌ KERNEL: Rejected invalid state transition -> {state}")
            return

        # 2. Identity Check (Reduncancy)
        if self.current_state == target_state:
            return
            
        now = time.time()
        with self._lock:
            # 3. Transition Guard (Static Validation)
            # Rule: ERROR is always allowed from any state
            allowed_next = self.VALID_TRANSITIONS.get(self.current_state, set())
            if target_state not in allowed_next and target_state != SystemState.ERROR:
                logger.warning(f"🛡️ KERNEL: Blocked Illegal Transition [{self.current_state} -> {target_state}]")
                return

            # 4. Hysteresis Guard (Temporal Validation)
            elapsed = now - self._last_state_change
            min_dwell = self.dwell_times.get(self.current_state, 0.25)
            
            if elapsed < min_dwell and target_state != SystemState.ERROR:
                # Ignore rapid transitions to prevent UI flicker/thrashing
                return

            # 5. Commit Transition
            old_state = self.current_state
            self.current_state = target_state
            self._last_state_change = now
            
            # 6. High-Visibility Audit Logging
            log_msg = f'🔄 KERNEL_STATE: {old_state} -> {target_state}'
            if target_state == SystemState.ERROR:
                logger.critical(log_msg)
            elif target_state == SystemState.DEGRADED:
                logger.warning(log_msg)
            else:
                logger.info(log_msg)
                
            self.state_history.append((now, old_state, target_state))
            if len(self.state_history) > 50:
                self.state_history.pop(0)

        # 7. Notify Listeners (Async Bridge, Bus, UI)
        self._notify()

    def resolve_state(self, state_str: str) -> Optional[SystemState]:
        """Safely maps absolute strings or partials to SystemState members."""
        if not state_str: return None
        try:
            # Handle direct Enum member mapping
            clean_name = state_str.upper().strip().replace("SYSTEMSTATE.", "")
            return SystemState[clean_name]
        except (KeyError, ValueError, AttributeError):
            # Fuzzy match fallback (e.g. "ready" -> SystemState.READY)
            for member in SystemState:
                if member.value == clean_name:
                    return member
            return None

    def get_state(self) -> SystemState:
        return self.current_state

    def subscribe(self, callback):
        """Standard pub-sub for system-wide state observers."""
        if callback not in self.subscribers:
            self.subscribers.append(callback)
            # Synchronous immediate update for parity
            try:
                callback(self.current_state)
            except Exception:
                pass

    def _notify(self):
        """Triggers all observers on state change. Exception isolated."""
        for callback in self.subscribers[:]:
            try:
                callback(self.current_state)
            except Exception as e:
                logger.error(f"❌ KERNEL: Observer crash during notify -> {e}")

kernel_state = KernelStateManager()
