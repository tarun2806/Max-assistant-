from __future__ import annotations

import threading
import time
import uuid
from collections import deque
from typing import Any, Deque, Dict, List, Optional, Tuple

from core.system_intel.models import (
    AppSnapshot,
    EventBasis,
    EventSeverity,
    SystemEvent,
    SystemIntelPreferences,
)


class SystemEventDetector:
    """
    Detects meaningful system events with deduplication, cooldowns, and
    sustained-threshold logic. Clearly marks observed vs inferred events.
    """

    def __init__(self, max_events: int = 100, event_cooldown_s: float = 60.0):
        self._lock = threading.Lock()
        self._events: Deque[SystemEvent] = deque(maxlen=max(10, max_events))
        self._event_cooldown_s = max(0.0, float(event_cooldown_s))
        self._last_emitted: Dict[Tuple[str, str], float] = {}

        self._prev_apps: Optional[Dict[str, str]] = None
        self._prev_frontmost: Optional[str] = None
        self._prev_charging: Optional[bool] = None
        self._prev_connected: Optional[bool] = None
        self._prev_hw_available: Optional[bool] = None
        self._high_cpu_streak: int = 0

    def _emit(
        self,
        now: float,
        event_type: str,
        category: str,
        severity: EventSeverity,
        basis: EventBasis,
        summary: str,
        dedupe_key: str = "",
        details: Optional[Dict[str, Any]] = None,
        bypass_cooldown: bool = False,
    ) -> Optional[SystemEvent]:
        key = (event_type, dedupe_key)
        if not bypass_cooldown:
            last_ts = self._last_emitted.get(key)
            if last_ts is not None and (now - last_ts) < self._event_cooldown_s:
                return None
        self._last_emitted[key] = now
        evt = SystemEvent(
            event_id=f"evt_{uuid.uuid4().hex[:10]}",
            event_type=event_type,
            category=category,
            severity=severity,
            basis=basis,
            summary=summary,
            timestamp=now,
            details=details or {},
        )
        self._events.append(evt)
        return evt

    def evaluate_hardware(
        self,
        hw: Dict[str, Any],
        prefs: SystemIntelPreferences,
        now: Optional[float] = None,
    ) -> List[SystemEvent]:
        ts = now if now is not None else time.time()
        emitted: List[SystemEvent] = []
        with self._lock:
            cpu = hw.get("cpu") or {}
            mem = hw.get("memory") or {}
            storage = hw.get("storage") or {}
            batt = hw.get("battery") or {}
            net = hw.get("network") or {}

            hw_ok = bool(cpu.get("available") or mem.get("available"))
            if self._prev_hw_available is True and not hw_ok:
                evt = self._emit(ts, "monitoring_unavailable", "system", EventSeverity.WARNING, EventBasis.OBSERVED, "Hardware monitoring became unavailable.", "hw", bypass_cooldown=True)
                if evt:
                    emitted.append(evt)
            elif self._prev_hw_available is False and hw_ok:
                evt = self._emit(ts, "monitoring_recovered", "system", EventSeverity.INFO, EventBasis.OBSERVED, "Hardware monitoring recovered.", "hw", bypass_cooldown=True)
                if evt:
                    emitted.append(evt)
            self._prev_hw_available = hw_ok

            # Sustained CPU (inferred condition)
            cpu_pct = cpu.get("percent")
            if isinstance(cpu_pct, (int, float)) and cpu_pct >= prefs.cpu_high_threshold_percent:
                self._high_cpu_streak += 1
                if self._high_cpu_streak >= max(1, prefs.cpu_sustained_samples):
                    evt = self._emit(
                        ts,
                        "high_cpu_sustained",
                        "cpu",
                        EventSeverity.WARNING,
                        EventBasis.INFERRED,
                        f"CPU utilization sustained at {cpu_pct:.1f}% for {self._high_cpu_streak} samples.",
                        "cpu_high",
                        {"cpu_percent": cpu_pct, "streak": self._high_cpu_streak},
                    )
                    if evt:
                        emitted.append(evt)
            else:
                self._high_cpu_streak = 0

            # High memory pressure
            pressure = mem.get("pressure")
            mem_pct = mem.get("percent")
            if pressure in ("warning", "critical"):
                sev = EventSeverity.CRITICAL if pressure == "critical" else EventSeverity.WARNING
                evt = self._emit(
                    ts,
                    "high_memory_pressure",
                    "memory",
                    sev,
                    EventBasis.OBSERVED,
                    f"macOS memory pressure is {pressure}.",
                    f"mem_{pressure}",
                    {"pressure": pressure, "memory_percent": mem_pct},
                )
                if evt:
                    emitted.append(evt)
            elif isinstance(mem_pct, (int, float)) and mem_pct >= prefs.memory_high_threshold_percent:
                evt = self._emit(
                    ts,
                    "high_memory_pressure",
                    "memory",
                    EventSeverity.WARNING,
                    EventBasis.INFERRED,
                    f"Memory usage is high ({mem_pct:.1f}%).",
                    "mem_high_pct",
                    {"memory_percent": mem_pct},
                )
                if evt:
                    emitted.append(evt)

            # Low storage
            free_pct = storage.get("free_percent")
            if isinstance(free_pct, (int, float)):
                if free_pct <= prefs.storage_critical_threshold_percent:
                    evt = self._emit(
                        ts,
                        "low_storage",
                        "storage",
                        EventSeverity.CRITICAL,
                        EventBasis.OBSERVED,
                        f"Storage critically low ({free_pct:.1f}% free).",
                        "storage_crit",
                        {"free_percent": free_pct, "free_bytes": storage.get("free_bytes")},
                    )
                    if evt:
                        emitted.append(evt)
                elif free_pct <= prefs.storage_low_threshold_percent:
                    evt = self._emit(
                        ts,
                        "low_storage",
                        "storage",
                        EventSeverity.WARNING,
                        EventBasis.OBSERVED,
                        f"Storage running low ({free_pct:.1f}% free).",
                        "storage_low",
                        {"free_percent": free_pct, "free_bytes": storage.get("free_bytes")},
                    )
                    if evt:
                        emitted.append(evt)

            # Battery events
            if batt.get("available"):
                charging = batt.get("charging")
                pct = batt.get("percent")
                if self._prev_charging is not None and isinstance(charging, bool) and charging != self._prev_charging:
                    label = "charging" if charging else "on battery"
                    evt = self._emit(
                        ts,
                        "battery_charging_changed",
                        "battery",
                        EventSeverity.INFO,
                        EventBasis.OBSERVED,
                        f"Power state changed: now {label}.",
                        f"chg_{charging}",
                        {"charging": charging, "percent": pct},
                        bypass_cooldown=True,
                    )
                    if evt:
                        emitted.append(evt)
                if isinstance(charging, bool):
                    self._prev_charging = charging

                if isinstance(pct, (int, float)) and charging is not True:
                    if pct <= prefs.battery_critical_threshold_percent:
                        evt = self._emit(
                            ts,
                            "battery_low",
                            "battery",
                            EventSeverity.CRITICAL,
                            EventBasis.OBSERVED,
                            f"Battery critically low ({pct:.0f}%).",
                            "batt_crit",
                            {"percent": pct},
                        )
                        if evt:
                            emitted.append(evt)
                    elif pct <= prefs.battery_low_threshold_percent:
                        evt = self._emit(
                            ts,
                            "battery_low",
                            "battery",
                            EventSeverity.WARNING,
                            EventBasis.OBSERVED,
                            f"Battery low ({pct:.0f}%).",
                            "batt_low",
                            {"percent": pct},
                        )
                        if evt:
                            emitted.append(evt)

            # Network connectivity change
            connected = net.get("connected")
            if self._prev_connected is not None and isinstance(connected, bool) and connected != self._prev_connected:
                summary = "Network connection restored." if connected else "Network connection lost."
                sev = EventSeverity.INFO if connected else EventSeverity.WARNING
                evt = self._emit(
                    ts,
                    "network_changed",
                    "system",
                    sev,
                    EventBasis.OBSERVED,
                    summary,
                    f"net_{connected}",
                    {"connected": connected, "active_interfaces": net.get("active_interfaces", [])},
                    bypass_cooldown=True,
                )
                if evt:
                    emitted.append(evt)
            if isinstance(connected, bool):
                self._prev_connected = connected
        return emitted

    def evaluate_apps(self, app_snap: AppSnapshot, now: Optional[float] = None) -> List[SystemEvent]:
        ts = now if now is not None else time.time()
        emitted: List[SystemEvent] = []
        if not app_snap.available:
            return emitted

        current_map = {
            (a.bundle_id or f"{a.name}:{a.pid}"): a.name
            for a in app_snap.running
        }
        front_key = None
        front_name = None
        if app_snap.frontmost is not None:
            front_key = app_snap.frontmost.bundle_id or app_snap.frontmost.name
            front_name = app_snap.frontmost.name

        with self._lock:
            if self._prev_apps is not None:
                launched = set(current_map.keys()) - set(self._prev_apps.keys())
                terminated = set(self._prev_apps.keys()) - set(current_map.keys())
                for key in sorted(launched):
                    name = current_map[key]
                    evt = self._emit(
                        ts,
                        "app_launched",
                        "apps",
                        EventSeverity.INFO,
                        EventBasis.OBSERVED,
                        f"Application launched: {name}.",
                        key,
                        {"name": name, "bundle_id": key},
                        bypass_cooldown=True,
                    )
                    if evt:
                        emitted.append(evt)
                for key in sorted(terminated):
                    name = self._prev_apps[key]
                    evt = self._emit(
                        ts,
                        "app_terminated",
                        "apps",
                        EventSeverity.INFO,
                        EventBasis.OBSERVED,
                        f"Application closed: {name}.",
                        key,
                        {"name": name, "bundle_id": key},
                        bypass_cooldown=True,
                    )
                    if evt:
                        emitted.append(evt)

            if self._prev_frontmost is not None and front_key is not None and front_key != self._prev_frontmost:
                evt = self._emit(
                    ts,
                    "active_app_changed",
                    "apps",
                    EventSeverity.INFO,
                    EventBasis.OBSERVED,
                    f"Active application changed to {front_name}.",
                    front_key,
                    {"name": front_name, "bundle_id": front_key},
                    bypass_cooldown=True,
                )
                if evt:
                    emitted.append(evt)

            self._prev_apps = current_map
            if front_key is not None:
                self._prev_frontmost = front_key
        return emitted

    def recent_events(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            items = list(self._events)[-max(1, min(limit, 100)):]
        return [e.to_dict() for e in reversed(items)]
