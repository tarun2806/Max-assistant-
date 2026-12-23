import hashlib
import logging
import os
import time
from typing import Dict, Any
import pyautogui
from core.agent_bus import AgentBus
from core.capabilities import capability_manager
from core.config import DATA_DIR
from core.permissions import PermissionAction, PermissionDecision, RiskLevel, permission_manager

try:
    import Quartz
    HAS_QUARTZ = True
except ImportError:
    HAS_QUARTZ = False

logger = logging.getLogger("GUI_SKILL")


class GUISkill:
    """
    MAX OS GUI Interaction Skill.
    Observation (screenshot) is READ_ONLY; mouse/keyboard actions require
    exact target-bound user confirmation via PermissionManager.
    """

    def __init__(self, bus: AgentBus):
        self.bus = bus

        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = 0.5

        self.bus.subscribe("GUI_CLICK", self.handle_click)
        self.bus.subscribe("GUI_TYPE", self.handle_type)
        self.bus.subscribe("GUI_SCREENSHOT", self.handle_screenshot)

        capability_manager.register(
            "click_at_coordinates",
            "Moves the mouse to specific (x, y) coordinates and performs a click.",
            {"x": "Horizontal pixel coordinate", "y": "Vertical pixel coordinate", "clicks": "Number of clicks (1 or 2)"},
            "GUI_CLICK",
            risk_level=RiskLevel.HIGH,
            requires_confirmation=True,
            category="gui",
            platform="macos",
        )
        capability_manager.register(
            "type_text",
            "Simulates keyboard typing of a specified string.",
            {"text": "Text to type"},
            "GUI_TYPE",
            risk_level=RiskLevel.HIGH,
            requires_confirmation=True,
            category="gui",
            platform="macos",
        )
        capability_manager.register(
            "capture_screen",
            "Takes a screenshot of the entire screen and returns the file path.",
            {},
            "GUI_SCREENSHOT",
            risk_level=RiskLevel.READ_ONLY,
            requires_confirmation=False,
            category="observation",
            platform="macos",
        )

    def handle_click(self, payload: Dict[str, Any]):
        x = payload.get("x")
        y = payload.get("y")
        clicks = int(payload.get("clicks", 1))
        request_id = payload.get("request_id")

        if x is None or y is None:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Sir, I need both X and Y coordinates to perform a click.",
                "request_id": request_id,
            })
            return

        # Screen-bounds validation (fail closed if screen size unavailable)
        try:
            screen_w, screen_h = pyautogui.size()
            if not (0 <= x < screen_w and 0 <= y < screen_h):
                self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                    "text": f"Coordinates ({x}, {y}) are outside screen bounds ({screen_w}x{screen_h}).",
                    "error": "out_of_bounds",
                    "request_id": request_id,
                })
                return
        except Exception:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Unable to determine screen bounds; click rejected for safety.",
                "error": "bounds_unavailable",
                "request_id": request_id,
            })
            return

        target = f"{x},{y}x{clicks}"
        perm = permission_manager.check(
            PermissionAction(
                tool_id="gui_skill",
                action="click",
                risk_level=RiskLevel.HIGH,
                target=target,
                requires_confirmation=True,
            ),
            confirmation_token=payload.get("confirmation_token"),
        )
        if perm.decision != PermissionDecision.ALLOW:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "User confirmation is required before clicking on the screen.",
                "error": "confirmation_required",
                "confirmation_token": perm.confirmation_token,
                "request_id": request_id,
            })
            return

        try:
            logger.info("GUI: Clicking at (%s, %s) x%s", x, y, clicks)
            pyautogui.click(x=x, y=y, clicks=clicks)
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"Successfully performed {clicks} click(s) at {x}, {y}, Master.",
                "request_id": request_id,
            })
        except Exception as e:
            logger.error("GUI Click Error: %s", e)
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"Could not perform the click: {e}",
                "request_id": request_id,
            })

    def handle_type(self, payload: Dict[str, Any]):
        text = payload.get("text")
        request_id = payload.get("request_id")

        if not text:
            return

        text_digest = hashlib.sha256(str(text).encode("utf-8")).hexdigest()[:16]
        perm = permission_manager.check(
            PermissionAction(
                tool_id="gui_skill",
                action="type_text",
                risk_level=RiskLevel.HIGH,
                target=text_digest,
                requires_confirmation=True,
            ),
            confirmation_token=payload.get("confirmation_token"),
        )
        if perm.decision != PermissionDecision.ALLOW:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "User confirmation is required before typing into the active window.",
                "error": "confirmation_required",
                "confirmation_token": perm.confirmation_token,
                "request_id": request_id,
            })
            return

        try:
            logger.info("GUI: Typing text (length=%d).", len(text))
            pyautogui.write(text, interval=0.05)
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "The text has been typed into the active window, Sir.",
                "request_id": request_id,
            })
        except Exception as e:
            logger.error("GUI Type Error: %s", e)
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"Typing failed: {e}",
                "request_id": request_id,
            })

    def handle_screenshot(self, payload: Dict[str, Any]):
        request_id = payload.get("request_id")
        perm = permission_manager.check(
            PermissionAction(
                tool_id="gui_skill",
                action="capture_screen",
                risk_level=RiskLevel.READ_ONLY,
                target="screen",
            )
        )
        if perm.decision != PermissionDecision.ALLOW:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Screen capture denied by permission policy.",
                "error": "permission_denied",
                "request_id": request_id,
            })
            return

        timestamp = int(time.time())
        filename = f"screenshot_{timestamp}.png"
        cache_dir = DATA_DIR / "vision_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        save_path = str((cache_dir / filename).resolve(strict=False))

        try:
            logger.info("GUI: Capturing screen")
            screenshot = pyautogui.screenshot()
            screenshot.save(save_path)
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "I've captured the screen, Sir. I'm analyzing it now.",
                "data": {"image_path": save_path},
                "request_id": request_id,
            })
        except Exception as e:
            logger.error("GUI Screenshot Error: %s", e)
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"Screenshot failed: {e}",
                "request_id": request_id,
            })
