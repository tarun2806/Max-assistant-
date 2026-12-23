from __future__ import annotations

import logging
import platform
import subprocess
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

from core.system_intel.models import AppSnapshot, RunningApp

logger = logging.getLogger("SYSTEM_INTEL_APPS")


def _default_list_apps() -> Tuple[bool, List[RunningApp], Optional[RunningApp], Optional[str]]:
    """
    Enumerates regular GUI applications via native AppKit.NSWorkspace when available.
    Falls back to osascript/System Events if AppKit is unavailable.
    Never reads document contents, browser contents, or clipboard.
    """
    if platform.system() != "Darwin":
        return False, [], None, "Native application awareness requires macOS."

    try:
        from AppKit import NSApplicationActivationPolicyRegular, NSWorkspace

        ws = NSWorkspace.sharedWorkspace()
        front = ws.frontmostApplication()
        front_pid = int(front.processIdentifier()) if front is not None else None

        running: List[RunningApp] = []
        front_app: Optional[RunningApp] = None
        for app in ws.runningApplications():
            try:
                if app.activationPolicy() != NSApplicationActivationPolicyRegular:
                    continue
                name = str(app.localizedName() or "").strip()
                if not name:
                    continue
                pid = int(app.processIdentifier())
                bundle_id = str(app.bundleIdentifier()) if app.bundleIdentifier() else None
                is_active = (front_pid is not None and pid == front_pid) or bool(app.isActive())
                is_hidden = bool(app.isHidden())
                entry = RunningApp(
                    name=name,
                    bundle_id=bundle_id,
                    pid=pid,
                    is_active=is_active,
                    is_hidden=is_hidden,
                )
                running.append(entry)
                if is_active and front_app is None:
                    front_app = entry
            except Exception:
                continue

        running.sort(key=lambda a: (not a.is_active, a.name.lower()))
        return True, running, front_app, None
    except Exception as exc:
        logger.debug("AppKit enumeration unavailable (%s); trying osascript fallback.", type(exc).__name__)

    try:
        script = (
            'tell application "System Events" to get {name, bundle identifier, unix id, frontmost} '
            'of every process whose background only is false'
        )
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=5, check=False)
        if res.returncode != 0:
            err = res.stderr.strip() or f"returncode={res.returncode}"
            return False, [], None, f"Permission denied or unavailable: {err}"
        return True, [], None, "osascript fallback returned unparsed process list."
    except Exception as exc:
        return False, [], None, f"Application enumeration failed: {type(exc).__name__}"


def _default_get_window_titles() -> Tuple[Optional[bool], Dict[int, str], Optional[str]]:
    """
    Reads frontmost window titles via Quartz only when explicitly enabled by the user.
    Returns (permitted, {pid: title}, note). Never bypasses macOS Screen Recording permission.
    """
    if platform.system() != "Darwin":
        return False, {}, "Window title inspection requires macOS."
    try:
        import Quartz

        options = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
        window_list = Quartz.CGWindowListCopyWindowInfo(options, Quartz.kCGNullWindowID)
        if window_list is None:
            return False, {}, "Window list unavailable or permission denied."

        titles: Dict[int, str] = {}
        saw_any_name = False
        for win in window_list:
            layer = win.get("kCGWindowLayer", 0)
            if layer != 0:
                continue
            pid = win.get("kCGWindowOwnerPID")
            name = win.get("kCGWindowName")
            if isinstance(name, str) and name.strip():
                saw_any_name = True
                if isinstance(pid, int) and pid not in titles:
                    # Limit length to avoid retaining long document/tab titles.
                    titles[pid] = name.strip()[:120]
        if not saw_any_name and len(window_list) > 0:
            return False, {}, "macOS Screen Recording permission is required to read window titles."
        return True, titles, None
    except Exception as exc:
        return False, {}, f"Window title inspection failed: {type(exc).__name__}"


class AppAwarenessService:
    """
    Privacy-respecting macOS application awareness service.
    Window titles are strictly DISABLED by default and only fetched when opted in.
    """

    def __init__(
        self,
        list_apps_fn: Optional[Callable[[], Tuple[bool, List[RunningApp], Optional[RunningApp], Optional[str]]]] = None,
        window_titles_fn: Optional[Callable[[], Tuple[Optional[bool], Dict[int, str], Optional[str]]]] = None,
    ):
        self._lock = threading.Lock()
        self._list_apps = list_apps_fn or _default_list_apps
        self._get_window_titles = window_titles_fn or _default_get_window_titles
        self._last_snapshot: Optional[AppSnapshot] = None

    def snapshot(self, window_titles_enabled: bool = False) -> AppSnapshot:
        now = time.time()
        ok, running, frontmost, error = self._list_apps()
        if not ok:
            snap = AppSnapshot(
                available=False,
                timestamp=now,
                frontmost=None,
                running=[],
                window_titles_enabled=window_titles_enabled,
                window_titles_permitted=False if window_titles_enabled else None,
                permission_note=None,
                error=error or "Application awareness unavailable.",
            )
            with self._lock:
                self._last_snapshot = snap
            return snap

        window_permitted: Optional[bool] = None
        permission_note: Optional[str] = "Window title collection is disabled by privacy default."
        if window_titles_enabled:
            window_permitted, title_map, permission_note = self._get_window_titles()
            if window_permitted and title_map:
                for app in running:
                    if app.pid in title_map:
                        app.window_title = title_map[app.pid]
                if frontmost is not None and frontmost.pid in title_map:
                    frontmost.window_title = title_map[frontmost.pid]

        snap = AppSnapshot(
            available=True,
            timestamp=now,
            frontmost=frontmost,
            running=running,
            window_titles_enabled=window_titles_enabled,
            window_titles_permitted=window_permitted,
            permission_note=permission_note,
            error=None,
        )
        with self._lock:
            self._last_snapshot = snap
        return snap

    def last_snapshot(self) -> Optional[AppSnapshot]:
        with self._lock:
            return self._last_snapshot
