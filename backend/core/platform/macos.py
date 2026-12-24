import os
import subprocess
from typing import Any, Dict, List, Optional
import logging

from core.platform import PlatformAdapter

logger = logging.getLogger("PLATFORM_MACOS")


class MacOSAdapter(PlatformAdapter):
    """macOS implementation of PlatformAdapter using native system tools."""

    @property
    def name(self) -> str:
        return "macos"

    def open_application(self, app_name: str) -> bool:
        if not app_name or not app_name.strip():
            return False
        result = subprocess.run(
            ["open", "-a", app_name.strip()],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return result.returncode == 0

    def close_application(self, app_name: str) -> bool:
        if not app_name or not app_name.strip():
            return False
        # Use AppleScript quit for graceful shutdown rather than pkill -i.
        safe_name = app_name.strip().replace("\\", "\\\\").replace('"', '\\"')
        result = subprocess.run(
            ["osascript", "-e", f'tell application "{safe_name}" to quit'],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return result.returncode == 0

    def capture_screenshot(self, output_path: str) -> str:
        if not output_path or not output_path.strip():
            raise ValueError("output_path is required")
        result = subprocess.run(
            ["screencapture", "-x", output_path],
            shell=False,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(f"Screenshot failed: {result.stderr.strip() or result.returncode}")
        if not os.path.exists(output_path) or os.path.getsize(output_path) <= 0:
            raise RuntimeError("Screenshot file was not created or is empty (check Screen Recording permission).")
        return output_path

    def get_frontmost_app(self) -> Optional[str]:
        """Returns the verified name of the frontmost macOS application."""
        script = (
            'tell application "System Events" to get name of first application process '
            'whose frontmost is true'
        )
        try:
            result = subprocess.run(
                ["osascript", "-e", script],
                shell=False,
                capture_output=True,
                text=True,
                timeout=6,
                check=False,
            )
        except subprocess.TimeoutExpired:
            logger.warning("get_frontmost_app timed out.")
            return None
        if result.returncode != 0:
            return None
        name = (result.stdout or "").strip()
        return name or None

    def verify_app_running(self, app_name: str, timeout_s: float = 4.0) -> Dict[str, Any]:
        """Verifies via System Events that an application process is actually running."""
        clean = (app_name or "").strip()
        if not clean:
            return {"ok": False, "running": False, "error": "missing_app_name"}
        safe = clean.replace("\\", "\\\\").replace('"', '\\"')
        script = f'tell application "System Events" to exists (application process "{safe}")'
        try:
            result = subprocess.run(
                ["osascript", "-e", script],
                shell=False,
                capture_output=True,
                text=True,
                timeout=max(0.5, min(10.0, float(timeout_s))),
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "running": False, "app": clean, "error": "timeout"}
        if result.returncode != 0:
            if self._is_accessibility_error(result.stderr):
                return {"ok": False, "running": False, "app": clean, "error": "accessibility_permission_denied"}
            return {"ok": False, "running": False, "app": clean, "error": "verify_failed"}
        running = (result.stdout or "").strip().lower() == "true"
        return {"ok": running, "running": running, "app": clean, "error": None if running else "not_running"}

    @staticmethod
    def _is_accessibility_error(stderr: str) -> bool:
        low = (stderr or "").lower()
        return (
            "not allowed assistive access" in low
            or "-1719" in low
            or "-25211" in low
            or "assistive" in low
        )

    _WINDOW_CHROME_LABELS = frozenset({
        "close button",
        "zoom button",
        "minimise button",
        "minimize button",
        "full screen button",
    })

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

    def list_ui_controls(
        self,
        app_name: Optional[str] = None,
        roles: Optional[List[str]] = None,
        max_items: int = 25,
        max_depth: int = 3,
    ) -> Dict[str, Any]:
        """
        Role-aware bounded Accessibility discovery across window, toolbar,
        toolbar_group, and window_group containers. Never executes actions.
        """
        import time as _time

        requested_roles = (
            [r for r in roles if r in self.SUPPORTED_AX_ROLES]
            if roles is not None
            else sorted(self.SUPPORTED_AX_ROLES)
        )
        if not requested_roles:
            return {"ok": False, "error": "unsupported_role", "elements": [], "controls": []}

        target = (app_name or "").strip() or self.get_frontmost_app()
        if not target:
            return {"ok": False, "error": "no_frontmost_app", "elements": [], "controls": []}

        safe = target.replace("\\", "\\\\").replace('"', '\\"')
        limit = max(1, min(100, int(max_items)))
        depth = max(1, min(4, int(max_depth)))
        role_set_as = "{" + ", ".join(f'"{r}"' for r in requested_roles) + "}"

        script = (
            f'set maxItems to {limit}\n'
            f'set maxVisits to 120\n'
            f'set visited to 0\n'
            f'set allowedRoles to {role_set_as}\n'
            f'set outList to {{}}\n'
            f'on emitCtrl(e, pathTag, allowedRoles, outListRef)\n'
            f'  tell application "System Events"\n'
            f'    set bRole to ""\n'
            f'    try\n'
            f'      set bRole to (role of e) as text\n'
            f'    end try\n'
            f'    if allowedRoles does not contain bRole then return\n'
            f'    set bName to ""\n'
            f'    set bDesc to ""\n'
            f'    set bEn to "true"\n'
            f'    try\n'
            f'      set bName to (name of e) as text\n'
            f'    end try\n'
            f'    try\n'
            f'      set bDesc to (description of e) as text\n'
            f'    end try\n'
            f'    try\n'
            f'      set bEn to (enabled of e) as text\n'
            f'    end try\n'
            f'    set end of outListRef to bName & (ASCII character 9) & bDesc & (ASCII character 9) & bRole & (ASCII character 9) & bEn & (ASCII character 9) & pathTag\n'
            f'  end tell\n'
            f'end emitCtrl\n'
            f'tell application "System Events" to tell process "{safe}"\n'
            f'  if (count of windows) = 0 then return ""\n'
            f'  set w to front window\n'
            f'  try\n'
            f'    repeat with e in (every UI element of w)\n'
            f'      if (count of outList) >= maxItems or visited >= maxVisits then exit repeat\n'
            f'      set visited to visited + 1\n'
            f'      my emitCtrl(e, "window", allowedRoles, outList)\n'
            f'    end repeat\n'
            f'  end try\n'
            f'  if {depth} >= 2 then\n'
            f'    try\n'
            f'      repeat with t in (every toolbar of w)\n'
            f'        if (count of outList) >= maxItems or visited >= maxVisits then exit repeat\n'
            f'        try\n'
            f'          repeat with e in (every UI element of t)\n'
            f'            if (count of outList) >= maxItems or visited >= maxVisits then exit repeat\n'
            f'            set visited to visited + 1\n'
            f'            my emitCtrl(e, "toolbar", allowedRoles, outList)\n'
            f'          end repeat\n'
            f'        end try\n'
            f'        if {depth} >= 3 then\n'
            f'          try\n'
            f'            repeat with tg in (every group of t)\n'
            f'              if (count of outList) >= maxItems or visited >= maxVisits then exit repeat\n'
            f'              try\n'
            f'                repeat with e in (every UI element of tg)\n'
            f'                  if (count of outList) >= maxItems or visited >= maxVisits then exit repeat\n'
            f'                  set visited to visited + 1\n'
            f'                  my emitCtrl(e, "toolbar_group", allowedRoles, outList)\n'
            f'                end repeat\n'
            f'              end try\n'
            f'            end repeat\n'
            f'          end try\n'
            f'        end if\n'
            f'      end repeat\n'
            f'    end try\n'
            f'    try\n'
            f'      repeat with g in (every group of w)\n'
            f'        if (count of outList) >= maxItems or visited >= maxVisits then exit repeat\n'
            f'        try\n'
            f'          repeat with e in (every UI element of g)\n'
            f'            if (count of outList) >= maxItems or visited >= maxVisits then exit repeat\n'
            f'            set visited to visited + 1\n'
            f'            my emitCtrl(e, "window_group", allowedRoles, outList)\n'
            f'          end repeat\n'
            f'        end try\n'
            f'      end repeat\n'
            f'    end try\n'
            f'    try\n'
            f'      repeat with sh in (every sheet of w)\n'
            f'        if (count of outList) >= maxItems or visited >= maxVisits then exit repeat\n'
            f'        try\n'
            f'          repeat with e in (every UI element of sh)\n'
            f'            if (count of outList) >= maxItems or visited >= maxVisits then exit repeat\n'
            f'            set visited to visited + 1\n'
            f'            my emitCtrl(e, "sheet", allowedRoles, outList)\n'
            f'          end repeat\n'
            f'        end try\n'
            f'      end repeat\n'
            f'    end try\n'
            f'    try\n'
            f'      repeat with sg in (every splitter group of w)\n'
            f'        if (count of outList) >= maxItems or visited >= maxVisits then exit repeat\n'
            f'        try\n'
            f'          repeat with e in (every UI element of sg)\n'
            f'            if (count of outList) >= maxItems or visited >= maxVisits then exit repeat\n'
            f'            set visited to visited + 1\n'
            f'            my emitCtrl(e, "split_group", allowedRoles, outList)\n'
            f'          end repeat\n'
            f'        end try\n'
            f'        if {depth} >= 3 then\n'
            f'          try\n'
            f'            repeat with sa in (every scroll area of sg)\n'
            f'              if (count of outList) >= maxItems or visited >= maxVisits then exit repeat\n'
            f'              try\n'
            f'                repeat with e in (every UI element of sa)\n'
            f'                  if (count of outList) >= maxItems or visited >= maxVisits then exit repeat\n'
            f'                  set visited to visited + 1\n'
            f'                  my emitCtrl(e, "split_scroll_area", allowedRoles, outList)\n'
            f'                end repeat\n'
            f'              end try\n'
            f'            end repeat\n'
            f'          end try\n'
            f'        end if\n'
            f'      end repeat\n'
            f'    end try\n'
            f'    try\n'
            f'      repeat with tabg in (every tab group of w)\n'
            f'        if (count of outList) >= maxItems or visited >= maxVisits then exit repeat\n'
            f'        try\n'
            f'          repeat with e in (every UI element of tabg)\n'
            f'            if (count of outList) >= maxItems or visited >= maxVisits then exit repeat\n'
            f'            set visited to visited + 1\n'
            f'            my emitCtrl(e, "tab_group", allowedRoles, outList)\n'
            f'          end repeat\n'
            f'        end try\n'
            f'      end repeat\n'
            f'    end try\n'
            f'    try\n'
            f'      repeat with sa in (every scroll area of w)\n'
            f'        if (count of outList) >= maxItems or visited >= maxVisits then exit repeat\n'
            f'        try\n'
            f'          repeat with e in (every UI element of sa)\n'
            f'            if (count of outList) >= maxItems or visited >= maxVisits then exit repeat\n'
            f'            set visited to visited + 1\n'
            f'            my emitCtrl(e, "scroll_area", allowedRoles, outList)\n'
            f'          end repeat\n'
            f'        end try\n'
            f'      end repeat\n'
            f'    end try\n'
            f'  end if\n'
            f'end tell\n'
            f'set AppleScript\'s text item delimiters to "||"\n'
            f'return outList as text'
        )
        try:
            result = subprocess.run(
                ["osascript", "-e", script],
                shell=False,
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "timeout", "elements": [], "controls": []}
        if result.returncode != 0:
            if self._is_accessibility_error(result.stderr):
                return {"ok": False, "error": "accessibility_permission_denied", "elements": [], "controls": []}
            return {"ok": False, "error": "ui_inspect_failed", "elements": [], "controls": []}

        discovered_at = _time.monotonic()
        controls: List[Dict[str, Any]] = []
        elements: List[str] = []
        for entry in (result.stdout or "").strip().split("||"):
            parts = entry.split("\t")
            if len(parts) < 5:
                continue
            name_raw, desc_raw, role_raw, enabled_raw, path_raw = (p.strip() for p in parts[:5])
            name = "" if name_raw == "missing value" else name_raw
            desc = "" if desc_raw == "missing value" else desc_raw
            label = name or desc
            if not label or label.lower() in self._WINDOW_CHROME_LABELS:
                continue
            if role_raw not in self.SUPPORTED_AX_ROLES:
                continue
            enabled = enabled_raw.lower() != "false"
            controls.append({"label": label, "role": role_raw, "enabled": enabled, "path": path_raw})
            if enabled:
                elements.append(label)
            if len(controls) >= limit:
                break
        return {
            "ok": True,
            "app": target,
            "elements": elements,
            "controls": controls,
            "discovered_at": discovered_at,
            "limits": {"max_items": limit, "max_depth": depth, "max_visits": 120},
        }

    def resolve_ui_control(
        self,
        label: str,
        role: str,
        app_name: Optional[str] = None,
        max_items: int = 25,
        max_depth: int = 3,
    ) -> Dict[str, Any]:
        """
        Strictly resolves a single enabled control matching exact label and exact
        role. Never coerces roles (e.g. AXButton will never match AXTextField).
        """
        clean_label = (label or "").strip()
        clean_role = (role or "").strip()
        if not clean_label:
            return {"ok": False, "error": "missing_label"}
        if clean_role not in self.SUPPORTED_AX_ROLES:
            return {"ok": False, "error": "unsupported_role", "role": clean_role}

        res = self.list_ui_controls(app_name=app_name, roles=[clean_role], max_items=max_items, max_depth=max_depth)
        if not res.get("ok"):
            return {"ok": False, "error": res.get("error")}

        exact = [
            c for c in (res.get("controls") or [])
            if c.get("role") == clean_role and c.get("label", "").lower() == clean_label.lower()
        ]
        if not exact:
            return {"ok": False, "error": "target_not_found", "app": res.get("app"), "label": clean_label, "role": clean_role}
        if len(exact) > 1:
            return {"ok": False, "error": "ambiguous_target", "app": res.get("app"), "label": clean_label, "role": clean_role, "candidates": exact[:10]}
        ctrl = exact[0]
        if not ctrl.get("enabled", True):
            return {"ok": False, "error": "target_disabled", "app": res.get("app"), "control": ctrl}
        return {
            "ok": True,
            "app": res.get("app"),
            "control": ctrl,
            "discovered_at": res.get("discovered_at"),
        }

    def focus_ui_text_field_verified(
        self,
        label: str,
        app_name: Optional[str] = None,
        role: str = "AXTextField",
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """
        Focus-only Accessibility operation for a unique enabled AXTextField.
        Never types, pastes, submits, clicks, or sends keyboard shortcuts.
        Requires AXFocusedUIElement read-back to report verified=True.
        """
        clean_label = (label or "").strip()
        clean_role = (role or "").strip()
        if not clean_label:
            return {"ok": False, "verified": False, "error": "missing_label"}
        if clean_role != "AXTextField":
            return {"ok": False, "verified": False, "error": "unsupported_role", "role": clean_role}

        target = (app_name or "").strip() or self.get_frontmost_app()
        if not target:
            return {"ok": False, "verified": False, "error": "no_frontmost_app"}

        safe_app = target.replace("\\", "\\\\").replace('"', '\\"')
        safe_label = clean_label.replace("\\", "\\\\").replace('"', '\\"')
        do_focus = "false" if dry_run else "true"
        script = (
            f'set maxVisits to 120\n'
            f'set visited to 0\n'
            f'set targetLabel to "{safe_label}"\n'
            f'set matchCount to 0\n'
            f'set matchedEl to missing value\n'
            f'set matchedPath to ""\n'
            f'set matchedEn to "true"\n'
            f'on checkTF(e, pathTag, targetLabel, matchCountRef, matchedElRef, matchedPathRef, matchedEnRef)\n'
            f'  tell application "System Events"\n'
            f'    set bRole to ""\n'
            f'    try\n'
            f'      set bRole to (role of e) as text\n'
            f'    end try\n'
            f'    if bRole is not "AXTextField" then return\n'
            f'    set bName to ""\n'
            f'    set bDesc to ""\n'
            f'    try\n'
            f'      set bName to (name of e) as text\n'
            f'    end try\n'
            f'    try\n'
            f'      set bDesc to (description of e) as text\n'
            f'    end try\n'
            f'    if bName is "missing value" then set bName to ""\n'
            f'    if bDesc is "missing value" then set bDesc to ""\n'
            f'    set effLabel to bName\n'
            f'    if effLabel is "" then set effLabel to bDesc\n'
            f'    if effLabel is targetLabel then\n'
            f'      set contents of matchCountRef to (contents of matchCountRef) + 1\n'
            f'      if (contents of matchCountRef) = 1 then\n'
            f'        set contents of matchedElRef to e\n'
            f'        set contents of matchedPathRef to pathTag\n'
            f'        try\n'
            f'          set contents of matchedEnRef to (enabled of e) as text\n'
            f'        end try\n'
            f'      end if\n'
            f'    end if\n'
            f'  end tell\n'
            f'end checkTF\n'
            f'tell application "System Events" to tell process "{safe_app}"\n'
            f'  if (count of windows) = 0 then return "NO_WINDOW"\n'
            f'  set w to front window\n'
            f'  try\n'
            f'    repeat with e in (every UI element of w)\n'
            f'      if visited >= maxVisits then exit repeat\n'
            f'      set visited to visited + 1\n'
            f'      my checkTF(e, "window", targetLabel, a reference to matchCount, a reference to matchedEl, a reference to matchedPath, a reference to matchedEn)\n'
            f'    end repeat\n'
            f'  end try\n'
            f'  try\n'
            f'    repeat with t in (every toolbar of w)\n'
            f'      if visited >= maxVisits then exit repeat\n'
            f'      try\n'
            f'        repeat with e in (every UI element of t)\n'
            f'          if visited >= maxVisits then exit repeat\n'
            f'          set visited to visited + 1\n'
            f'          my checkTF(e, "toolbar", targetLabel, a reference to matchCount, a reference to matchedEl, a reference to matchedPath, a reference to matchedEn)\n'
            f'        end repeat\n'
            f'      end try\n'
            f'      try\n'
            f'        repeat with tg in (every group of t)\n'
            f'          if visited >= maxVisits then exit repeat\n'
            f'          try\n'
            f'            repeat with e in (every UI element of tg)\n'
            f'              if visited >= maxVisits then exit repeat\n'
            f'              set visited to visited + 1\n'
            f'              my checkTF(e, "toolbar_group", targetLabel, a reference to matchCount, a reference to matchedEl, a reference to matchedPath, a reference to matchedEn)\n'
            f'            end repeat\n'
            f'          end try\n'
            f'        end repeat\n'
            f'      end try\n'
            f'    end repeat\n'
            f'  end try\n'
            f'  try\n'
            f'    repeat with g in (every group of w)\n'
            f'      if visited >= maxVisits then exit repeat\n'
            f'      try\n'
            f'        repeat with e in (every UI element of g)\n'
            f'          if visited >= maxVisits then exit repeat\n'
            f'          set visited to visited + 1\n'
            f'          my checkTF(e, "window_group", targetLabel, a reference to matchCount, a reference to matchedEl, a reference to matchedPath, a reference to matchedEn)\n'
            f'        end repeat\n'
            f'      end try\n'
            f'    end repeat\n'
            f'  end try\n'
            f'  if matchCount = 0 then return "NOT_FOUND"\n'
            f'  if matchCount > 1 then return "AMBIGUOUS" & (ASCII character 9) & (matchCount as text)\n'
            f'  if matchedEn is "false" then return "DISABLED" & (ASCII character 9) & matchedPath\n'
            f'  if {do_focus} then\n'
            f'    try\n'
            f'      set focused of matchedEl to true\n'
            f'    on error\n'
            f'      return "FOCUS_UNSUPPORTED" & (ASCII character 9) & matchedPath\n'
            f'    end try\n'
            f'    set fRole to ""\n'
            f'    set fName to ""\n'
            f'    set fDesc to ""\n'
            f'    try\n'
            f'      set fEl to value of attribute "AXFocusedUIElement"\n'
            f'      set fRole to (role of fEl) as text\n'
            f'      try\n'
            f'        set fName to (name of fEl) as text\n'
            f'      end try\n'
            f'      try\n'
            f'        set fDesc to (description of fEl) as text\n'
            f'      end try\n'
            f'    on error\n'
            f'      return "VERIFY_UNAVAILABLE" & (ASCII character 9) & matchedPath\n'
            f'    end try\n'
            f'    return "FOCUSED" & (ASCII character 9) & matchedPath & (ASCII character 9) & fRole & (ASCII character 9) & fName & (ASCII character 9) & fDesc\n'
            f'  end if\n'
            f'  return "DRY_RUN" & (ASCII character 9) & matchedPath & (ASCII character 9) & "AXTextField" & (ASCII character 9) & matchedEn\n'
            f'end tell'
        )
        try:
            result = subprocess.run(
                ["osascript", "-e", script],
                shell=False,
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "verified": False, "error": "timeout", "status": "uncertain_outcome"}
        if result.returncode != 0:
            if self._is_accessibility_error(result.stderr):
                return {"ok": False, "verified": False, "error": "accessibility_permission_denied"}
            return {"ok": False, "verified": False, "error": "focus_failed", "message": (result.stderr or "").strip()[:160]}

        out_line = (result.stdout or "").strip()
        parts = out_line.split("\t")
        tag = parts[0] if parts else ""
        if tag in ("NOT_FOUND", "NO_WINDOW"):
            return {"ok": False, "verified": False, "error": "target_not_found", "app": target, "label": clean_label}
        if tag == "AMBIGUOUS":
            return {"ok": False, "verified": False, "error": "ambiguous_target", "app": target, "label": clean_label}
        if tag == "DISABLED":
            return {"ok": False, "verified": False, "error": "target_disabled", "app": target, "label": clean_label}
        if tag == "FOCUS_UNSUPPORTED":
            return {"ok": False, "verified": False, "error": "focus_unsupported", "app": target, "label": clean_label}
        if tag == "VERIFY_UNAVAILABLE":
            return {"ok": False, "verified": False, "status": "uncertain_outcome", "error": "focus_verification_unavailable", "app": target, "label": clean_label}
        if tag == "DRY_RUN":
            return {
                "ok": True,
                "dry_run": True,
                "verified": False,
                "app": target,
                "label": clean_label,
                "role": "AXTextField",
                "path": parts[1] if len(parts) > 1 else None,
                "enabled": (parts[3].lower() != "false") if len(parts) > 3 else True,
            }
        if tag == "FOCUSED":
            f_role = parts[2].strip() if len(parts) > 2 else ""
            f_name = "" if (len(parts) <= 3 or parts[3].strip() == "missing value") else parts[3].strip()
            f_desc = "" if (len(parts) <= 4 or parts[4].strip() == "missing value") else parts[4].strip()
            eff = f_name or f_desc
            if f_role == "AXTextField" and eff.lower() == clean_label.lower():
                return {
                    "ok": True,
                    "verified": True,
                    "app": target,
                    "focused": clean_label,
                    "role": "AXTextField",
                    "path": parts[1] if len(parts) > 1 else None,
                }
            return {
                "ok": False,
                "verified": False,
                "status": "uncertain_outcome",
                "error": "focus_verification_mismatch",
                "app": target,
                "label": clean_label,
                "observed_role": f_role,
                "observed_label": eff,
            }
        return {"ok": False, "verified": False, "error": "focus_failed", "message": f"Unexpected AX response: {out_line[:80]}"}

    @classmethod
    def _parse_ax_controls(
        cls,
        raw_output: str,
        max_items: int = 25,
        include_disabled: bool = False,
    ) -> tuple[List[str], List[Dict[str, Any]]]:
        """
        Parses delimited AX records (`name\tDESC\tROLE\tENABLED`) preferring
        `name` over `description`, excluding unlabeled window chrome buttons,
        and bounding output count.
        """
        limit = max(1, min(100, int(max_items)))
        controls: List[Dict[str, Any]] = []
        elements: List[str] = []
        for entry in (raw_output or "").split("||"):
            parts = entry.split("\t")
            if len(parts) < 4:
                # Backward-compatible plain-label format (used by simple mocks/legacy output)
                lbl = entry.strip()
                if not lbl or lbl == "missing value" or lbl.lower() in cls._WINDOW_CHROME_LABELS:
                    continue
                controls.append({"label": lbl, "role": "AXButton", "enabled": True})
                elements.append(lbl)
            else:
                name_raw, desc_raw, role_raw, enabled_raw = (p.strip() for p in parts[:4])
                name = "" if name_raw == "missing value" else name_raw
                desc = "" if desc_raw == "missing value" else desc_raw
                label = name or desc
                if not label or label.lower() in cls._WINDOW_CHROME_LABELS:
                    continue
                role = "AXButton" if (not role_raw or role_raw == "missing value") else role_raw
                enabled = enabled_raw.lower() != "false"
                controls.append({"label": label, "role": role, "enabled": enabled})
                if enabled or include_disabled:
                    elements.append(label)
            if len(controls) >= limit:
                break
        return elements[:limit], controls[:limit]

    def list_ui_elements(
        self,
        app_name: Optional[str] = None,
        max_items: int = 25,
        max_depth: int = 3,
    ) -> Dict[str, Any]:
        """
        Bounded Accessibility discovery via macOS System Events:
        - Prefers `name`, falls back to `description` when `name` is absent.
        - Traverses nested groups up to `max_depth` (1..4) and `max_items` (1..100).
        - Captures `role` and `enabled` state and excludes window-chrome buttons.
        """
        target = (app_name or "").strip() or self.get_frontmost_app()
        if not target:
            return {"ok": False, "error": "no_frontmost_app", "elements": [], "controls": []}
        safe = target.replace("\\", "\\\\").replace('"', '\\"')
        limit = max(1, min(100, int(max_items)))
        depth = max(1, min(4, int(max_depth)))
        script = (
            f'set maxItems to {limit}\n'
            f'set maxVisits to 120\n'
            f'set visited to 0\n'
            f'set outList to {{}}\n'
            f'on emitBtn(b, outListRef)\n'
            f'  tell application "System Events"\n'
            f'    set bName to ""\n'
            f'    set bDesc to ""\n'
            f'    set bRole to "AXButton"\n'
            f'    set bEn to "true"\n'
            f'    try\n'
            f'      set bName to (name of b) as text\n'
            f'    end try\n'
            f'    try\n'
            f'      set bDesc to (description of b) as text\n'
            f'    end try\n'
            f'    try\n'
            f'      set bRole to (role of b) as text\n'
            f'    end try\n'
            f'    try\n'
            f'      set bEn to (enabled of b) as text\n'
            f'    end try\n'
            f'    set end of outListRef to bName & (ASCII character 9) & bDesc & (ASCII character 9) & bRole & (ASCII character 9) & bEn\n'
            f'  end tell\n'
            f'end emitBtn\n'
            f'tell application "System Events" to tell process "{safe}"\n'
            f'  if (count of windows) = 0 then return ""\n'
            f'  set w to front window\n'
            f'  try\n'
            f'    repeat with b in (every button of w)\n'
            f'      if (count of outList) >= maxItems or visited >= maxVisits then exit repeat\n'
            f'      set visited to visited + 1\n'
            f'      my emitBtn(b, outList)\n'
            f'    end repeat\n'
            f'  end try\n'
            f'  if {depth} >= 2 then\n'
            f'    try\n'
            f'      repeat with t in (every toolbar of w)\n'
            f'        if (count of outList) >= maxItems or visited >= maxVisits then exit repeat\n'
            f'        try\n'
            f'          repeat with b in (every button of t)\n'
            f'            if (count of outList) >= maxItems or visited >= maxVisits then exit repeat\n'
            f'            set visited to visited + 1\n'
            f'            my emitBtn(b, outList)\n'
            f'          end repeat\n'
            f'        end try\n'
            f'        if {depth} >= 3 then\n'
            f'          try\n'
            f'            repeat with tg in (every group of t)\n'
            f'              if (count of outList) >= maxItems or visited >= maxVisits then exit repeat\n'
            f'              try\n'
            f'                repeat with b in (every button of tg)\n'
            f'                  if (count of outList) >= maxItems or visited >= maxVisits then exit repeat\n'
            f'                  set visited to visited + 1\n'
            f'                  my emitBtn(b, outList)\n'
            f'                end repeat\n'
            f'              end try\n'
            f'            end repeat\n'
            f'          end try\n'
            f'        end if\n'
            f'      end repeat\n'
            f'    end try\n'
            f'    try\n'
            f'      repeat with g in (every group of w)\n'
            f'        if (count of outList) >= maxItems or visited >= maxVisits then exit repeat\n'
            f'        try\n'
            f'          repeat with b in (every button of g)\n'
            f'            if (count of outList) >= maxItems or visited >= maxVisits then exit repeat\n'
            f'            set visited to visited + 1\n'
            f'            my emitBtn(b, outList)\n'
            f'          end repeat\n'
            f'        end try\n'
            f'      end repeat\n'
            f'    end try\n'
            f'  end if\n'
            f'end tell\n'
            f'set AppleScript\'s text item delimiters to "||"\n'
            f'return outList as text'
        )
        try:
            result = subprocess.run(
                ["osascript", "-e", script],
                shell=False,
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "timeout", "message": f"Accessibility inspection timed out for '{target}'.", "elements": [], "controls": []}
        if result.returncode != 0:
            if self._is_accessibility_error(result.stderr):
                return {
                    "ok": False,
                    "error": "accessibility_permission_denied",
                    "message": "Grant Accessibility permission to MAX in System Settings > Privacy & Security.",
                    "elements": [],
                    "controls": [],
                }
            return {"ok": False, "error": "ui_inspect_failed", "message": (result.stderr or "").strip()[:160], "elements": [], "controls": []}

        elements, controls = self._parse_ax_controls((result.stdout or "").strip(), max_items=limit)
        return {
            "ok": True,
            "app": target,
            "elements": elements,
            "controls": controls,
            "limits": {"max_items": limit, "max_depth": depth, "max_visits": 120},
        }

    @staticmethod
    def _build_bounded_ax_click_script(
        safe_app: str,
        safe_label: str,
        max_visits: int = 120,
        dry_run: bool = False,
    ) -> str:
        """
        Builds a flat, bounded AppleScript mirroring list_ui_elements() across:
          window -> toolbar -> toolbar_group -> window_group.
        Matches name first, description second (exact), rejects missing/ambiguous/disabled.
        """
        do_click = "false" if dry_run else "true"
        return (
            f'set maxVisits to {int(max_visits)}\n'
            f'set visited to 0\n'
            f'set targetLabel to "{safe_label}"\n'
            f'set matchCount to 0\n'
            f'set matchedBtn to missing value\n'
            f'set matchedPath to ""\n'
            f'set matchedRole to "AXButton"\n'
            f'set matchedEn to "true"\n'
            f'on checkBtn(b, pathTag, targetLabel, matchCountRef, matchedBtnRef, matchedPathRef, matchedRoleRef, matchedEnRef)\n'
            f'  tell application "System Events"\n'
            f'    set bName to ""\n'
            f'    set bDesc to ""\n'
            f'    try\n'
            f'      set bName to (name of b) as text\n'
            f'    end try\n'
            f'    try\n'
            f'      set bDesc to (description of b) as text\n'
            f'    end try\n'
            f'    if bName is "missing value" then set bName to ""\n'
            f'    if bDesc is "missing value" then set bDesc to ""\n'
            f'    set effLabel to bName\n'
            f'    if effLabel is "" then set effLabel to bDesc\n'
            f'    if effLabel is targetLabel then\n'
            f'      set contents of matchCountRef to (contents of matchCountRef) + 1\n'
            f'      if (contents of matchCountRef) = 1 then\n'
            f'        set contents of matchedBtnRef to b\n'
            f'        set contents of matchedPathRef to pathTag\n'
            f'        try\n'
            f'          set contents of matchedRoleRef to (role of b) as text\n'
            f'        end try\n'
            f'        try\n'
            f'          set contents of matchedEnRef to (enabled of b) as text\n'
            f'        end try\n'
            f'      end if\n'
            f'    end if\n'
            f'  end tell\n'
            f'end checkBtn\n'
            f'tell application "System Events" to tell process "{safe_app}"\n'
            f'  if (count of windows) = 0 then return "NO_WINDOW"\n'
            f'  set w to front window\n'
            f'  try\n'
            f'    repeat with b in (every button of w)\n'
            f'      if visited >= maxVisits then exit repeat\n'
            f'      set visited to visited + 1\n'
            f'      my checkBtn(b, "window", targetLabel, a reference to matchCount, a reference to matchedBtn, a reference to matchedPath, a reference to matchedRole, a reference to matchedEn)\n'
            f'    end repeat\n'
            f'  end try\n'
            f'  try\n'
            f'    repeat with t in (every toolbar of w)\n'
            f'      if visited >= maxVisits then exit repeat\n'
            f'      try\n'
            f'        repeat with b in (every button of t)\n'
            f'          if visited >= maxVisits then exit repeat\n'
            f'          set visited to visited + 1\n'
            f'          my checkBtn(b, "toolbar", targetLabel, a reference to matchCount, a reference to matchedBtn, a reference to matchedPath, a reference to matchedRole, a reference to matchedEn)\n'
            f'        end repeat\n'
            f'      end try\n'
            f'      try\n'
            f'        repeat with tg in (every group of t)\n'
            f'          if visited >= maxVisits then exit repeat\n'
            f'          try\n'
            f'            repeat with b in (every button of tg)\n'
            f'              if visited >= maxVisits then exit repeat\n'
            f'              set visited to visited + 1\n'
            f'              my checkBtn(b, "toolbar_group", targetLabel, a reference to matchCount, a reference to matchedBtn, a reference to matchedPath, a reference to matchedRole, a reference to matchedEn)\n'
            f'            end repeat\n'
            f'          end try\n'
            f'        end repeat\n'
            f'      end try\n'
            f'    end repeat\n'
            f'  end try\n'
            f'  try\n'
            f'    repeat with g in (every group of w)\n'
            f'      if visited >= maxVisits then exit repeat\n'
            f'      try\n'
            f'        repeat with b in (every button of g)\n'
            f'          if visited >= maxVisits then exit repeat\n'
            f'          set visited to visited + 1\n'
            f'          my checkBtn(b, "window_group", targetLabel, a reference to matchCount, a reference to matchedBtn, a reference to matchedPath, a reference to matchedRole, a reference to matchedEn)\n'
            f'        end repeat\n'
            f'      end try\n'
            f'    end repeat\n'
            f'  end try\n'
            f'  if matchCount = 0 then return "NOT_FOUND"\n'
            f'  if matchCount > 1 then return "AMBIGUOUS" & (ASCII character 9) & (matchCount as text)\n'
            f'  if matchedEn is "false" then return "DISABLED" & (ASCII character 9) & matchedPath\n'
            f'  if {do_click} then\n'
            f'    click matchedBtn\n'
            f'    return "CLICKED" & (ASCII character 9) & matchedPath & (ASCII character 9) & matchedRole & (ASCII character 9) & matchedEn\n'
            f'  end if\n'
            f'  return "DRY_RUN" & (ASCII character 9) & matchedPath & (ASCII character 9) & matchedRole & (ASCII character 9) & matchedEn\n'
            f'end tell'
        )

    def click_ui_element(
        self,
        label: str,
        app_name: Optional[str] = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """Resolves and clicks a unique enabled button across window/toolbar/group containers."""
        clean_label = (label or "").strip()
        if not clean_label:
            return {"ok": False, "error": "missing_label"}
        if clean_label.lower() in self._WINDOW_CHROME_LABELS:
            return {"ok": False, "error": "window_chrome_blocked"}
        target = (app_name or "").strip() or self.get_frontmost_app()
        if not target:
            return {"ok": False, "error": "no_frontmost_app"}

        safe_app = target.replace("\\", "\\\\").replace('"', '\\"')
        safe_label = clean_label.replace("\\", "\\\\").replace('"', '\\"')
        script = self._build_bounded_ax_click_script(safe_app, safe_label, max_visits=120, dry_run=dry_run)
        try:
            result = subprocess.run(
                ["osascript", "-e", script],
                shell=False,
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "timeout", "status": "uncertain_outcome", "message": f"Click timed out on '{clean_label}'."}
        if result.returncode != 0:
            if self._is_accessibility_error(result.stderr):
                return {
                    "ok": False,
                    "error": "accessibility_permission_denied",
                    "message": "Grant Accessibility permission to MAX in System Settings > Privacy & Security.",
                }
            return {"ok": False, "error": "ui_click_failed", "message": (result.stderr or "").strip()[:160]}

        out_line = (result.stdout or "").strip()
        parts = out_line.split("\t")
        status_tag = parts[0] if parts else ""
        if status_tag in ("NOT_FOUND", "NO_WINDOW"):
            return {"ok": False, "error": "target_not_found", "app": target, "label": clean_label}
        if status_tag == "AMBIGUOUS":
            return {"ok": False, "error": "ambiguous_target", "app": target, "label": clean_label}
        if status_tag == "DISABLED":
            return {"ok": False, "error": "target_disabled", "app": target, "label": clean_label, "path": parts[1] if len(parts) > 1 else None}
        if status_tag == "DRY_RUN":
            return {
                "ok": True,
                "dry_run": True,
                "app": target,
                "label": clean_label,
                "path": parts[1] if len(parts) > 1 else None,
                "role": parts[2] if len(parts) > 2 else "AXButton",
                "enabled": (parts[3].lower() != "false") if len(parts) > 3 else True,
            }
        if status_tag == "CLICKED" or out_line == "":
            res: Dict[str, Any] = {"ok": True, "app": target, "clicked": clean_label}
            if len(parts) > 1:
                res["path"] = parts[1]
            if len(parts) > 2:
                res["role"] = parts[2]
            return res
        return {"ok": False, "error": "ui_click_failed", "message": f"Unexpected AX response: {out_line[:80]}"}

    def click_ui_element_verified(
        self,
        label: str,
        app_name: Optional[str] = None,
        verify_change: bool = True,
        deadline_s: float = 1.5,
    ) -> Dict[str, Any]:
        """
        Accessibility-first single-shot click with target validation and bounded
        post-action state verification. Never retries a non-idempotent click.
        """
        import time as _time

        clean_label = (label or "").strip()
        if not clean_label:
            return {"ok": False, "verified": False, "error": "missing_label"}

        pre = self.list_ui_elements(app_name=app_name)
        if not pre.get("ok"):
            return {"ok": False, "verified": False, "error": pre.get("error"), "message": pre.get("message")}

        target_app = pre.get("app") or app_name
        pre_elements = list(pre.get("elements") or [])
        exact = [el for el in pre_elements if el.lower() == clean_label.lower()]
        matches = exact if exact else [el for el in pre_elements if clean_label.lower() in el.lower()]
        if not matches:
            return {"ok": False, "verified": False, "error": "target_not_found", "app": target_app}
        if len(matches) > 1:
            return {
                "ok": False,
                "verified": False,
                "error": "ambiguous_target",
                "app": target_app,
                "candidates": matches[:10],
            }

        chosen = matches[0]
        click_res = self.click_ui_element(chosen, app_name=target_app)
        if not click_res.get("ok"):
            return {**click_res, "verified": False}

        if not verify_change:
            return {**click_res, "verified": False, "state_changed": None}

        deadline = _time.monotonic() + max(0.0, min(5.0, float(deadline_s)))
        post_elements = pre_elements
        state_changed = False
        while True:
            post = self.list_ui_elements(app_name=target_app)
            if post.get("ok"):
                post_elements = list(post.get("elements") or [])
                if post_elements != pre_elements:
                    state_changed = True
                    break
            else:
                # Window/app may have closed or changed focus after click
                state_changed = True
                break
            if _time.monotonic() >= deadline:
                break
            _time.sleep(0.1)

        if state_changed:
            return {
                "ok": True,
                "verified": True,
                "state_changed": True,
                "app": target_app,
                "clicked": chosen,
            }
        return {
            "ok": False,
            "verified": False,
            "state_changed": False,
            "status": "uncertain_outcome",
            "error": "verification_inconclusive",
            "app": target_app,
            "clicked": chosen,
            "message": "Click completed without observable UI change; not retrying automatically.",
        }

    def send_notification(self, title: str, message: str) -> bool:
        safe_title = title.replace("\\", "\\\\").replace('"', '\\"')
        safe_msg = message.replace("\\", "\\\\").replace('"', '\\"')
        script = f'display notification "{safe_msg}" with title "{safe_title}"'
        result = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return result.returncode == 0

    def list_audio_devices(self) -> List[Dict[str, str]]:
        devices: List[Dict[str, str]] = []
        try:
            import pyaudio
            pa = pyaudio.PyAudio()
            try:
                for i in range(pa.get_device_count()):
                    info = pa.get_device_info_by_index(i)
                    devices.append({
                        "index": str(i),
                        "name": str(info.get("name", "")),
                        "max_input_channels": str(info.get("maxInputChannels", 0)),
                        "max_output_channels": str(info.get("maxOutputChannels", 0)),
                    })
            finally:
                pa.terminate()
        except Exception as e:
            logger.warning("Failed to enumerate audio devices: %s", e)
        return devices
