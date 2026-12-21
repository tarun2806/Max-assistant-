import logging
import time
from typing import Dict, Any
from core.agent_bus import AgentBus
from core.kernel_state import kernel_state, SystemState

logger = logging.getLogger("SELF_DIAGNOSIS")

class SelfDiagnosisAgent:
    """
    MAX OS v4.0 Self-Diagnosis Agent (Immune System)
    Responsibility: Passive health monitoring and anomaly detection.
    
    This agent is READ-ONLY. It monitors system wide telemetry 
    and emits health reports but never modifies state directly.
    """
    def __init__(self, bus: AgentBus):
        self.bus = bus
        self.active = True
        self.interval = 5.0  # Check every 5 seconds
        self.abnormal_thresholds = {
            "error_rate": 5,      # errors per interval
            "queue_depth": 50,    # pending events
            "latency": 2.0        # seconds
        }
        
        # Subscribe to hear the heartbeat of the system
        self.bus.subscribe("SYSTEM_BOOT", self.start_monitoring)
        self.bus.subscribe("STOP_DIAGNOSIS", self.stop_monitoring)
        self.bus.subscribe("AGENT_HEARTBEAT", self._track_heartbeat)
        self.bus.subscribe("DIAGNOSTIC_QUERY", self.handle_diagnostic_request)
        
        # Internal tracking
        self.agent_heartbeats = {} # agent_name -> timestamp
        self.last_check = time.time()
        
        # Start passive polling loop (simulated via heartbeat for now)
        # In a real async loop this would be a separate task
        
    def start_monitoring(self, payload: Dict[str, Any]):
        self.active = True
        logger.info("🩺 SelfDiagnosis: Monitoring Online.")

    def stop_monitoring(self, payload: Dict[str, Any]):
        self.active = False
        logger.info("🩺 SelfDiagnosis: Monitoring Offline.")

    def _track_heartbeat(self, payload: Dict[str, Any]):
        agent = payload.get("agent")
        if agent:
             self.agent_heartbeats[agent] = time.time()

    def perform_health_check(self):
        """
        Runs a deep neural scan of system vitals.
        """
        if not self.active: return
        
        vitals = self.bus.get_vitals()
        
        report = {
            "timestamp": time.time(),
            "kernel_state": kernel_state.get_state().value,
            "metrics": vitals,
            "anomalies": [],
            "status": "STABLE",
            "summary": "Nervous system operating within optimal parameters."
        }
        
        # 1. Check Neural Velocity (Event Storm Detection)
        if vitals["events_per_sec"] > 50:
             report["anomalies"].append(f"High Sensory Velocity: {vitals['events_per_sec']} eps")
             report["status"] = "STRESSED"
             report["summary"] = "Incoming sensory data is approaching bandwidth limits."

        # 2. Check Synaptic Latency (Cognitive Lag)
        if vitals["avg_latency_ms"] > 500: # > 0.5s lag
             report["anomalies"].append(f"Cognitive Lag: {vitals['avg_latency_ms']}ms avg")
             report["status"] = "DEGRADED"
             report["summary"] = "Neural processing is lagging. Response times may be affected."

        # 3. Check Circuit Breakers (Subsystem Failure)
        if vitals["circuit_breakers"]:
             report["status"] = "DEGRADED"
             report["anomalies"].append(f"Isolated Circuits: {vitals['circuit_breakers']}")
             report["summary"] = f"Warning: {len(vitals['circuit_breakers'])} neural paths have been isolated due to repeated fault."

        # 4. Check Kernel Safety
        if kernel_state.get_state() == SystemState.ERROR:
            report["status"] = "CRITICAL"
            report["summary"] = "Kernel Panic: Absolute system failure detected."

        # Emit Report periodically regardless of status, but log only anomalies
        current_time = time.time()
        if report["status"] != "STABLE" or (current_time - getattr(self, '_last_report_time', 0) > 30.0):
             if report["status"] != "STABLE":
                 logger.warning(f"🩺 Diagnosis: {report['status']} - {report['summary']}")
             
             self.bus.emit("HEALTH_REPORT", report)
             self._last_report_time = current_time

    def handle_diagnostic_request(self, payload: Dict[str, Any]):
        """Provides a plain-text explanation of system health for CognitionAgent."""
        req_id = payload.get("request_id")
        vitals = self.bus.get_vitals()
        curr_state = kernel_state.get_state().value
        
        # Generate conversational summary
        if curr_state == "READY":
            text = f"Systems are nominal, Sir. Event velocity is {vitals['events_per_sec']} eps with a clean {vitals['avg_latency_ms']}ms latency."
        elif curr_state == "DEGRADED":
            text = "I am currently in Degraded Mode. "
            if vitals['avg_latency_ms'] > 500:
                text += f"Cognitive latency has spiked to {vitals['avg_latency_ms']}ms. "
            if vitals['queue_size'] > 100:
                text += f"The event queue is backing up with {vitals['queue_size']} pending signals. "
            if vitals['circuit_breakers']:
                text += f"I've also isolated the following faulty paths: {', '.join(vitals['circuit_breakers'])}."
        else:
            text = f"System state is {curr_state}. Vitals: {vitals['events_per_sec']} eps / {vitals['avg_latency_ms']}ms lag."

        self.bus.emit("DIAGNOSTIC_RESULT", {
            "text": text,
            "request_id": req_id
        })

    def heartbeat(self):
        """
        Tick for the diagnosis agent itself.
        """
        self.bus.emit("AGENT_HEARTBEAT", {"agent": "self_diagnosis"})
        
        # Rate limit checks
        if time.time() - self.last_check > self.interval:
            self.perform_health_check()
            self.last_check = time.time()
