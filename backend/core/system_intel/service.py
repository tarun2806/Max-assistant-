from __future__ import annotations

import logging
import threading
import time
from typing import Any, Dict, List, Optional

from core.system_intel.apps import AppAwarenessService
from core.system_intel.events import SystemEventDetector
from core.system_intel.hardware import HardwareMonitor
from core.system_intel.models import EventSeverity, SystemIntelPreferences
from core.system_intel.notifications import NotificationService

logger = logging.getLogger("SYSTEM_INTEL_SERVICE")

_NOTIFY_EVENT_TYPES = {
    "battery_low",
    "low_storage",
    "high_memory_pressure",
    "high_cpu_sustained",
}

_SYSTEM_QUERY_KEYWORDS = (
    "memory", "ram", "storage", "disk", "space", "battery", "charging",
    "power", "cpu", "active app", "frontmost", "running app", "which app",
    "what app", "open app", "uptime", "macos", "thermal", "system info",
)


def _fmt_bytes(num: Optional[int]) -> str:
    if num is None:
        return "unavailable"
    gib = num / (1024 ** 3)
    return f"{gib:.1f} GB"


class SystemIntelligenceService:
    """
    Coordinates hardware monitoring, app awareness, event detection,
    and local notifications with explicit privacy controls and owned lifecycle.
    """

    def __init__(
        self,
        hardware: Optional[HardwareMonitor] = None,
        apps: Optional[AppAwarenessService] = None,
        events: Optional[SystemEventDetector] = None,
        notifications: Optional[NotificationService] = None,
        preferences: Optional[SystemIntelPreferences] = None,
    ):
        self._lock = threading.RLock()
        self.hardware = hardware or HardwareMonitor()
        self.apps = apps or AppAwarenessService()
        self.events = events or SystemEventDetector()
        self.notifications = notifications or NotificationService()
        self._prefs = preferences or SystemIntelPreferences()

        self._running = False
        self._stop_event = threading.Event()
        self._worker: Optional[threading.Thread] = None
        self._last_sample_ts: float = 0.0
        self._last_error: Optional[str] = None
        self._last_overview: Optional[Dict[str, Any]] = None

    def get_preferences(self) -> Dict[str, Any]:
        with self._lock:
            return self._prefs.to_dict()

    def update_preferences(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        should_start = False
        should_stop = False
        with self._lock:
            bool_fields = (
                "hardware_monitoring_enabled",
                "app_awareness_enabled",
                "window_titles_enabled",
                "background_monitoring_enabled",
            )
            for field in bool_fields:
                if field in updates and isinstance(updates[field], bool):
                    setattr(self._prefs, field, updates[field])
            if "sample_interval_s" in updates and isinstance(updates["sample_interval_s"], (int, float)):
                self._prefs.sample_interval_s = max(5.0, min(300.0, float(updates["sample_interval_s"])))
            if "cpu_high_threshold_percent" in updates and isinstance(updates["cpu_high_threshold_percent"], (int, float)):
                self._prefs.cpu_high_threshold_percent = max(20.0, min(100.0, float(updates["cpu_high_threshold_percent"])))
            if "memory_high_threshold_percent" in updates and isinstance(updates["memory_high_threshold_percent"], (int, float)):
                self._prefs.memory_high_threshold_percent = max(20.0, min(100.0, float(updates["memory_high_threshold_percent"])))
            if "storage_low_threshold_percent" in updates and isinstance(updates["storage_low_threshold_percent"], (int, float)):
                self._prefs.storage_low_threshold_percent = max(1.0, min(50.0, float(updates["storage_low_threshold_percent"])))
            if "battery_low_threshold_percent" in updates and isinstance(updates["battery_low_threshold_percent"], (int, float)):
                self._prefs.battery_low_threshold_percent = max(5.0, min(50.0, float(updates["battery_low_threshold_percent"])))

            if "background_monitoring_enabled" in updates:
                if self._prefs.background_monitoring_enabled:
                    should_start = True
                else:
                    should_stop = True
            result = self._prefs.to_dict()

        if should_start:
            self.start()
        elif should_stop:
            self.stop()
        return result

    def start(self) -> bool:
        """Starts the single bounded background monitoring thread idempotently."""
        with self._lock:
            if self._running and self._worker is not None and self._worker.is_alive():
                return True
            self._stop_event.clear()
            self._running = True
            self._prefs.background_monitoring_enabled = True
            self._worker = threading.Thread(
                target=self._loop,
                name="SystemIntelMonitor",
                daemon=True,
            )
            self._worker.start()
            return True

    def stop(self, timeout: float = 2.0) -> bool:
        """Stops background collection cleanly and waits with bounded timeout."""
        with self._lock:
            self._running = False
            self._prefs.background_monitoring_enabled = False
            self._stop_event.set()
            worker = self._worker

        if worker is None:
            return True
        if worker is threading.current_thread():
            return False

        worker.join(timeout=timeout)
        stopped = not worker.is_alive()
        if stopped:
            with self._lock:
                if self._worker is worker:
                    self._worker = None
        return stopped

    def is_running(self) -> bool:
        with self._lock:
            return self._running and self._worker is not None and self._worker.is_alive()

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.sample_once(force=True)
            except Exception as exc:
                with self._lock:
                    self._last_error = f"{type(exc).__name__}"
                logger.warning("SystemIntelMonitor sample error: %s", type(exc).__name__)
            with self._lock:
                interval = self._prefs.sample_interval_s
            if self._stop_event.wait(timeout=interval):
                break

    def sample_once(self, force: bool = False) -> Dict[str, Any]:
        now = time.time()
        with self._lock:
            prefs = SystemIntelPreferences(**self._prefs.to_dict())

        hw: Optional[Dict[str, Any]] = None
        apps_dict: Optional[Dict[str, Any]] = None
        emitted_events: List[Dict[str, Any]] = []

        if prefs.hardware_monitoring_enabled:
            hw = self.hardware.snapshot(force=force)
            for evt in self.events.evaluate_hardware(hw, prefs, now=now):
                emitted_events.append(evt.to_dict())
                if evt.event_type in _NOTIFY_EVENT_TYPES and evt.severity in (EventSeverity.WARNING, EventSeverity.CRITICAL):
                    self.notifications.notify(
                        title=f"MAX System Alert",
                        message=evt.summary,
                        category=evt.category,
                        severity=evt.severity,
                        dedupe_key=evt.event_type,
                        now=now,
                    )

        if prefs.app_awareness_enabled:
            app_snap = self.apps.snapshot(window_titles_enabled=prefs.window_titles_enabled)
            apps_dict = app_snap.to_dict()
            for evt in self.events.evaluate_apps(app_snap, now=now):
                emitted_events.append(evt.to_dict())

        overview = {
            "timestamp": now,
            "monitoring_active": self.is_running(),
            "stale": False,
            "hardware": hw,
            "applications": apps_dict,
            "recent_events": self.events.recent_events(limit=20),
            "preferences": prefs.to_dict(),
            "last_error": self._last_error,
        }
        with self._lock:
            self._last_sample_ts = now
            self._last_overview = overview
            self._last_error = None
        return overview

    def get_overview(self, force: bool = False) -> Dict[str, Any]:
        now = time.time()
        with self._lock:
            prefs = self._prefs
            cached = self._last_overview
            last_ts = self._last_sample_ts
            interval = prefs.sample_interval_s

        if force or cached is None:
            return self.sample_once(force=force)

        stale = (now - last_ts) > (interval * 2.0)
        return {
            **cached,
            "monitoring_active": self.is_running(),
            "stale": stale,
            "age_s": round(max(0.0, now - last_ts), 1),
        }

    def status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "available": True,
                "monitoring_active": self.is_running(),
                "last_sample_ts": self._last_sample_ts or None,
                "last_error": self._last_error,
                "preferences": self._prefs.to_dict(),
                "notification_preferences": self.notifications.get_preferences(),
            }

    @staticmethod
    def is_system_query(text: Optional[str]) -> bool:
        if not text or not isinstance(text, str):
            return False
        low = text.lower()
        return any(kw in low for kw in _SYSTEM_QUERY_KEYWORDS)

    def format_context_for_query(self, text: str) -> str:
        """
        Builds concise, strictly factual, timestamped context for MAX cognition.
        Never fabricates missing measurements or leaks unnecessary system details.
        """
        if not self.is_system_query(text):
            return ""
        overview = self.get_overview(force=False)
        ts = overview.get("timestamp")
        stale = overview.get("stale", False)
        lines = [
            f"HOST SYSTEM SNAPSHOT (ts={ts:.0f}, stale={stale}; do not fabricate unavailable fields):"
        ]
        hw = overview.get("hardware") or {}
        if hw:
            cpu = hw.get("cpu") or {}
            mem = hw.get("memory") or {}
            storage = hw.get("storage") or {}
            batt = hw.get("battery") or {}
            if cpu.get("available"):
                lines.append(f"- CPU: {cpu.get('percent')}% used ({cpu.get('logical_cores')} logical cores)")
            else:
                lines.append("- CPU: unavailable")
            if mem.get("available"):
                lines.append(
                    f"- Memory: {_fmt_bytes(mem.get('available_bytes'))} available of "
                    f"{_fmt_bytes(mem.get('total_bytes'))} ({mem.get('percent')}% used, pressure={mem.get('pressure') or 'unavailable'})"
                )
            else:
                lines.append("- Memory: unavailable")
            if storage.get("available"):
                lines.append(
                    f"- Storage ({storage.get('mount')}): {_fmt_bytes(storage.get('free_bytes'))} free of "
                    f"{_fmt_bytes(storage.get('total_bytes'))} ({storage.get('free_percent')}% free, low_warning={storage.get('low_warning')})"
                )
            else:
                lines.append("- Storage: unavailable")
            if batt.get("available"):
                lines.append(
                    f"- Battery: {batt.get('percent')}% (charging={batt.get('charging')}, power_source={batt.get('power_source')})"
                )
            else:
                lines.append(f"- Battery: unavailable ({batt.get('reason') or 'no battery detected'})")

        apps = overview.get("applications") or {}
        if apps.get("available"):
            front = apps.get("frontmost")
            if front:
                lines.append(f"- Active app: {front.get('name')} ({front.get('bundle_id') or 'no bundle id'})")
            names = [a.get("name") for a in (apps.get("running") or [])[:15] if a.get("name")]
            if names:
                lines.append(f"- Running apps ({apps.get('running_count')}): {', '.join(names)}")
        else:
            lines.append("- Applications: unavailable or disabled")
        return "\n".join(lines)


_shared_service: Optional[SystemIntelligenceService] = None
_shared_lock = threading.Lock()


def get_system_intelligence() -> SystemIntelligenceService:
    global _shared_service
    with _shared_lock:
        if _shared_service is None:
            _shared_service = SystemIntelligenceService()
        return _shared_service
