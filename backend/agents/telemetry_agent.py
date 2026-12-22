import logging
import threading
import time
from typing import Optional

import psutil

from core.agent_bus import AgentBus
from core.idle_controller import idle_guard

logger = logging.getLogger("TELEMETRY_AGENT")


class TelemetryAgent:
    """
    MAX OS Telemetry Agent.
    Monitors system vitals (CPU, RAM, Uptime) with owned worker thread lifecycle.
    """

    def __init__(self, bus: AgentBus):
        self.bus = bus
        self.start_time = time.time()
        self.running = False
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self):
        """Starts the polling worker idempotently; prevents duplicate threads."""
        with self._lock:
            if self.running and self._thread is not None and self._thread.is_alive():
                return self
            self._stop_event.clear()
            self.running = True
            self._thread = threading.Thread(
                target=self._poll_loop, name="TelemetryPoll", daemon=True
            )
            self._thread.start()
        logger.info("📊 TelemetryAgent: Polling active.")
        return self

    def stop(self, timeout: float = 2.0) -> bool:
        """
        Signals the polling worker to exit and joins it with a bounded timeout.
        Returns True if the worker has stopped cleanly, False if still alive.
        Safe to call repeatedly and from within the worker thread itself.
        """
        with self._lock:
            if not self.running and self._thread is None:
                return True
            self.running = False
            self._stop_event.set()
            thread = self._thread

        if thread is None:
            return True

        if thread is threading.current_thread():
            logger.warning("TelemetryAgent: stop() called from polling thread; deferring join.")
            return False

        thread.join(timeout=timeout)
        stopped = not thread.is_alive()
        if stopped:
            with self._lock:
                if self._thread is thread:
                    self._thread = None
            logger.info("📊 TelemetryAgent: Poll loop stopped cleanly.")
        else:
            logger.warning("TelemetryAgent: Poll thread did not exit within %.2fs.", timeout)
        return stopped

    def is_alive(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def _compute_poll_interval(self) -> float:
        from core.kernel_state import SystemState, kernel_state

        current_state = kernel_state.get_state()
        if current_state == SystemState.DEGRADED:
            poll_interval = 20
        elif current_state in (SystemState.THINKING, SystemState.EXECUTING):
            poll_interval = 10
        elif current_state == SystemState.READY:
            poll_interval = 30
        else:
            poll_interval = 60

        if idle_guard.should_sleep():
            poll_interval = 120
        return poll_interval

    def _poll_loop(self):
        from core.kernel_state import SystemState, kernel_state

        cycle_count = 0
        while self.running and not self._stop_event.is_set():
            poll_interval = self._compute_poll_interval()
            # Interruptible sleep so stop() wakes the worker immediately
            if self._stop_event.wait(timeout=poll_interval):
                break
            if not self.running or self._stop_event.is_set():
                break

            cycle_count += 1
            include_extended = (cycle_count % 4 == 0)
            is_degraded = kernel_state.get_state() == SystemState.DEGRADED
            self.poll(include_extended=include_extended, is_degraded=is_degraded)

            if cycle_count % 6 == 0 and self.running and not self._stop_event.is_set():
                self.heartbeat()

    def poll(self, include_extended: bool = True, is_degraded: bool = False):
        """Captures system vitals and emits TELEMETRY_UPDATE if still active."""
        if not self.running or self._stop_event.is_set():
            return

        stats = {
            "cpu_percent": psutil.cpu_percent(),
            "ram_percent": psutil.virtual_memory().percent,
            "bus_vitals": self.bus.get_vitals(),
            "timestamp": time.time(),
        }

        if include_extended and not is_degraded:
            stats["uptime"] = int(time.time() - self.start_time)
            battery = psutil.sensors_battery()
            if battery:
                stats["battery"] = {
                    "percent": battery.percent,
                    "power_plugged": battery.power_plugged,
                }

        if self.running and not self._stop_event.is_set():
            self.bus.emit("TELEMETRY_UPDATE", stats)

    def heartbeat(self):
        """Emits a lightweight heartbeat if still active."""
        if not self.running or self._stop_event.is_set():
            return
        self.bus.emit("TELEMETRY_HEARTBEAT", {
            "agent": "telemetry_agent",
            "timestamp": time.time(),
        })
