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
            f'property maxItems : {limit}\n'
            f'property maxDepth : {depth}\n'
            f'property maxVisits : 120\n'
            f'property visited : 0\n'
            f'property outList : {{}}\n'
            f'on collectButtons(container, curDepth)\n'
            f'  if (count of outList) >= maxItems or visited >= maxVisits or curDepth > maxDepth then return\n'
            f'  tell application "System Events"\n'
            f'    try\n'
            f'      set btnList to buttons of container\n'
            f'      repeat with b in btnList\n'
            f'        if (count of outList) >= maxItems or visited >= maxVisits then return\n'
            f'        set visited to visited + 1\n'
            f'        set bName to ""\n'
            f'        set bDesc to ""\n'
            f'        set bRole to "AXButton"\n'
            f'        set bEn to "true"\n'
            f'        try\n'
            f'          set bName to (name of b) as text\n'
            f'        end try\n'
            f'        try\n'
            f'          set bDesc to (description of b) as text\n'
            f'        end try\n'
            f'        try\n'
            f'          set bRole to (role of b) as text\n'
            f'        end try\n'
            f'        try\n'
            f'          set bEn to (enabled of b) as text\n'
            f'        end try\n'
            f'        set end of outList to bName & (ASCII character 9) & bDesc & (ASCII character 9) & bRole & (ASCII character 9) & bEn\n'
            f'      end repeat\n'
            f'    end try\n'
            f'    if curDepth < maxDepth then\n'
            f'      try\n'
            f'        set grpList to groups of container\n'
            f'        repeat with g in grpList\n'
            f'          if (count of outList) >= maxItems or visited >= maxVisits then return\n'
            f'          my collectButtons(g, curDepth + 1)\n'
            f'        end repeat\n'
            f'      end try\n'
            f'    end if\n'
            f'  end tell\n'
            f'end collectButtons\n'
            f'set visited to 0\n'
            f'set outList to {{}}\n'
            f'tell application "System Events" to tell process "{safe}"\n'
            f'  if (count of windows) = 0 then return ""\n'
            f'  my collectButtons(front window, 1)\n'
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

    def click_ui_element(self, label: str, app_name: Optional[str] = None) -> Dict[str, Any]:
        """Clicks a named button in the target or frontmost window via Accessibility APIs."""
        clean_label = (label or "").strip()
        if not clean_label:
            return {"ok": False, "error": "missing_label"}
        target = (app_name or "").strip() or self.get_frontmost_app()
        if not target:
            return {"ok": False, "error": "no_frontmost_app"}

        safe_app = target.replace("\\", "\\\\").replace('"', '\\"')
        safe_label = clean_label.replace("\\", "\\\\").replace('"', '\\"')
        script = (
            f'tell application "System Events" to tell process "{safe_app}"\n'
            f'  click button "{safe_label}" of front window\n'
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
            return {"ok": False, "error": "timeout", "status": "uncertain_outcome", "message": f"Click timed out on '{clean_label}'."}
        if result.returncode != 0:
            if self._is_accessibility_error(result.stderr):
                return {
                    "ok": False,
                    "error": "accessibility_permission_denied",
                    "message": "Grant Accessibility permission to MAX in System Settings > Privacy & Security.",
                }
            return {"ok": False, "error": "ui_click_failed", "message": (result.stderr or "").strip()[:160]}
        return {"ok": True, "app": target, "clicked": clean_label}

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
