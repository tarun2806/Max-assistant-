import time
import logging

logger = logging.getLogger("IDLE_CONTROLLER")

class IdleController:
    """
    MAX OS v3.7 Idle Controller (The Sleep Guard)
    Responsibility: Monitors system activity and enforces micro-sleeps to save CPU.
    """
    def __init__(self, idle_threshold=2.0):
        self.last_activity = time.time()
        self.idle_threshold = idle_threshold
        self.is_active = True

    def heartbeat(self):
        """Called by any agent performing a real task."""
        self.last_activity = time.time()

    def should_sleep(self) -> bool:
        """True if no activity has occurred within the threshold."""
        return (time.time() - self.last_activity) > self.idle_threshold

    def micro_sleep(self):
        """Enforces a context-switch sleep if idle."""
        if self.should_sleep():
            # Context switch to lower CPU pressure, tuned for responsiveness
            time.sleep(0.02)
        else:
            # Minimal sleep to prevent 100% core usage
            time.sleep(0.0001)

# Singleton Instance
idle_guard = IdleController()
