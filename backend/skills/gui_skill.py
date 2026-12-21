import logging
import os
import time
from typing import Dict, Any
import pyautogui
from core.agent_bus import AgentBus
from core.capabilities import capability_manager

# Try to import native Mac Quartz for better screen metrics
try:
    import Quartz
    HAS_QUARTZ = True
except ImportError:
    HAS_QUARTZ = False

logger = logging.getLogger("GUI_SKILL")

class GUISkill:
    """
    MAX OS v5.0 GUI Interaction Skill
    Responsibility: Simulating mouse and keyboard actions to interact with the OS.
    """
    def __init__(self, bus: AgentBus):
        self.bus = bus
        
        # PyAutoGUI Safety Settings
        pyautogui.FAILSAFE = True # Move mouse to upper-left to abort
        pyautogui.PAUSE = 0.5     # Add a small delay between actions
        
        # Subscriptions
        self.bus.subscribe("GUI_CLICK", self.handle_click)
        self.bus.subscribe("GUI_TYPE", self.handle_type)
        self.bus.subscribe("GUI_SCREENSHOT", self.handle_screenshot)
        
        # 🧩 Register Strategic Capabilities
        capability_manager.register(
            "click_at_coordinates",
            "Moves the mouse to specific (x, y) coordinates and performs a click.",
            {"x": "Horizontal pixel coordinate", "y": "Vertical pixel coordinate", "clicks": "Number of clicks (1 or 2)"},
            "GUI_CLICK"
        )
        
        capability_manager.register(
            "type_text",
            "Simulates keyboard typing of a specified string.",
            {"text": "Text to type"},
            "GUI_TYPE"
        )
        
        capability_manager.register(
            "capture_screen",
            "Takes a screenshot of the entire screen and returns the file path.",
            {},
            "GUI_SCREENSHOT"
        )

    def handle_click(self, payload: Dict[str, Any]):
        x = payload.get("x")
        y = payload.get("y")
        clicks = int(payload.get("clicks", 1))
        request_id = payload.get("request_id")

        if x is None or y is None:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Sir, I need both X and Y coordinates to perform a click.",
                "request_id": request_id
            })
            return

        try:
            logger.info(f"🖱️ GUI: Clicking at ({x}, {y}) x{clicks}")
            pyautogui.click(x=x, y=y, clicks=clicks)
            
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"Successfully performed {clicks} click(s) at {x}, {y}, Master.",
                "request_id": request_id
            })
        except Exception as e:
            logger.error(f"❌ GUI Click Error: {e}")
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"Could not perform the click: {str(e)}",
                "request_id": request_id
            })

    def handle_type(self, payload: Dict[str, Any]):
        text = payload.get("text")
        request_id = payload.get("request_id")

        if not text:
            return

        try:
            logger.info(f"⌨️ GUI: Typing '{text}'")
            pyautogui.write(text, interval=0.05)
            
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "The text has been typed into the active window, Sir.",
                "request_id": request_id
            })
        except Exception as e:
            logger.error(f"❌ GUI Type Error: {e}")
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"Typing failed: {str(e)}",
                "request_id": request_id
            })

    def handle_screenshot(self, payload: Dict[str, Any]):
        request_id = payload.get("request_id")
        timestamp = int(time.time())
        filename = f"screenshot_{timestamp}.png"
        save_path = os.path.abspath(os.path.join(os.getcwd(), "backend", "data", "vision_cache", filename))
        
        os.makedirs(os.path.dirname(save_path), exist_ok=True)

        try:
            logger.info("📸 GUI: Capturing screen")
            screenshot = pyautogui.screenshot()
            screenshot.save(save_path)
            
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "I've captured the screen, Sir. I'm analyzing it now.",
                "data": {"image_path": save_path},
                "request_id": request_id
            })
        except Exception as e:
            logger.error(f"❌ GUI Screenshot Error: {e}")
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"Screenshot failed: {str(e)}",
                "request_id": request_id
            })
