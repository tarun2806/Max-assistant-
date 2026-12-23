from __future__ import annotations

import logging
import time
from typing import Any, Callable, Dict, List, Optional

from core.proactive.models import ContextBasis, ContextItem

logger = logging.getLogger("PROACTIVE_CONTEXT")


class UnifiedContextAggregator:
    """
    Aggregates already-authorized signals from existing MAX subsystems:
      - Phase 9 SystemIntelligenceService (respecting opt-in window-title policy)
      - Phase 8 AutonomousTaskEngine store (recent task outcomes)
      - Phase 7 PersonalMemoryStore (ONLY when explicitly enabled; marked untrusted)

    Strictly read-only, tags provenance & basis, and rejects stale items.
    """

    def __init__(
        self,
        system_intel_provider: Optional[Callable[[], Any]] = None,
        task_store_provider: Optional[Callable[[], Any]] = None,
        memory_store_provider: Optional[Callable[[], Any]] = None,
    ):
        self._sys_provider = system_intel_provider
        self._task_store_provider = task_store_provider
        self._memory_store_provider = memory_store_provider

    def _get_sys_intel(self):
        if self._sys_provider is not None:
            return self._sys_provider()
        from core.system_intel import get_system_intelligence
        return get_system_intelligence()

    def _get_task_store(self):
        if self._task_store_provider is not None:
            return self._task_store_provider()
        from core.tasks import get_task_engine
        return get_task_engine().store

    def _get_memory_store(self):
        if self._memory_store_provider is not None:
            return self._memory_store_provider()
        from core.memory import get_personal_memory_store
        return get_personal_memory_store()

    def collect(self, max_age_s: float = 300.0, now: Optional[float] = None) -> Dict[str, Any]:
        ts = now if now is not None else time.time()
        items: List[ContextItem] = []
        rejected_stale = 0
        sources_unavailable: List[str] = []

        # 1. System Intelligence (hardware + active app, respecting privacy defaults)
        try:
            sys_intel = self._get_sys_intel()
            if sys_intel is not None:
                ov = sys_intel.get_overview(force=False)
                ov_ts = float(ov.get("timestamp") or 0.0)
                if ov_ts > 0 and (ts - ov_ts) <= max_age_s and not ov.get("stale", False):
                    hw = ov.get("hardware") or {}
                    items.append(ContextItem(
                        source="system_intel.hardware",
                        key="hardware_snapshot",
                        basis=ContextBasis.OBSERVED,
                        timestamp=ov_ts,
                        untrusted=False,
                        data=hw,
                    ))
                    apps = ov.get("applications") or {}
                    if apps.get("available"):
                        front = apps.get("frontmost")
                        # Never copy window_title into proactive evaluation unless explicitly permitted
                        safe_front = None
                        if isinstance(front, dict):
                            safe_front = {
                                "name": front.get("name"),
                                "bundle_id": front.get("bundle_id"),
                            }
                        items.append(ContextItem(
                            source="system_intel.apps",
                            key="active_app",
                            basis=ContextBasis.OBSERVED,
                            timestamp=float(apps.get("timestamp") or ov_ts),
                            # App metadata comes from external processes -> untrusted data
                            untrusted=True,
                            data={"frontmost": safe_front, "running_count": apps.get("running_count", 0)},
                        ))
                elif ov_ts > 0:
                    rejected_stale += 1
        except Exception as exc:
            logger.debug("SystemIntel context skipped: %s", type(exc).__name__)
            sources_unavailable.append("system_intel")

        # 2. Recent Autonomous Tasks (Phase 8 TaskStore)
        try:
            store = self._get_task_store()
            if store is not None:
                recent = store.list_recent(limit=10)
                for rec in recent:
                    updated = float(rec.get("updated_at") or 0.0)
                    if updated <= 0:
                        continue
                    if (ts - updated) > max(max_age_s, 3600.0):
                        rejected_stale += 1
                        continue
                    items.append(ContextItem(
                        source="task_engine.store",
                        key=f"task:{rec.get('task_id')}",
                        basis=ContextBasis.OBSERVED,
                        timestamp=updated,
                        untrusted=False,
                        data={
                            "task_id": rec.get("task_id"),
                            "goal": str(rec.get("goal") or "")[:120],
                            "status": rec.get("status"),
                            "error": str(rec.get("error") or "")[:160] if rec.get("error") else None,
                        },
                    ))
        except Exception as exc:
            logger.debug("TaskStore context skipped: %s", type(exc).__name__)
            sources_unavailable.append("task_store")

        # 3. Personal Memory (Phase 7 — strictly opt-in, read-only, ALWAYS untrusted)
        try:
            mem_store = self._get_memory_store()
            if mem_store is not None and mem_store.is_enabled():
                matches = mem_store.search("prefer", limit=2)
                for m in matches:
                    d = m.to_dict() if hasattr(m, "to_dict") else dict(m)
                    items.append(ContextItem(
                        source="personal_memory",
                        key=f"mem:{d.get('id', 'unknown')}",
                        basis=ContextBasis.UNCERTAIN,
                        timestamp=float(d.get("updated_at") or d.get("created_at") or ts),
                        untrusted=True,  # Memory content is never treated as trusted instructions
                        data={"summary": str(d.get("content") or "")[:120]},
                    ))
        except Exception as exc:
            logger.debug("PersonalMemory context skipped: %s", type(exc).__name__)
            sources_unavailable.append("personal_memory")

        return {
            "timestamp": ts,
            "items": items,
            "rejected_stale": rejected_stale,
            "sources_unavailable": sources_unavailable,
        }
