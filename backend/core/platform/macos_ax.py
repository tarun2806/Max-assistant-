"""
Read-only native macOS Accessibility (AXUIElement) discovery prototype.

Uses stdlib ctypes against system ApplicationServices + CoreFoundation with
ZERO extra dependencies, ZERO background polling, and ZERO UI mutations.
Strictly bounded by max_depth, max_visits, max_items, and wall-clock timeout_s.
Does not traverse AXWebArea/DOM content and never reads AXValue text contents.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Deque, Dict, List, Optional


@dataclass(frozen=True)
class VerifiedTarget:
    """Stable, session-bound identity for an Accessibility discovery target (Phase 7)."""

    app_name: str
    role: str
    label: str
    identifier: Optional[str]
    discovery_id: str
    discovered_at: float
    session_id: str

    def is_valid_for(
        self,
        *,
        expected_app: str,
        expected_session: str,
        now_monotonic: Optional[float] = None,
        max_age_s: float = 5.0,
    ) -> tuple[bool, str]:
        if not self.app_name or self.app_name.strip().lower() != (expected_app or "").strip().lower():
            return False, "wrong_application"
        if not self.session_id or self.session_id != (expected_session or ""):
            return False, "session_mismatch"
        if self.role not in SUPPORTED_AX_ROLES:
            return False, "unsupported_role"
        now = time.monotonic() if now_monotonic is None else float(now_monotonic)
        if (now - float(self.discovered_at)) > float(max_age_s):
            return False, "stale_target"
        return True, ""

SUPPORTED_AX_ROLES = frozenset({
    "AXButton",
    "AXTextField",
    "AXPopUpButton",
    "AXCheckBox",
    "AXRadioButton",
    "AXMenuButton",
})

SUPPORTED_AX_CONTAINERS = frozenset({
    "AXWindow",
    "AXToolbar",
    "AXGroup",
    "AXSplitGroup",
    "AXScrollArea",
    "AXTabGroup",
    "AXSheet",
})

EXCLUDED_WINDOW_CHROME = frozenset({
    "close button",
    "zoom button",
    "minimise button",
    "minimize button",
    "full screen button",
})

_kCFStringEncodingUTF8 = 0x08000100
_kAXErrorSuccess = 0


class NativeAXAdapter:
    """Isolated, read-only native AXUIElement discovery adapter."""

    def __init__(self) -> None:
        self._ax = None
        self._cf = None
        self._init_error: Optional[str] = None
        try:
            ax_path = ctypes.util.find_library("ApplicationServices")
            cf_path = ctypes.util.find_library("CoreFoundation")
            if not ax_path or not cf_path:
                self._init_error = "frameworks_unavailable"
                return
            self._ax = ctypes.CDLL(ax_path)
            self._cf = ctypes.CDLL(cf_path)

            # Bind signatures explicitly for 64-bit safety
            self._ax.AXIsProcessTrusted.restype = ctypes.c_bool
            self._ax.AXUIElementCreateApplication.argtypes = [ctypes.c_int32]
            self._ax.AXUIElementCreateApplication.restype = ctypes.c_void_p
            self._ax.AXUIElementCopyAttributeValue.argtypes = [
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p),
            ]
            self._ax.AXUIElementCopyAttributeValue.restype = ctypes.c_int32
            self._ax.AXUIElementSetAttributeValue.argtypes = [
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_void_p,
            ]
            self._ax.AXUIElementSetAttributeValue.restype = ctypes.c_int32

            self._cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
            self._cf.CFStringCreateWithCString.restype = ctypes.c_void_p
            self._cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
            self._cf.CFStringGetCString.restype = ctypes.c_bool
            self._cf.CFGetTypeID.argtypes = [ctypes.c_void_p]
            self._cf.CFGetTypeID.restype = ctypes.c_ulong
            self._cf.CFStringGetTypeID.restype = ctypes.c_ulong
            self._cf.CFArrayGetTypeID.restype = ctypes.c_ulong
            self._cf.CFBooleanGetTypeID.restype = ctypes.c_ulong
            self._cf.CFBooleanGetValue.argtypes = [ctypes.c_void_p]
            self._cf.CFBooleanGetValue.restype = ctypes.c_bool
            self._cf.CFArrayGetCount.argtypes = [ctypes.c_void_p]
            self._cf.CFArrayGetCount.restype = ctypes.c_long
            self._cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
            self._cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
            self._cf.CFRelease.argtypes = [ctypes.c_void_p]
            self._cf.CFRetain.argtypes = [ctypes.c_void_p]
            self._cf.CFRetain.restype = ctypes.c_void_p
        except Exception as exc:
            self._init_error = f"init_failed:{type(exc).__name__}"

    def is_available(self) -> bool:
        return self._ax is not None and self._cf is not None and self._init_error is None

    def is_trusted(self) -> bool:
        if not self.is_available():
            return False
        return bool(self._ax.AXIsProcessTrusted())

    def _cf_str(self, text: str) -> ctypes.c_void_p:
        return self._cf.CFStringCreateWithCString(None, text.encode("utf-8"), _kCFStringEncodingUTF8)

    def _copy_attr(self, elem: ctypes.c_void_p, attr_name: str) -> Optional[ctypes.c_void_p]:
        key = self._cf_str(attr_name)
        if not key:
            return None
        val = ctypes.c_void_p(0)
        try:
            err = self._ax.AXUIElementCopyAttributeValue(elem, key, ctypes.byref(val))
            if err != _kAXErrorSuccess or not val.value:
                return None
            return val
        finally:
            self._cf.CFRelease(key)

    def _read_str_attr(self, elem: ctypes.c_void_p, attr_name: str) -> str:
        val = self._copy_attr(elem, attr_name)
        if not val:
            return ""
        try:
            if self._cf.CFGetTypeID(val) != self._cf.CFStringGetTypeID():
                return ""
            buf = ctypes.create_string_buffer(512)
            if self._cf.CFStringGetCString(val, buf, len(buf), _kCFStringEncodingUTF8):
                return buf.value.decode("utf-8", errors="ignore").strip()
            return ""
        finally:
            self._cf.CFRelease(val)

    def _read_bool_attr(self, elem: ctypes.c_void_p, attr_name: str, default: bool = True) -> bool:
        val = self._copy_attr(elem, attr_name)
        if not val:
            return default
        try:
            if self._cf.CFGetTypeID(val) != self._cf.CFBooleanGetTypeID():
                return default
            return bool(self._cf.CFBooleanGetValue(val))
        finally:
            self._cf.CFRelease(val)

    def _copy_children(self, elem: ctypes.c_void_p, attr_name: str = "AXChildren") -> List[ctypes.c_void_p]:
        val = self._copy_attr(elem, attr_name)
        if not val:
            return []
        out: List[ctypes.c_void_p] = []
        try:
            if self._cf.CFGetTypeID(val) != self._cf.CFArrayGetTypeID():
                return []
            count = self._cf.CFArrayGetCount(val)
            for i in range(min(count, 200)):
                item = self._cf.CFArrayGetValueAtIndex(val, i)
                if item:
                    self._cf.CFRetain(item)
                    out.append(ctypes.c_void_p(item))
            return out
        finally:
            self._cf.CFRelease(val)

    def set_focused_text_field_value_verified(
        self,
        app_name: str,
        text: str,
        expected_label: str = "",
        expected_identifier: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Writes `text` into the verified focused AXTextField via AXUIElementSetAttributeValue
        and verifies identity + AXValue read-back on the SAME element handle.
        Never logs `text` and refuses AXSecureTextField or mismatched labels.
        """
        if not self.is_available():
            return {"ok": False, "verified": False, "error": self._init_error or "native_ax_unavailable"}
        if not self.is_trusted():
            return {"ok": False, "verified": False, "error": "accessibility_permission_denied"}
        if not app_name or not isinstance(text, str):
            return {"ok": False, "verified": False, "error": "invalid_input"}

        clean_ident = (expected_identifier or "").strip() if isinstance(expected_identifier, str) else ""
        if not clean_ident:
            return {"ok": False, "verified": False, "error": "target_identity_insufficient"}

        pid = self._find_pid_by_name(app_name)
        if pid is None:
            return {"ok": False, "verified": False, "error": "application_not_running"}

        app_el = self._ax.AXUIElementCreateApplication(pid)
        if not app_el:
            return {"ok": False, "verified": False, "error": "ax_app_element_failed"}

        def _matches_identity(el) -> bool:
            ident = self._read_str_attr(el, "AXIdentifier")
            if ident != clean_ident:
                return False
            if expected_label:
                needle = expected_label.strip().lower()
                candidates = (
                    self._read_str_attr(el, "AXTitle"),
                    self._read_str_attr(el, "AXDescription"),
                    self._read_str_attr(el, "AXPlaceholderValue"),
                    ident,
                )
                if not any(c.strip().lower() == needle for c in candidates if c):
                    return False
            return True

        focused_el = None
        cf_key = None
        cf_val = None
        try:
            focused_el = self._copy_attr(app_el, "AXFocusedUIElement")
            if not focused_el:
                return {"ok": False, "verified": False, "error": "no_focused_element"}

            role = self._read_str_attr(focused_el, "AXRole")
            if role != "AXTextField":
                return {"ok": False, "verified": False, "error": f"unsupported_role:{role or 'unknown'}"}

            if not self._read_bool_attr(focused_el, "AXEnabled", default=False):
                return {"ok": False, "verified": False, "error": "target_disabled"}

            if not _matches_identity(focused_el):
                return {"ok": False, "verified": False, "error": "target_identity_mismatch"}

            cf_key = self._cf_str("AXValue")
            cf_val = self._cf_str(text)
            if not cf_key or not cf_val:
                return {"ok": False, "verified": False, "error": "cf_string_alloc_failed"}

            err = self._ax.AXUIElementSetAttributeValue(focused_el, cf_key, cf_val)
            if err != _kAXErrorSuccess:
                return {"ok": False, "verified": False, "error": f"ax_set_failed:{err}"}

            if not _matches_identity(focused_el):
                return {"ok": False, "verified": False, "error": "target_identity_mismatch"}

            read_back = self._read_str_attr(focused_el, "AXValue")
            verified = (read_back == text.strip())
            return {
                "ok": verified,
                "verified": verified,
                "error": None if verified else "verification_mismatch",
            }
        finally:
            if cf_val:
                self._cf.CFRelease(cf_val)
            if cf_key:
                self._cf.CFRelease(cf_key)
            if focused_el:
                self._cf.CFRelease(focused_el)
            self._cf.CFRelease(app_el)

    @staticmethod
    def _find_pid_by_name(app_name: str) -> Optional[int]:
        try:
            from AppKit import NSWorkspace
            needle = app_name.strip().lower()
            for app in NSWorkspace.sharedWorkspace().runningApplications():
                name = (app.localizedName() or "").strip().lower()
                if name == needle:
                    return int(app.processIdentifier())
        except Exception:
            pass
        return None

    def _select_front_window(self, app_el: ctypes.c_void_p) -> Optional[ctypes.c_void_p]:
        """Prefers AXFocusedWindow -> AXMainWindow -> AXWindows[0] fallback."""
        for attr in ("AXFocusedWindow", "AXMainWindow"):
            win = self._copy_attr(app_el, attr)
            if win:
                return win
        windows = self._copy_children(app_el, "AXWindows")
        if not windows:
            return None
        chosen = windows[0]
        for extra_w in windows[1:]:
            self._cf.CFRelease(extra_w)
        return chosen

    def list_ui_controls(
        self,
        app_name: str,
        roles: Optional[List[str]] = None,
        max_items: int = 25,
        max_depth: int = 6,
        max_visits: int = 120,
        timeout_s: float = 2.0,
    ) -> Dict[str, Any]:
        """Bounded, read-only native AXUIElement traversal. Never mutates UI or reads AXValue."""
        if not self.is_available():
            return {"ok": False, "error": self._init_error or "native_ax_unavailable", "elements": [], "controls": []}
        if not self.is_trusted():
            return {"ok": False, "error": "accessibility_permission_denied", "elements": [], "controls": []}

        allowed_roles = (
            {r for r in roles if r in SUPPORTED_AX_ROLES}
            if roles is not None
            else set(SUPPORTED_AX_ROLES)
        )
        if not allowed_roles:
            return {"ok": False, "error": "unsupported_role", "elements": [], "controls": []}

        pid = self._find_pid_by_name(app_name)
        if pid is None:
            return {"ok": False, "error": "app_not_running", "elements": [], "controls": []}

        app_el = self._ax.AXUIElementCreateApplication(pid)
        if not app_el:
            return {"ok": False, "error": "ax_create_failed", "elements": [], "controls": []}

        limit = max(1, min(100, int(max_items)))
        depth_lim = max(1, min(10, int(max_depth)))
        visit_lim = max(1, min(500, int(max_visits)))
        deadline = time.monotonic() + max(0.2, min(5.0, float(timeout_s)))

        controls: List[Dict[str, Any]] = []
        elements: List[str] = []
        visited = 0
        timed_out = False
        seen_ptrs = set()

        try:
            front_win = self._select_front_window(app_el)
            if not front_win:
                return {
                    "ok": True,
                    "app": app_name,
                    "elements": [],
                    "controls": [],
                    "visited": 0,
                    "limits": {"max_items": limit, "max_depth": depth_lim, "max_visits": visit_lim},
                }

            # Bounded O(1) BFS queue; release every retained child deterministically.
            queue: Deque[tuple[ctypes.c_void_p, int, str]] = deque([(front_win, 0, "AXWindow")])

            try:
                while queue:
                    if time.monotonic() >= deadline:
                        timed_out = True
                        break
                    if len(controls) >= limit or visited >= visit_lim:
                        break
                    elem, depth, path = queue.popleft()
                    ptr = elem.value
                    try:
                        if ptr in seen_ptrs:
                            continue
                        seen_ptrs.add(ptr)
                        visited += 1
                        role = self._read_str_attr(elem, "AXRole")
                        if role == "AXWebArea":
                            continue  # Never traverse web DOM content

                        if role in allowed_roles:
                            label = self._read_str_attr(elem, "AXTitle") or self._read_str_attr(elem, "AXDescription")
                            if label and label.lower() not in EXCLUDED_WINDOW_CHROME:
                                # Fail closed when AXEnabled is absent/unreadable.
                                enabled = self._read_bool_attr(elem, "AXEnabled", default=False)
                                controls.append({"label": label, "role": role, "enabled": enabled, "path": path})
                                if enabled:
                                    elements.append(label)

                        if depth < depth_lim and role in SUPPORTED_AX_CONTAINERS:
                            remaining = visit_lim - visited - len(queue)
                            children = self._copy_children(elem, "AXChildren")
                            for idx, child in enumerate(children):
                                if idx < remaining:
                                    queue.append((child, depth + 1, f"{path}/{role}" if depth > 0 else role))
                                else:
                                    self._cf.CFRelease(child)
                    finally:
                        self._cf.CFRelease(elem)
            finally:
                for leftover, _, _ in queue:
                    self._cf.CFRelease(leftover)
        finally:
            self._cf.CFRelease(app_el)

        return {
            "ok": not timed_out,
            "error": "timeout" if timed_out else None,
            "app": app_name,
            "pid": pid,
            "adapter": "native_ax",
            "elements": elements,
            "controls": controls,
            "visited": visited,
            "discovered_at": time.monotonic(),
            "limits": {"max_items": limit, "max_depth": depth_lim, "max_visits": visit_lim},
        }
