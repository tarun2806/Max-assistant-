from __future__ import annotations

import datetime
import logging
import threading
import time
import uuid
from collections import deque
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

from core.system_intel.models import EventSeverity, NotificationPreferences, NotificationRecord

logger = logging.getLogger("SYSTEM_INTEL_NOTIFY")


def _default_send_native(title: str, message: str) -> bool:
    from core.platform.macos import MacOSAdapter
    return MacOSAdapter().send_notification(title, message)


def is_in_quiet_hours(prefs: NotificationPreferences, now_ts: float) -> bool:
    if not prefs.quiet_hours_enabled:
        return False
    hour = datetime.datetime.fromtimestamp(now_ts).hour
    start = prefs.quiet_start_hour % 24
    end = prefs.quiet_end_hour % 24
    if start == end:
        return False
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


class NotificationService:
    """
    Local-only native macOS notification delivery with cooldowns,
    duplicate suppression, category controls, quiet hours, and history.
    """

    def __init__(
        self,
        prefs: Optional[NotificationPreferences] = None,
        sender: Optional[Callable[[str, str], bool]] = None,
        max_history: int = 100,
    ):
        self._lock = threading.Lock()
        self._prefs = prefs or NotificationPreferences()
        self._sender = sender or _default_send_native
        self._history: Deque[NotificationRecord] = deque(maxlen=max(10, max_history))
        self._last_sent: Dict[Tuple[str, str], float] = {}

    def get_preferences(self) -> Dict[str, Any]:
        with self._lock:
            return self._prefs.to_dict()

    def update_preferences(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            if "enabled" in updates and isinstance(updates["enabled"], bool):
                self._prefs.enabled = updates["enabled"]
            if "cooldown_s" in updates and isinstance(updates["cooldown_s"], (int, float)):
                self._prefs.cooldown_s = max(0.0, min(86400.0, float(updates["cooldown_s"])))
            if "quiet_hours_enabled" in updates and isinstance(updates["quiet_hours_enabled"], bool):
                self._prefs.quiet_hours_enabled = updates["quiet_hours_enabled"]
            if "quiet_start_hour" in updates and isinstance(updates["quiet_start_hour"], int):
                self._prefs.quiet_start_hour = updates["quiet_start_hour"] % 24
            if "quiet_end_hour" in updates and isinstance(updates["quiet_end_hour"], int):
                self._prefs.quiet_end_hour = updates["quiet_end_hour"] % 24
            if "categories" in updates and isinstance(updates["categories"], dict):
                for key, val in updates["categories"].items():
                    if key in self._prefs.categories and isinstance(val, bool):
                        self._prefs.categories[key] = val
            return self._prefs.to_dict()

    def notify(
        self,
        title: str,
        message: str,
        category: str = "system",
        severity: EventSeverity = EventSeverity.INFO,
        dedupe_key: Optional[str] = None,
        now: Optional[float] = None,
    ) -> NotificationRecord:
        ts = now if now is not None else time.time()
        clean_title = (title or "MAX").strip()[:80]
        clean_msg = (message or "").strip()[:240]
        key = (category, dedupe_key or clean_msg)

        with self._lock:
            if not self._prefs.enabled:
                return self._record(ts, clean_title, clean_msg, category, severity, False, True, "notifications_disabled")
            if not self._prefs.categories.get(category, False):
                return self._record(ts, clean_title, clean_msg, category, severity, False, True, f"category_disabled:{category}")
            if severity != EventSeverity.CRITICAL and is_in_quiet_hours(self._prefs, ts):
                return self._record(ts, clean_title, clean_msg, category, severity, False, True, "quiet_hours")
            last = self._last_sent.get(key)
            if last is not None and (ts - last) < self._prefs.cooldown_s:
                return self._record(ts, clean_title, clean_msg, category, severity, False, True, "cooldown_active")
            self._last_sent[key] = ts

        try:
            ok = bool(self._sender(clean_title, clean_msg))
            reason = None if ok else "delivery_failed"
        except Exception as exc:
            logger.warning("Notification delivery error: %s", type(exc).__name__)
            ok = False
            reason = f"delivery_error:{type(exc).__name__}"

        with self._lock:
            if not ok:
                # Allow retry if OS delivery actually failed.
                self._last_sent.pop(key, None)
            return self._record(ts, clean_title, clean_msg, category, severity, ok, False, reason)

    def _record(
        self,
        ts: float,
        title: str,
        message: str,
        category: str,
        severity: EventSeverity,
        delivered: bool,
        suppressed: bool,
        reason: Optional[str],
    ) -> NotificationRecord:
        rec = NotificationRecord(
            notification_id=f"ntf_{uuid.uuid4().hex[:10]}",
            title=title,
            message=message,
            category=category,
            severity=severity,
            delivered=delivered,
            suppressed=suppressed,
            reason=reason,
            timestamp=ts,
        )
        self._history.append(rec)
        return rec

    def history(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            items = list(self._history)[-max(1, min(limit, 100)):]
        return [r.to_dict() for r in reversed(items)]
