from __future__ import annotations

import logging
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

from core.proactive.context import UnifiedContextAggregator
from core.proactive.models import InsightStatus, ProactiveInsight, ProactivePreferences
from core.proactive.store import ProactiveStore
from core.system_intel.models import EventSeverity, NotificationPreferences
from core.system_intel.notifications import is_in_quiet_hours

logger = logging.getLogger("PROACTIVE_ENGINE")


class ProactiveInsightEngine:
    """
    Bounded, deterministic, user-controlled proactive intelligence layer.
    Reuses Phase 8 AutonomousTaskEngine and Phase 9 SystemIntelligenceService.
    Never executes consequential tasks automatically or bypasses approvals.
    """

    def __init__(
        self,
        store: Optional[ProactiveStore] = None,
        aggregator: Optional[UnifiedContextAggregator] = None,
        task_engine_provider: Optional[Any] = None,
        notifier_provider: Optional[Any] = None,
    ):
        self.store = store or ProactiveStore()
        self.aggregator = aggregator or UnifiedContextAggregator()
        self._task_engine_provider = task_engine_provider
        self._notifier_provider = notifier_provider

        self._lock = threading.RLock()
        self._prefs: ProactivePreferences = self.store.load_preferences()
        self._running = False
        self._stop_event = threading.Event()
        self._worker: Optional[threading.Thread] = None
        self._last_eval_ts: float = 0.0
        self._last_error: Optional[str] = None

    def _get_task_engine(self):
        if self._task_engine_provider is not None:
            return self._task_engine_provider()
        from core.tasks import get_task_engine
        return get_task_engine()

    def _get_notifier(self):
        if self._notifier_provider is not None:
            return self._notifier_provider()
        from core.system_intel import get_system_intelligence
        return get_system_intelligence().notifications

    def get_preferences(self) -> Dict[str, Any]:
        with self._lock:
            return self._prefs.to_dict()

    def update_preferences(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            merged = self._prefs.to_dict()
            for key, val in updates.items():
                if key == "categories" and isinstance(val, dict):
                    merged["categories"].update({k: v for k, v in val.items() if k in merged["categories"] and isinstance(v, bool)})
                elif key in merged and val is not None:
                    merged[key] = val
            new_prefs = ProactivePreferences.from_dict(merged)
            self._prefs = new_prefs
            self.store.save_preferences(new_prefs)
            should_stop = not new_prefs.enabled
            result = new_prefs.to_dict()
        if should_stop:
            self.stop()
        return result

    def start(self) -> bool:
        with self._lock:
            if not self._prefs.enabled:
                return False
            if self._running and self._worker is not None and self._worker.is_alive():
                return True
            self._stop_event.clear()
            self._running = True
            self._worker = threading.Thread(
                target=self._loop,
                name="ProactiveInsightWorker",
                daemon=True,
            )
            self._worker.start()
            return True

    def stop(self, timeout: float = 2.0) -> bool:
        with self._lock:
            self._running = False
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
                self.evaluate_once()
            except Exception as exc:
                with self._lock:
                    self._last_error = type(exc).__name__
                logger.warning("ProactiveInsightWorker error: %s", type(exc).__name__)
            with self._lock:
                interval = self._prefs.sample_interval_s
            if self._stop_event.wait(timeout=interval):
                break

    def _expire_and_wake(self, now: float) -> None:
        for ins in self.store.list_insights(limit=100, include_expired=False):
            changed = False
            if ins.status == InsightStatus.ACTIVE and ins.expires_at <= now:
                ins.status = InsightStatus.EXPIRED
                changed = True
            elif ins.status == InsightStatus.SNOOZED and ins.snoozed_until and ins.snoozed_until <= now:
                ins.status = InsightStatus.ACTIVE
                ins.snoozed_until = None
                changed = True
            if changed:
                self.store.save_insight(ins)

    def _can_emit(self, prefs: ProactivePreferences, dedupe_key: str, confidence: float, now: float) -> bool:
        if confidence < prefs.min_confidence:
            return False
        if prefs.quiet_hours_enabled:
            qh = NotificationPreferences(
                quiet_hours_enabled=True,
                quiet_start_hour=prefs.quiet_start_hour,
                quiet_end_hour=prefs.quiet_end_hour,
            )
            if is_in_quiet_hours(qh, now):
                return False
        if self.store.count_emitted_since(now - prefs.window_s) >= prefs.max_suggestions_per_window:
            return False
        last = self.store.get_last_cooldown(dedupe_key)
        if last is not None and (now - last) < prefs.cooldown_s:
            return False
        return True

    def evaluate_once(self, now: Optional[float] = None) -> List[ProactiveInsight]:
        ts = now if now is not None else time.time()
        with self._lock:
            prefs = ProactivePreferences.from_dict(self._prefs.to_dict())
            self._last_eval_ts = ts

        if not prefs.enabled:
            return []

        self._expire_and_wake(ts)
        ctx = self.aggregator.collect(max_age_s=prefs.context_max_age_s, now=ts)
        candidates: List[ProactiveInsight] = []

        for item in ctx["items"]:
            if not item.is_fresh(ts, max(prefs.context_max_age_s, 3600.0 if item.source == "task_engine.store" else prefs.context_max_age_s)):
                continue

            # Rule 1: System resource health (observed)
            if item.source == "system_intel.hardware" and prefs.categories.get("system_health", True):
                hw = item.data
                mem = hw.get("memory") or {}
                storage = hw.get("storage") or {}
                batt = hw.get("battery") or {}

                if mem.get("pressure") in ("warning", "critical"):
                    candidates.append(ProactiveInsight(
                        insight_id=f"ins_{uuid.uuid4().hex[:10]}",
                        dedupe_key=f"mem_pressure:{mem.get('pressure')}",
                        category="system_health",
                        title="Sustained memory pressure detected",
                        reason=f"macOS reported {mem.get('pressure')} memory pressure.",
                        evidence=[{"source": item.source, "basis": item.basis.value, "timestamp": item.timestamp, "summary": f"pressure={mem.get('pressure')}, used={mem.get('percent')}%"}],
                        confidence=0.9,
                        timestamp=ts,
                        expires_at=ts + 1800.0,
                        proposed_plan={
                            "request": "Inspect current system status",
                            "steps": [{"step_id": "s1", "tool_id": "system.overview", "params": {}, "description": "Collect current hardware snapshot"}],
                        },
                    ))
                if storage.get("available") and isinstance(storage.get("free_percent"), (int, float)) and storage["free_percent"] <= 15.0:
                    candidates.append(ProactiveInsight(
                        insight_id=f"ins_{uuid.uuid4().hex[:10]}",
                        dedupe_key="low_storage",
                        category="system_health",
                        title="Host storage is running low",
                        reason=f"Only {storage['free_percent']}% disk space remains free.",
                        evidence=[{"source": item.source, "basis": item.basis.value, "timestamp": item.timestamp, "summary": f"free_percent={storage['free_percent']}%"}],
                        confidence=0.92,
                        timestamp=ts,
                        expires_at=ts + 3600.0,
                        proposed_plan={
                            "request": "Inspect current system status",
                            "steps": [{"step_id": "s1", "tool_id": "system.overview", "params": {}, "description": "Inspect storage and system status"}],
                        },
                    ))
                if batt.get("available") and batt.get("charging") is False and isinstance(batt.get("percent"), (int, float)) and batt["percent"] <= 20:
                    candidates.append(ProactiveInsight(
                        insight_id=f"ins_{uuid.uuid4().hex[:10]}",
                        dedupe_key="battery_low",
                        category="system_health",
                        title="Battery is running low",
                        reason=f"Battery is at {batt['percent']}% and discharging.",
                        evidence=[{"source": item.source, "basis": item.basis.value, "timestamp": item.timestamp, "summary": f"percent={batt['percent']}%, charging=False"}],
                        confidence=0.95,
                        timestamp=ts,
                        expires_at=ts + 1800.0,
                    ))

            # Rule 2 & 3: Task failure recovery / awaiting-approval follow-up
            elif item.source == "task_engine.store":
                task_id = item.data.get("task_id")
                status = item.data.get("status")
                goal = item.data.get("goal") or "Autonomous task"
                if status == "failed" and prefs.categories.get("task_recovery", True):
                    candidates.append(ProactiveInsight(
                        insight_id=f"ins_{uuid.uuid4().hex[:10]}",
                        dedupe_key=f"task_failed:{task_id}",
                        category="task_recovery",
                        title="A recent task failed",
                        reason=f"Task '{goal}' ended with status 'failed'.",
                        evidence=[{"source": item.source, "basis": item.basis.value, "timestamp": item.timestamp, "summary": f"task_id={task_id}, error={item.data.get('error') or 'unknown'}"}],
                        confidence=0.88,
                        timestamp=ts,
                        expires_at=ts + 3600.0,
                        proposed_plan={
                            "request": "Check system status before retrying",
                            "steps": [{"step_id": "s1", "tool_id": "system.overview", "params": {}, "description": "Inspect host readiness before retrying"}],
                        },
                    ))
                elif status == "awaiting_approval" and prefs.categories.get("task_followup", True):
                    candidates.append(ProactiveInsight(
                        insight_id=f"ins_{uuid.uuid4().hex[:10]}",
                        dedupe_key=f"task_awaiting:{task_id}",
                        category="task_followup",
                        title="Task awaiting your approval",
                        reason=f"Task '{goal}' is paused waiting for explicit user approval.",
                        evidence=[{"source": item.source, "basis": item.basis.value, "timestamp": item.timestamp, "summary": f"task_id={task_id}, status=awaiting_approval"}],
                        confidence=0.9,
                        timestamp=ts,
                        expires_at=ts + 3600.0,
                    ))

            # Rule 4: Explicitly stored personal preference (untrusted reference data only)
            elif item.source == "personal_memory" and prefs.categories.get("memory_preference", True):
                summary = item.data.get("summary") or ""
                if summary:
                    candidates.append(ProactiveInsight(
                        insight_id=f"ins_{uuid.uuid4().hex[:10]}",
                        dedupe_key=f"mem_pref:{item.key}",
                        category="memory_preference",
                        title="Relevant saved preference",
                        reason="Found an explicitly saved preference (untrusted reference data; never executed automatically).",
                        evidence=[{"source": item.source, "basis": item.basis.value, "timestamp": item.timestamp, "summary": summary, "untrusted": True}],
                        confidence=0.65,
                        timestamp=ts,
                        expires_at=ts + 7200.0,
                    ))

        emitted: List[ProactiveInsight] = []
        for ins in candidates:
            if not self._can_emit(prefs, ins.dedupe_key, ins.confidence, ts):
                continue
            self.store.save_insight(ins)
            self.store.set_cooldown(ins.dedupe_key, ts)
            emitted.append(ins)
            if prefs.notifications_enabled:
                try:
                    self._get_notifier().notify(
                        title=f"MAX: {ins.title}",
                        message=ins.reason,
                        category="tasks" if ins.category.startswith("task_") else "system",
                        severity=EventSeverity.INFO,
                        dedupe_key=ins.dedupe_key,
                        now=ts,
                    )
                except Exception as exc:
                    logger.debug("Proactive notification skipped: %s", type(exc).__name__)

        self.store.prune(now=ts)
        with self._lock:
            self._last_error = None
        return emitted

    def list_insights(self, limit: int = 50, include_expired: bool = False) -> List[Dict[str, Any]]:
        self._expire_and_wake(time.time())
        return [i.to_dict() for i in self.store.list_insights(limit=limit, include_expired=include_expired)]

    def get_insight(self, insight_id: str) -> Optional[Dict[str, Any]]:
        ins = self.store.get_insight(insight_id)
        return ins.to_dict() if ins else None

    def dismiss(self, insight_id: str) -> Optional[Dict[str, Any]]:
        ins = self.store.get_insight(insight_id)
        if not ins:
            return None
        ins.status = InsightStatus.DISMISSED
        ins.user_feedback = "dismissed"
        self.store.save_insight(ins)
        return ins.to_dict()

    def snooze(self, insight_id: str, duration_s: float = 1800.0) -> Optional[Dict[str, Any]]:
        ins = self.store.get_insight(insight_id)
        if not ins:
            return None
        bounded = max(60.0, min(86400.0, float(duration_s)))
        ins.status = InsightStatus.SNOOZED
        ins.snoozed_until = time.time() + bounded
        ins.user_feedback = "snoozed"
        self.store.save_insight(ins)
        return ins.to_dict()

    def mark_useful(self, insight_id: str) -> Optional[Dict[str, Any]]:
        ins = self.store.get_insight(insight_id)
        if not ins:
            return None
        ins.status = InsightStatus.USEFUL
        ins.user_feedback = "useful"
        self.store.save_insight(ins)
        return ins.to_dict()

    def preview_task_plan(self, insight_id: str) -> Dict[str, Any]:
        ins = self.store.get_insight(insight_id)
        if not ins:
            return {"ok": False, "error": "not_found", "message": "Insight not found."}
        if not ins.proposed_plan or not ins.proposed_plan.get("steps"):
            return {"ok": False, "error": "no_plan", "message": "Insight does not propose an executable task plan."}

        engine = self._get_task_engine()
        preview_steps: List[Dict[str, Any]] = []
        for s in ins.proposed_plan["steps"]:
            tool_id = s.get("tool_id", "")
            params = s.get("params") or {}
            spec = engine.registry.get(tool_id)
            valid, err = engine.registry.validate_params(tool_id, params)
            preview_steps.append({
                "step_id": s.get("step_id"),
                "tool_id": tool_id,
                "params": params,
                "description": s.get("description", ""),
                "valid": valid,
                "validation_error": err or None,
                "risk_level": spec.risk_level.value if spec else "unknown",
                "requires_approval": spec.requires_approval if spec else True,
            })

        return {
            "ok": all(st["valid"] for st in preview_steps),
            "insight_id": insight_id,
            "request": ins.proposed_plan.get("request", ins.title),
            "steps": preview_steps,
            "linked_task_id": ins.linked_task_id,
        }

    def approve_proposed_task(self, insight_id: str, session_id: str = "") -> Dict[str, Any]:
        """
        Explicitly creates a Phase 8 task from an insight's validated proposed plan.
        Prevents duplicate task creation and never bypasses Phase 8 approval gates.
        """
        with self._lock:
            ins = self.store.get_insight(insight_id)
            if not ins:
                return {"ok": False, "error": "not_found", "message": "Insight not found."}
            if ins.linked_task_id:
                return {
                    "ok": False,
                    "error": "duplicate_task",
                    "message": f"Task '{ins.linked_task_id}' was already created from this insight.",
                    "task_id": ins.linked_task_id,
                }
            if not ins.proposed_plan or not ins.proposed_plan.get("steps"):
                return {"ok": False, "error": "no_plan", "message": "Insight has no proposed plan."}

        engine = self._get_task_engine()
        rec = engine.plan_request(
            request=ins.proposed_plan.get("request", ins.title),
            session_id=session_id,
            explicit_steps=ins.proposed_plan["steps"],
        )
        if rec.status.value == "pending":
            rec = engine.run_task(rec.task_id, session_id=session_id)

        with self._lock:
            ins.linked_task_id = rec.task_id
            ins.status = InsightStatus.TASK_CREATED
            self.store.save_insight(ins)

        return {
            "ok": True,
            "insight_id": insight_id,
            "task": rec.to_dict(include_tokens=True),
        }

    def status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "enabled": self._prefs.enabled,
                "monitoring_active": self.is_running(),
                "last_eval_ts": self._last_eval_ts or None,
                "last_error": self._last_error,
                "preferences": self._prefs.to_dict(),
                "active_insights_count": sum(1 for i in self.store.list_insights(limit=100) if i.status == InsightStatus.ACTIVE),
            }


_shared_engine: Optional[ProactiveInsightEngine] = None
_shared_lock = threading.Lock()


def get_proactive_engine() -> ProactiveInsightEngine:
    global _shared_engine
    with _shared_lock:
        if _shared_engine is None:
            _shared_engine = ProactiveInsightEngine()
        return _shared_engine
