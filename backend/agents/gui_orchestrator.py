import logging
import time
import os
from typing import Dict, Any, List, Optional, Tuple
from core.agent_bus import AgentBus
from core.capabilities import capability_manager
import pyautogui

# Vision imports
try:
    import Quartz
    import Vision
    from Cocoa import NSURL
    HAS_NATIVE_VISION = True
except ImportError:
    HAS_NATIVE_VISION = False

logger = logging.getLogger("GUI_ORCHESTRATOR")

class GUIOrchestrator:
    """
    MAX OS v5.0 GUI Orchestration Agent
    
    Combines OCR + GUI Control for intelligent screen interaction.
    Can find and interact with UI elements by text label.
    
    Example: "Search for Telegram in App Store"
    1. Takes screenshot
    2. OCR to find "Search" text/field
    3. Clicks on search box
    4. Types "Telegram"
    5. Presses Enter
    """
    
    def __init__(self, bus: AgentBus):
        self.bus = bus
        
        # Cache the last screenshot and OCR results
        self.last_screenshot_path = None
        self.last_ocr_results = []
        self.screenshot_timestamp = 0
        
        # Subscribe to high-level GUI commands
        self.bus.subscribe("GUI_FIND_AND_CLICK", self.handle_find_and_click)
        self.bus.subscribe("GUI_FIND_AND_TYPE", self.handle_find_and_type)
        self.bus.subscribe("GUI_SMART_SEARCH", self.handle_smart_search)
        
        # 🧩 Register Strategic Capabilities
        capability_manager.register(
            "gui_send_message",
            "Sends a message using a desktop app (e.g., WhatsApp, Telegram).",
            {
                "app": "App name (WhatsApp, Telegram, Messages)",
                "recipient": "Person to send to",
                "message": "Content of the message"
            },
            "GUI_SEND_MESSAGE"
        )
        
        capability_manager.register(
            "gui_save_note",
            "Opens Notes app and saves user dictated content.",
            {"content": "Text to save in notes"},
            "GUI_SAVE_NOTE"
        )
        
        capability_manager.register(
            "gui_create_project",
            "Creates a new project in creative apps like Premiere Pro.",
            {"app": "App name"},
            "GUI_CREATE_PROJECT"
        )
        
        # Subscribe to Macros
        self.bus.subscribe("GUI_SEND_MESSAGE", self.handle_send_message)
        self.bus.subscribe("GUI_SAVE_NOTE", self.handle_save_note)
        self.bus.subscribe("GUI_CREATE_PROJECT", self.handle_create_project)
        
        logger.info("🎯 GUIOrchestrator: Intelligent GUI control online.")
    
    def _take_screenshot(self) -> str:
        """Captures current screen and returns file path."""
        timestamp = int(time.time() * 1000)
        filename = f"gui_screenshot_{timestamp}.png"
        save_dir = os.path.abspath(os.path.join(os.getcwd(), "backend", "data", "vision_cache"))
        os.makedirs(save_dir, exist_ok=True)
        save_path = os.path.join(save_dir, filename)
        
        logger.info("📸 GUI Orchestrator: Capturing screen...")
        screenshot = pyautogui.screenshot()
        screenshot.save(save_path)
        
        self.last_screenshot_path = save_path
        self.screenshot_timestamp = time.time()
        
        return save_path
    
    def _perform_ocr(self, image_path: str) -> List[Dict[str, Any]]:
        """Performs OCR on image and returns text with bounding boxes."""
        if not HAS_NATIVE_VISION:
            logger.error("❌ Mac Vision framework not available")
            return []
        
        try:
            input_url = NSURL.fileURLWithPath_(image_path)
            request_handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(input_url, None)
            
            # Get screen dimensions for coordinate conversion
            screen_width, screen_height = pyautogui.size()
            
            results = []
            
            def completion_handler(request, error):
                if error:
                    logger.error(f"OCR Error: {error}")
                    return
                    
                observations = request.results()
                if observations:
                    for observation in observations:
                        top_candidates = observation.topCandidates_(1)
                        if top_candidates:
                            text = str(top_candidates[0].string())
                            confidence = float(top_candidates[0].confidence())
                            
                            # Get bounding box (normalized 0-1 coordinates)
                            bbox = observation.boundingBox()
                            
                            # Convert to screen pixels (Vision uses bottom-left origin)
                            x_normalized = bbox.origin.x
                            y_normalized = bbox.origin.y
                            w_normalized = bbox.size.width
                            h_normalized = bbox.size.height
                            
                            # Convert to pixel coordinates (flip Y axis)
                            x_pixel = int(x_normalized * screen_width)
                            y_pixel = int((1 - y_normalized - h_normalized) * screen_height)
                            w_pixel = int(w_normalized * screen_width)
                            h_pixel = int(h_normalized * screen_height)
                            
                            # Center point
                            center_x = x_pixel + (w_pixel // 2)
                            center_y = y_pixel + (h_pixel // 2)
                            
                            results.append({
                                "text": text,
                                "confidence": confidence,
                                "x": x_pixel,
                                "y": y_pixel,
                                "w": w_pixel,
                                "h": h_pixel,
                                "center_x": center_x,
                                "center_y": center_y
                            })
            
            request = Vision.VNRecognizeTextRequest.alloc().initWithCompletionHandler_(completion_handler)
            request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
            
            success, error = request_handler.performRequests_error_([request], None)
            if not success:
                logger.error(f"OCR Request Failed: {error}")
                return []
            
            self.last_ocr_results = results
            logger.info(f"👁️ OCR: Found {len(results)} text elements")
            
            return results
            
        except Exception as e:
            logger.error(f"❌ OCR Exception: {e}")
            return []
    
    def _find_text_element(self, search_text: str, fuzzy: bool = True) -> Optional[Dict[str, Any]]:
        """Finds UI element by text label. Returns element with coordinates."""
        search_lower = search_text.lower()
        
        best_match = None
        best_score = 0
        
        for element in self.last_ocr_results:
            element_text = element['text'].lower()
            
            if fuzzy:
                # Fuzzy match: check if search text is contained in element
                if search_lower in element_text:
                    score = element['confidence'] * (len(search_lower) / len(element_text))
                    if score > best_score:
                        best_score = score
                        best_match = element
            else:
                # Exact match
                if element_text == search_lower:
                    if element['confidence'] > best_score:
                        best_score = element['confidence']
                        best_match = element
        
        if best_match:
            logger.info(f"✅ Found '{search_text}' → '{best_match['text']}' at ({best_match['center_x']}, {best_match['center_y']})")
        else:
            logger.warning(f"⚠️ Could not find '{search_text}' on screen")
        
        return best_match
    
    def handle_find_and_click(self, payload: Dict[str, Any]):
        """
        Finds a UI element by text and clicks on it.
        Payload: {"text": "Search", "request_id": "..."}
        """
        search_text = payload.get("text")
        request_id = payload.get("request_id")
        
        if not search_text:
            return

        from core.permissions import PermissionAction, PermissionDecision, RiskLevel, permission_manager
        perm = permission_manager.check(
            PermissionAction(
                tool_id="gui_orchestrator",
                action="find_and_click",
                risk_level=RiskLevel.HIGH,
                target=str(search_text),
                requires_confirmation=True,
            ),
            confirmation_token=payload.get("confirmation_token"),
        )
        if perm.decision != PermissionDecision.ALLOW:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"User confirmation is required before clicking '{search_text}'.",
                "error": "confirmation_required",
                "confirmation_token": perm.confirmation_token,
                "request_id": request_id,
            })
            return

        try:
            # Step 1: Screenshot
            screenshot_path = self._take_screenshot()
            
            # Step 2: OCR
            self._perform_ocr(screenshot_path)
            
            # Step 3: Find element
            element = self._find_text_element(search_text)
            
            if not element:
                self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                    "text": f"I couldn't locate '{search_text}' on the screen, Sir.",
                    "request_id": request_id
                })
                return
            
            # Step 4: Click
            pyautogui.click(element['center_x'], element['center_y'])
            time.sleep(0.3)
            
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"Clicked on '{element['text']}' successfully, Master.",
                "request_id": request_id
            })
            
        except Exception as e:
            logger.error(f"❌ Find and Click Error: {e}")
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"GUI interaction failed: {str(e)}",
                "request_id": request_id
            })
    
    def handle_find_and_type(self, payload: Dict[str, Any]):
        """
        Finds a text field and types into it.
        Payload: {"field": "Search", "text": "Telegram", "request_id": "..."}
        """
        field_name = payload.get("field")
        text_to_type = payload.get("text")
        request_id = payload.get("request_id")
        
        if not field_name or not text_to_type:
            return

        import hashlib
        from core.permissions import PermissionAction, PermissionDecision, RiskLevel, permission_manager
        digest = hashlib.sha256(str(text_to_type).encode("utf-8")).hexdigest()[:12]
        perm = permission_manager.check(
            PermissionAction(
                tool_id="gui_orchestrator",
                action="find_and_type",
                risk_level=RiskLevel.HIGH,
                target=f"{field_name}:{digest}",
                requires_confirmation=True,
            ),
            confirmation_token=payload.get("confirmation_token"),
        )
        if perm.decision != PermissionDecision.ALLOW:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"User confirmation is required before typing into '{field_name}'.",
                "error": "confirmation_required",
                "confirmation_token": perm.confirmation_token,
                "request_id": request_id,
            })
            return

        try:
            # Screenshot and OCR
            screenshot_path = self._take_screenshot()
            self._perform_ocr(screenshot_path)
            
            # Find field
            element = self._find_text_element(field_name)
            
            if not element:
                self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                    "text": f"I couldn't find the '{field_name}' field, Sir.",
                    "request_id": request_id
                })
                return
            
            # Click to focus
            pyautogui.click(element['center_x'], element['center_y'])
            time.sleep(0.3)
            
            # Select all existing text and replace
            pyautogui.hotkey('command', 'a')
            time.sleep(0.1)
            
            # Type new text
            pyautogui.write(text_to_type, interval=0.05)
            
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"Typed '{text_to_type}' into '{field_name}', Sir.",
                "request_id": request_id
            })
            
        except Exception as e:
            logger.error(f"❌ Find and Type Error: {e}")
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"Typing operation failed: {str(e)}",
                "request_id": request_id
            })
    
    def handle_smart_search(self, payload: Dict[str, Any]):
        """
        Intelligent search operation: Find search box, type query, press Enter.
        Payload: {"query": "Telegram", "app": "App Store", "request_id": "..."}
        """
        query = payload.get("query")
        app_name = payload.get("app", "the application")
        request_id = payload.get("request_id")
        
        if not query:
            return

        import hashlib
        from core.permissions import PermissionAction, PermissionDecision, RiskLevel, permission_manager
        query_digest = hashlib.sha256(str(query).encode("utf-8")).hexdigest()[:12]
        perm = permission_manager.check(
            PermissionAction(
                tool_id="gui_orchestrator",
                action="smart_search",
                risk_level=RiskLevel.HIGH,
                target=f"{app_name}:{query_digest}",
                session_id=str(payload.get("session_id") or ""),
                requires_confirmation=True,
            ),
            confirmation_token=payload.get("confirmation_token"),
        )
        if perm.decision != PermissionDecision.ALLOW:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"User confirmation is required before searching in {app_name}.",
                "error": "confirmation_required",
                "confirmation_token": perm.confirmation_token,
                "request_id": request_id,
            })
            return
        
        try:
            logger.info(f"🔍 Smart Search: '{query}' in {app_name}")
            
            # Step 1: Screenshot and OCR
            screenshot_path = self._take_screenshot()
            self._perform_ocr(screenshot_path)
            
            # Step 2: Try to find search box (common labels)
            search_keywords = ["Search", "search", "Find", "find", "Query"]
            search_element = None
            
            for keyword in search_keywords:
                search_element = self._find_text_element(keyword, fuzzy=True)
                if search_element:
                    break
            
            if not search_element:
                self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                    "text": f"I couldn't locate a search field in {app_name}, Sir.",
                    "request_id": request_id
                })
                return
            
            # Step 3: Click on search box
            pyautogui.click(search_element['center_x'], search_element['center_y'])
            time.sleep(0.4)
            
            # Step 4: Clear existing text
            pyautogui.hotkey('command', 'a')
            time.sleep(0.1)
            
            # Step 5: Type query
            pyautogui.write(query, interval=0.05)
            time.sleep(0.3)
            
            # Step 6: Press Enter to search
            pyautogui.press('return')
            
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"Initiated search for '{query}' in {app_name}, Master.",
                "request_id": request_id
            })
            
        except Exception as e:
            logger.error(f"❌ Smart Search Error: {e}")
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"Search operation failed: {str(e)}",
                "request_id": request_id
            })
    
    # --- HIGH LEVEL MACROS ---
    
    def handle_send_message(self, payload: Dict[str, Any]):
        """
        Macro: Open App -> Search/Find Contact -> Type Message -> Send.
        """
        app = payload.get("app")
        recipient = payload.get("recipient")
        message = payload.get("message")
        request_id = payload.get("request_id")
        
        logger.info(f"📨 GUI Sending Message: to {recipient} on {app} (length={len(str(message or ''))})")

        import hashlib
        from core.permissions import PermissionAction, PermissionDecision, RiskLevel, permission_manager
        msg_digest = hashlib.sha256(str(message or "").encode("utf-8")).hexdigest()[:12]
        perm = permission_manager.check(
            PermissionAction(
                tool_id="gui_orchestrator",
                action="send_message",
                risk_level=RiskLevel.CRITICAL,
                target=f"{app}:{recipient}:{msg_digest}",
                requires_confirmation=True,
            ),
            confirmation_token=payload.get("confirmation_token"),
        )
        if perm.decision != PermissionDecision.ALLOW:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"Explicit user confirmation is required before sending a message to {recipient} on {app}.",
                "error": "confirmation_required",
                "confirmation_token": perm.confirmation_token,
                "request_id": request_id,
            })
            return

        try:
            # 1. Open App
            self.bus.emit("OPEN_APP_REQUEST", {"app": app})
            time.sleep(3.0) # Wait for app launch
            
            # 2. Focus Search (Cmd+F usually works for WhatsApp/Telegram)
            # OR try to click "Search"
            
            # Try Shortcut first (Faster)
            pyautogui.hotkey('command', 'f')
            time.sleep(0.5)
            
            # Type Recipient
            pyautogui.write(recipient, interval=0.05)
            time.sleep(1.0) # Wait for search results
            
            # Press Down then Enter to select first contact
            pyautogui.press('down')
            time.sleep(0.1)
            pyautogui.press('return')
            time.sleep(1.0) # Wait for chat to open
            
            # 3. Type Message
            pyautogui.write(message, interval=0.05)
            time.sleep(0.5)
            
            # 4. Send
            pyautogui.press('return')
            
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"Message sent to {recipient} on {app}, Sir.",
                "request_id": request_id
            })
            
        except Exception as e:
            logger.error(f"❌ Send Message Macro Error: {e}")
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"Failed to send message: {str(e)}",
                "request_id": request_id
            })

    def handle_save_note(self, payload: Dict[str, Any]):
        """
        Macro: Open Notes -> Create New Note -> Type Content.
        """
        content = payload.get("content")
        request_id = payload.get("request_id")
        
        logger.info("GUI Save Note requested (length=%d)", len(str(content or "")))

        import hashlib
        from core.permissions import PermissionAction, PermissionDecision, RiskLevel, permission_manager
        content_digest = hashlib.sha256(str(content or "").encode("utf-8")).hexdigest()[:12]
        perm = permission_manager.check(
            PermissionAction(
                tool_id="gui_orchestrator",
                action="save_note",
                risk_level=RiskLevel.HIGH,
                target=f"Notes:{content_digest}",
                session_id=str(payload.get("session_id") or ""),
                requires_confirmation=True,
            ),
            confirmation_token=payload.get("confirmation_token"),
        )
        if perm.decision != PermissionDecision.ALLOW:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "User confirmation is required before creating and typing a note.",
                "error": "confirmation_required",
                "confirmation_token": perm.confirmation_token,
                "request_id": request_id,
            })
            return
        
        try:
            # 1. Open App
            self.bus.emit("OPEN_APP_REQUEST", {"app": "Notes"})
            time.sleep(2.0)
            
            # 2. Create New Note (Cmd+N standard on Mac)
            pyautogui.hotkey('command', 'n')
            time.sleep(0.5)
            
            # 3. Type Content
            pyautogui.write(content, interval=0.05)
            
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Note saved successfully, Sir.",
                "request_id": request_id
            })
            
        except Exception as e:
            logger.error(f"❌ Save Note Macro Error: {e}")
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"Failed to save note: {str(e)}",
                "request_id": request_id
            })

    def handle_create_project(self, payload: Dict[str, Any]):
        """
        Macro: Open App -> Find 'New Project' -> Click.
        """
        app = payload.get("app")
        request_id = payload.get("request_id")
        
        from core.permissions import PermissionAction, PermissionDecision, RiskLevel, permission_manager
        perm = permission_manager.check(
            PermissionAction(
                tool_id="gui_orchestrator",
                action="create_project",
                risk_level=RiskLevel.HIGH,
                target=str(app),
                requires_confirmation=True,
            ),
            confirmation_token=payload.get("confirmation_token"),
        )
        if perm.decision != PermissionDecision.ALLOW:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"Explicit user confirmation is required before creating a project in {app}.",
                "error": "confirmation_required",
                "confirmation_token": perm.confirmation_token,
                "request_id": request_id,
            })
            return

        try:
             # 1. Open App
            self.bus.emit("OPEN_APP_REQUEST", {"app": app})
            time.sleep(5.0) # Heavy apps like Premiere take time
            
            # 2. Find "New Project" via OCR
            screenshot_path = self._take_screenshot()
            self._perform_ocr(screenshot_path)
            
            # Look for variations
            btn = self._find_text_element("New Project")
            if not btn:
                btn = self._find_text_element("Create New")
            
            if btn:
                pyautogui.click(btn['center_x'], btn['center_y'])
                self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                    "text": f"Created new project in {app}, Sir.",
                    "request_id": request_id
                })
            else:
                # Fallback: Keyboard shortcut (Cmd+Option+N often?)
                # Or just report error
                self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                   "text": f"I opened {app}, but couldn't find the 'New Project' button. Please create it manually.",
                   "request_id": request_id
                })
                
        except Exception as e:
            logger.error(f"❌ Create Project Macro Error: {e}")
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"Failed to create project: {str(e)}",
                "request_id": request_id
            })
