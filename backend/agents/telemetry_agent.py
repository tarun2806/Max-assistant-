import logging
import psutil
import time
from typing import Dict, Any
from core.agent_bus import AgentBus
from core.idle_controller import idle_guard

logger = logging.getLogger("TELEMETRY_AGENT")

class TelemetryAgent:
    """
    MAX OS v3.0 Telemetry Agent
    Monitors system vitals (CPU, RAM, Uptime) and broadcasts them periodically.
    """
    def __init__(self, bus: AgentBus):
        self.bus = bus
        self.start_time = time.time()
        self.running = False

    def start(self):
        if self.running:
            return self
        self.running = True
        import threading
        threading.Thread(target=self._poll_loop, name="TelemetryPoll", daemon=True).start()
        logger.info("📊 TelemetryAgent: Polling active.")
        return self

    def stop(self):
        self.running = False

    def _poll_loop(self):
        from core.kernel_state import kernel_state, SystemState
        
        cycle_count = 0
        while self.running:
            current_state = kernel_state.get_state()
            
            # 🧊 ADAPTIVE Polling: Fast (10s) when Busy, Slow (60s) when Idle
            # 🛡️ Backpressure: Force 15s min if DEGRADED
            if current_state == SystemState.DEGRADED:
                poll_interval = 20
            elif current_state in [SystemState.THINKING, SystemState.EXECUTING]:
                poll_interval = 10 
            elif current_state == SystemState.READY:
                poll_interval = 30
            else:
                poll_interval = 60
                
            # Deep Sleep Guard
            if idle_guard.should_sleep():
                poll_interval = 120

            time.sleep(poll_interval)
            
            cycle_count += 1
            # 3. Batch non-critical metrics (Uptime/Battery) every 4th cycle
            include_extended = (cycle_count % 4 == 0)
            
            self.poll(include_extended=include_extended, is_degraded=(current_state == SystemState.DEGRADED))
            
            if cycle_count % 6 == 0: # 1-6 minute heartbeat
                self.heartbeat()
        
    def poll(self, include_extended: bool = True, is_degraded: bool = False):
        """Captures system vitals with Tiered Emission Logic."""
        # TIER 1: Critical (CPU/RAM/Bus) - Always Emitted
        stats = {
            "cpu_percent": psutil.cpu_percent(),
            "ram_percent": psutil.virtual_memory().percent,
            "bus_vitals": self.bus.get_vitals(),
            "timestamp": time.time()
        }
        
        # TIER 2: Non-Critical (Uptime/Battery) - Batched/Suppressed
        if include_extended and not is_degraded:
            stats["uptime"] = int(time.time() - self.start_time)
            battery = psutil.sensors_battery()
            if battery:
                stats["battery"] = {
                    "percent": battery.percent,
                    "power_plugged": battery.power_plugged
                }
        
        self.bus.emit("TELEMETRY_UPDATE", stats)

    def stop(self):
        self.running = False
        logger.info("📊 TelemetryAgent: Stopping poll loop.")

    def heartbeat(self):
        """Emits a lightweight heartbeat to confirm backend is alive."""
        self.bus.emit("TELEMETRY_HEARTBEAT", {
            "agent": "telemetry_agent",
            "timestamp": time.time()
        })
