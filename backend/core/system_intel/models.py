from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class EventSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class EventBasis(str, Enum):
    OBSERVED = "observed"
    INFERRED = "inferred"


@dataclass
class SystemIntelPreferences:
    """Privacy-first preferences controlling what MAX collects and notifies on."""
    hardware_monitoring_enabled: bool = True
    app_awareness_enabled: bool = True
    window_titles_enabled: bool = False  # Strictly opt-in; disabled by default.
    background_monitoring_enabled: bool = False
    sample_interval_s: float = 15.0
    cpu_high_threshold_percent: float = 85.0
    cpu_sustained_samples: int = 3
    memory_high_threshold_percent: float = 90.0
    storage_low_threshold_percent: float = 15.0
    storage_critical_threshold_percent: float = 5.0
    battery_low_threshold_percent: float = 20.0
    battery_critical_threshold_percent: float = 10.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "hardware_monitoring_enabled": self.hardware_monitoring_enabled,
            "app_awareness_enabled": self.app_awareness_enabled,
            "window_titles_enabled": self.window_titles_enabled,
            "background_monitoring_enabled": self.background_monitoring_enabled,
            "sample_interval_s": self.sample_interval_s,
            "cpu_high_threshold_percent": self.cpu_high_threshold_percent,
            "cpu_sustained_samples": self.cpu_sustained_samples,
            "memory_high_threshold_percent": self.memory_high_threshold_percent,
            "storage_low_threshold_percent": self.storage_low_threshold_percent,
            "storage_critical_threshold_percent": self.storage_critical_threshold_percent,
            "battery_low_threshold_percent": self.battery_low_threshold_percent,
            "battery_critical_threshold_percent": self.battery_critical_threshold_percent,
        }


@dataclass
class NotificationPreferences:
    """User-configurable local macOS notification controls."""
    enabled: bool = True
    cooldown_s: float = 300.0
    quiet_hours_enabled: bool = False
    quiet_start_hour: int = 22
    quiet_end_hour: int = 7
    categories: Dict[str, bool] = field(default_factory=lambda: {
        "battery": True,
        "storage": True,
        "memory": True,
        "cpu": True,
        "tasks": True,
        "system": True,
    })

    def to_dict(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "cooldown_s": self.cooldown_s,
            "quiet_hours_enabled": self.quiet_hours_enabled,
            "quiet_start_hour": self.quiet_start_hour,
            "quiet_end_hour": self.quiet_end_hour,
            "categories": dict(self.categories),
        }


@dataclass
class SystemEvent:
    event_id: str
    event_type: str
    category: str
    severity: EventSeverity
    basis: EventBasis
    summary: str
    timestamp: float
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "category": self.category,
            "severity": self.severity.value,
            "basis": self.basis.value,
            "summary": self.summary,
            "timestamp": self.timestamp,
            "details": dict(self.details),
        }


@dataclass
class NotificationRecord:
    notification_id: str
    title: str
    message: str
    category: str
    severity: EventSeverity
    delivered: bool
    suppressed: bool
    reason: Optional[str]
    timestamp: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "notification_id": self.notification_id,
            "title": self.title,
            "message": self.message,
            "category": self.category,
            "severity": self.severity.value,
            "delivered": self.delivered,
            "suppressed": self.suppressed,
            "reason": self.reason,
            "timestamp": self.timestamp,
        }


@dataclass
class RunningApp:
    name: str
    bundle_id: Optional[str]
    pid: int
    is_active: bool = False
    is_hidden: Optional[bool] = None
    window_title: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "bundle_id": self.bundle_id,
            "pid": self.pid,
            "is_active": self.is_active,
            "is_hidden": self.is_hidden,
            "window_title": self.window_title,
        }


@dataclass
class AppSnapshot:
    available: bool
    timestamp: float
    frontmost: Optional[RunningApp]
    running: List[RunningApp]
    window_titles_enabled: bool
    window_titles_permitted: Optional[bool]
    permission_note: Optional[str] = None
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "available": self.available,
            "timestamp": self.timestamp,
            "frontmost": self.frontmost.to_dict() if self.frontmost else None,
            "running": [a.to_dict() for a in self.running],
            "running_count": len(self.running),
            "window_titles_enabled": self.window_titles_enabled,
            "window_titles_permitted": self.window_titles_permitted,
            "permission_note": self.permission_note,
            "error": self.error,
        }
