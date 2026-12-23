from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class InsightStatus(str, Enum):
    ACTIVE = "active"
    DISMISSED = "dismissed"
    SNOOZED = "snoozed"
    USEFUL = "useful"
    EXPIRED = "expired"
    TASK_CREATED = "task_created"


class ContextBasis(str, Enum):
    OBSERVED = "observed"
    INFERRED = "inferred"
    UNCERTAIN = "uncertain"


DEFAULT_CATEGORIES: Dict[str, bool] = {
    "system_health": True,
    "task_recovery": True,
    "task_followup": True,
    "memory_preference": True,
}


@dataclass
class ProactivePreferences:
    """User-controlled proactive settings with conservative safe defaults."""
    enabled: bool = False  # Disabled until explicitly opted in.
    notifications_enabled: bool = False
    auto_execute: bool = False  # Never auto-execute consequential operations.
    quiet_hours_enabled: bool = False
    quiet_start_hour: int = 22
    quiet_end_hour: int = 7
    max_suggestions_per_window: int = 5
    window_s: float = 3600.0
    cooldown_s: float = 1800.0
    min_confidence: float = 0.6
    context_max_age_s: float = 300.0
    sample_interval_s: float = 30.0
    categories: Dict[str, bool] = field(default_factory=lambda: dict(DEFAULT_CATEGORIES))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "notifications_enabled": self.notifications_enabled,
            "auto_execute": self.auto_execute,
            "quiet_hours_enabled": self.quiet_hours_enabled,
            "quiet_start_hour": self.quiet_start_hour,
            "quiet_end_hour": self.quiet_end_hour,
            "max_suggestions_per_window": self.max_suggestions_per_window,
            "window_s": self.window_s,
            "cooldown_s": self.cooldown_s,
            "min_confidence": self.min_confidence,
            "context_max_age_s": self.context_max_age_s,
            "sample_interval_s": self.sample_interval_s,
            "categories": dict(self.categories),
        }

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> "ProactivePreferences":
        cats = dict(DEFAULT_CATEGORIES)
        raw_cats = data.get("categories")
        if isinstance(raw_cats, dict):
            for k, v in raw_cats.items():
                if k in cats and isinstance(v, bool):
                    cats[k] = v
        return ProactivePreferences(
            enabled=bool(data.get("enabled", False)),
            notifications_enabled=bool(data.get("notifications_enabled", False)),
            # Safety policy: auto_execute can never bypass Phase 8 approval gates.
            auto_execute=bool(data.get("auto_execute", False)),
            quiet_hours_enabled=bool(data.get("quiet_hours_enabled", False)),
            quiet_start_hour=int(data.get("quiet_start_hour", 22)) % 24,
            quiet_end_hour=int(data.get("quiet_end_hour", 7)) % 24,
            max_suggestions_per_window=max(1, min(50, int(data.get("max_suggestions_per_window", 5)))),
            window_s=max(60.0, min(86400.0, float(data.get("window_s", 3600.0)))),
            cooldown_s=max(0.0, min(86400.0, float(data.get("cooldown_s", 1800.0)))),
            min_confidence=max(0.1, min(1.0, float(data.get("min_confidence", 0.6)))),
            context_max_age_s=max(10.0, min(3600.0, float(data.get("context_max_age_s", 300.0)))),
            sample_interval_s=max(10.0, min(600.0, float(data.get("sample_interval_s", 30.0)))),
            categories=cats,
        )


@dataclass
class ContextItem:
    source: str
    key: str
    basis: ContextBasis
    timestamp: float
    untrusted: bool
    data: Dict[str, Any]

    def is_fresh(self, now: float, max_age_s: float) -> bool:
        return (now - self.timestamp) <= max_age_s

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source": self.source,
            "key": self.key,
            "basis": self.basis.value,
            "timestamp": self.timestamp,
            "untrusted": self.untrusted,
            "data": dict(self.data),
        }


@dataclass
class ProactiveInsight:
    insight_id: str
    dedupe_key: str
    category: str
    title: str
    reason: str
    evidence: List[Dict[str, Any]]
    confidence: float
    timestamp: float
    expires_at: float
    status: InsightStatus = InsightStatus.ACTIVE
    snoozed_until: Optional[float] = None
    proposed_plan: Optional[Dict[str, Any]] = None
    linked_task_id: Optional[str] = None
    user_feedback: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "insight_id": self.insight_id,
            "dedupe_key": self.dedupe_key,
            "category": self.category,
            "title": self.title,
            "reason": self.reason,
            "evidence": list(self.evidence),
            "confidence": round(self.confidence, 2),
            "timestamp": self.timestamp,
            "expires_at": self.expires_at,
            "status": self.status.value,
            "snoozed_until": self.snoozed_until,
            "proposed_plan": self.proposed_plan,
            "linked_task_id": self.linked_task_id,
            "user_feedback": self.user_feedback,
        }

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> "ProactiveInsight":
        return ProactiveInsight(
            insight_id=data["insight_id"],
            dedupe_key=data["dedupe_key"],
            category=data["category"],
            title=data["title"],
            reason=data["reason"],
            evidence=list(data.get("evidence") or []),
            confidence=float(data.get("confidence", 0.0)),
            timestamp=float(data.get("timestamp", 0.0)),
            expires_at=float(data.get("expires_at", 0.0)),
            status=InsightStatus(data.get("status", InsightStatus.ACTIVE.value)),
            snoozed_until=data.get("snoozed_until"),
            proposed_plan=data.get("proposed_plan"),
            linked_task_id=data.get("linked_task_id"),
            user_feedback=data.get("user_feedback"),
        )
