from collections import OrderedDict
import logging
import subprocess
import threading
import time
from typing import Dict, Any
from core.agent_bus import AgentBus
from core.security_manager import SecurityManager
from core.kernel_state import kernel_state, SystemState
from core.capabilities import capability_manager

logger = logging.getLogger("COMMAND_AGENT")

class CommandAgent:
    """
    MAX OS v4.0 Command Agent (Motor Cortex)
    Responsibility: OS-level execution (Apps, Files) delegated through AutonomousTaskEngine.
    """
    def __init__(self, bus: AgentBus):
        self.bus = bus
        self._dedup_lock = threading.Lock()
        self._seen_open_request_ids: OrderedDict[str, float] = OrderedDict()
        self._max_seen_requests = 256
        self.bus.subscribe("EXECUTE_COMMAND_AGENT", self.handle_task)
        self.bus.subscribe("OPEN_APP_REQUEST", self.handle_open)
        self.bus.subscribe("OPEN_APP", self.handle_open_reflex)
        self.bus.subscribe("CLOSE_APP", self.handle_close_reflex)
        self.bus.subscribe("CAMERA_CONTROL", self.handle_camera_control)
        self.bus.subscribe("TAKE_SCREENSHOT", self.handle_screenshot)
        self.bus.subscribe("SEND_MESSAGE", self.handle_send_message)
        
        # 🧩 Register Strategic Capabilities
        capability_manager.register(
            "open_app", 
            "Launches a macOS application by name.",
            {"app": "Name of the app"},
            "EXECUTE_COMMAND_AGENT"
        )
        capability_manager.register(
            "search_web",
            "Triggers a web search in the default browser.",
            {"query": "The search term"},
            "EXECUTE_COMMAND_AGENT"
        )
        capability_manager.register(
            "control_camera",
            "Turns the camera on or off for visual processing.",
            {"action": "Either 'on', 'off', 'start', 'stop', 'enable', or 'disable'"},
            "CAMERA_CONTROL"
        )

    def handle_task(self, payload: Dict[str, Any]):
        action = payload.get("action")
        params = payload.get("params", {})
        
        # 🛑 STRESS GUARD: Block Execution in DEGRADED or DIAGNOSTIC mode
        curr_state = kernel_state.get_state()
        if curr_state in [SystemState.DIAGNOSTIC, SystemState.DEGRADED, SystemState.ERROR]:
             mode_msg = "Degraded" if curr_state == SystemState.DEGRADED else "Diagnostic"
             if curr_state == SystemState.ERROR: mode_msg = "Error/Panic"
             
             logger.warning(f"🛑 CommandAgent: Action '{action}' blocked in {mode_msg} mode.")
             
             self.bus.emit("TASK_COMPLETED", {
                "plan_id": payload.get("plan_id"),
                "task_id": payload.get("task_id"),
                "status": "throttled",
                "result": f"System is in {mode_msg} mode. Execution paused to maintain stability.",
                "request_id": payload.get("request_id")
             })
             
             # Conversational feedback
             feedback = f"Sir, I've paused execution as I am currently in {mode_msg} mode. Memory and reasoning remain active."
             self.bus.emit("AGENT_RESPONSE_COMPLETE", {"text": feedback, "request_id": payload.get("request_id")}, sender="command_agent")
             return

        logger.info(f"🛠️ CommandAgent: Executing '{action}' with {params}")
        
        status = "success"
        error = None
        result_msg = None
        
        try:
            if action == "open_app":
                result_msg = self.handle_open({"app": params.get("app")})
            elif action == "search_app_store":
                self.handle_app_store_search(params.get("query", params.get("app")))
                result_msg = f"Searching App Store for {params.get('app')}"
            elif action == "search_web":
                query = params.get("query")
                self.bus.emit("BROWSER_SEARCH", {"query": query})
                result_msg = f"Web search triggered for {query}"
            else:
                raise ValueError(f"Unknown action: {action}")
        except Exception as e:
            status = "failure"
            error = str(e)
            logger.error(f"❌ CommandAgent Failure: {error}")
        
        # RULE: Confirm achievement and exit with telemetry
        self.bus.emit("TASK_COMPLETED", {
            "plan_id": payload.get("plan_id"),
            "task_id": payload.get("task_id"),
            "status": status,
            "error": error,
            "result": result_msg,
            "request_id": payload.get("request_id")
        })

    def handle_open(self, payload: Dict[str, Any]):
        if kernel_state.get_state() == SystemState.DIAGNOSTIC: return "Open App blocked in Diagnostic Mode."
        
        app_name = payload.get("app", "").strip()
        if not app_name: return "No app name provided."

        from core.permissions import PermissionAction, PermissionDecision, RiskLevel, permission_manager
        perm = permission_manager.check(
            PermissionAction(
                tool_id="command_agent",
                action="open_app",
                risk_level=RiskLevel.MEDIUM,
                target=app_name,
                session_id=str(payload.get("session_id") or ""),
                params={"app": app_name},
            )
        )
        if perm.decision != PermissionDecision.ALLOW:
            return f"Opening '{app_name}' denied by permission policy."
        
        # 🧠 App Intuition Mapping
        APP_MAP = {
            "calendar": "Calendar",
            "vscode": "Visual Studio Code",
            "code": "Visual Studio Code",
            "browser": "Safari",
            "chrome": "Google Chrome",
            "notes": "Notes",
            "sublime": "Sublime Text",
            "terminal": "Terminal",
            "finder": "Finder",
            "settings": "System Settings",
            "app store": "App Store",
            "appstore": "App Store",
            "maps": "Maps",
            "finder": "Finder",
            "music": "Music",
            "calculator": "Calculator",
            "calendar": "Calendar",
            "contacts": "Contacts",
            "messages": "Messages",
            "facetime": "FaceTime",
            "safari": "Safari",
            "whatsapp": "WhatsApp",
            "whstapp": "WhatsApp",
            "whatapp": "WhatsApp",
            "whatsap": "WhatsApp",
            "watsapp": "WhatsApp",
            "watsap": "WhatsApp",
            "whastapp": "WhatsApp",
            "whatspp": "WhatsApp",
            "mail": "Mail",
            "spotify": "Spotify",
            "slack": "Slack",
            "discord": "Discord",
            "reminders": "Reminders",
            "photos": "Photos",
            "preview": "Preview",
        }

        # Normalize name
        target_app = APP_MAP.get(app_name.lower(), app_name)
        lowered = target_app.strip().lower()

        # In-app browser & macOS automation shortcuts (deterministic, offline, shell=False)
        if lowered in ("new tab", "tab", "a new tab", "chrome new tab", "new tab in chrome"):
            return self._chrome_tab_action("new")
        if lowered in ("close tab", "current tab"):
            return self._chrome_tab_action("close")
        if lowered in ("reload tab", "refresh tab", "reload page", "refresh page"):
            return self._chrome_tab_action("reload")
        if lowered in ("screenshot", "screen shot", "a screenshot"):
            return self._take_screenshot()

        # Deduplicate repeated OPEN_APP event delivery for identical request_id
        req_id = payload.get("request_id")
        if req_id:
            rid = str(req_id)
            with self._dedup_lock:
                if rid in self._seen_open_request_ids:
                    logger.info("CommandAgent: Dropping duplicate OPEN_APP request_id=%s.", rid)
                    return f"Duplicate launch request '{rid}' ignored."
                self._seen_open_request_ids[rid] = time.time()
                while len(self._seen_open_request_ids) > self._max_seen_requests:
                    self._seen_open_request_ids.popitem(last=False)

        # Authoritative execution path: delegate app launch to AutonomousTaskEngine
        try:
            logger.info(f"🚀 CommandAgent: Submitting app.launch via AutonomousTaskEngine -> {target_app}")
            from core.tasks import get_task_engine
            from core.tasks.models import TaskStep

            task_sid = str(payload.get("session_id") or "")
            step = TaskStep(
                step_id="s1",
                tool_id="app.launch",
                params={"app_name": target_app},
                description=f"Launch {target_app}",
                max_retries=0,
            )
            engine = get_task_engine()
            rec = engine.plan_request(f"open {target_app}", session_id=task_sid, explicit_steps=[step])
            if rec.status.value == "pending":
                rec = engine.run_task(rec.task_id, session_id=task_sid)
            if rec.status.value == "completed":
                return f"Successfully opened {target_app}"
            if rec.status.value == "awaiting_approval":
                return f"Approval required before opening '{target_app}' (task {rec.task_id})."
            return rec.final_summary or f"Could not find or open application '{target_app}'."
        except Exception as e:
            return f"Error opening '{target_app}': {type(e).__name__}"

    @staticmethod
    def _chrome_tab_action(action: str) -> str:
        """Executes safe AppleScript tab actions inside Google Chrome without shell=True."""
        scripts = {
            "new": (
                'tell application "Google Chrome"\n'
                '  if (count of windows) = 0 then\n'
                '    make new window\n'
                '  else\n'
                '    tell front window to make new tab\n'
                '  end if\n'
                '  activate\n'
                'end tell'
            ),
            "close": (
                'tell application "Google Chrome"\n'
                '  if (count of windows) > 0 then close active tab of front window\n'
                'end tell'
            ),
            "reload": (
                'tell application "Google Chrome"\n'
                '  if (count of windows) > 0 then reload active tab of front window\n'
                'end tell'
            ),
        }
        script = scripts.get(action)
        if not script:
            return "Unsupported browser tab action."
        try:
            res = subprocess.run(
                ["osascript", "-e", script],
                shell=False,
                capture_output=True,
                text=True,
                timeout=8,
            )
            if res.returncode == 0:
                labels = {
                    "new": "Opened a new tab in Google Chrome.",
                    "close": "Closed the active tab in Google Chrome.",
                    "reload": "Reloaded the active tab in Google Chrome.",
                }
                return labels[action]
            return f"Chrome action '{action}' failed: {(res.stderr or 'unknown error').strip()[:120]}"
        except Exception as exc:
            return f"Could not control Google Chrome: {type(exc).__name__}"

    @staticmethod
    def _take_screenshot() -> str:
        """Captures a user-requested macOS screenshot to ~/Desktop safely."""
        import os
        import time
        from pathlib import Path

        dest = Path.home() / "Desktop" / f"MAX_Screenshot_{time.strftime('%Y%m%d_%H%M%S')}.png"
        try:
            res = subprocess.run(
                ["screencapture", "-x", str(dest)],
                shell=False,
                capture_output=True,
                text=True,
                timeout=10,
            )
            if res.returncode == 0 and os.path.exists(dest):
                return f"Screenshot saved to Desktop ({dest.name})."
            return "Screenshot failed. Check Screen Recording permission in System Settings."
        except Exception as exc:
            return f"Screenshot unavailable: {type(exc).__name__}"

    def handle_screenshot(self, payload: Dict[str, Any]):
        """Handles direct TAKE_SCREENSHOT requests immediately without loading the LLM."""
        request_id = payload.get("request_id")
        from core.permissions import PermissionAction, PermissionDecision, RiskLevel, permission_manager
        perm = permission_manager.check(
            PermissionAction(
                tool_id="command_agent",
                action="take_screenshot",
                risk_level=RiskLevel.READ_ONLY,
                target="screen",
                session_id=str(payload.get("session_id") or ""),
            )
        )
        if perm.decision != PermissionDecision.ALLOW:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Screen capture denied by permission policy.",
                "error": "permission_denied",
                "request_id": request_id,
            }, sender="command_agent")
            return
        msg = self._take_screenshot()
        self.bus.emit("AGENT_RESPONSE_COMPLETE", {
            "text": msg,
            "request_id": request_id,
        }, sender="command_agent")

    def handle_send_message(self, payload: Dict[str, Any]):
        """
        Opens messaging app (default WhatsApp), searches for contact, OPENS the first matching chat,
        and types (and optionally sends when auto_send=True) the requested message.
        All UI typing/clicking/sending actions are gated by PermissionManager.
        """
        request_id = payload.get("request_id")
        contact = str(payload.get("contact") or "").strip()
        app_name = str(payload.get("app_name") or "WhatsApp").strip()
        message = str(payload.get("message") or "").strip()
        type_only = bool(payload.get("type_only"))
        auto_send = bool(payload.get("auto_send"))

        if not type_only and not contact:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Who would you like to message, Sir?",
                "request_id": request_id,
            }, sender="command_agent")
            return

        import hashlib
        from core.permissions import PermissionAction, PermissionDecision, RiskLevel, permission_manager
        msg_digest = hashlib.sha256(message.encode("utf-8")).hexdigest()[:12]
        mode = "send" if auto_send else ("type" if message else "open_chat")
        perm = permission_manager.check(
            PermissionAction(
                tool_id="command_agent",
                action="send_message",
                risk_level=RiskLevel.CRITICAL if auto_send else RiskLevel.HIGH,
                target=f"{app_name}:{contact}:{mode}:{msg_digest}",
                session_id=str(payload.get("session_id") or ""),
                requires_confirmation=True,
                params={
                    "app_name": app_name,
                    "contact": contact,
                    "message": message,
                    "type_only": type_only,
                    "auto_send": auto_send,
                },
            ),
            confirmation_token=payload.get("confirmation_token"),
        )
        if perm.decision != PermissionDecision.ALLOW:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"Explicit user confirmation is required before automating {app_name} to {mode} for '{contact or 'active chat'}'.",
                "error": "confirmation_required",
                "confirmation_token": perm.confirmation_token,
                "request_id": request_id,
            }, sender="command_agent")
            return

        # Blind keystroke / coordinate automation is disabled for safety.
        # Verified Accessibility recipient discovery and message submission are deferred to Phase 7.
        logger.warning(
            "CommandAgent: Blocked blind messaging automation for app='%s' (verified AX target unavailable).",
            app_name,
        )
        self.bus.emit("AGENT_RESPONSE_COMPLETE", {
            "text": (
                f"I cannot automatically send messages in {app_name} yet because verified "
                "Accessibility recipient discovery is not available. Blind keystroke automation "
                "is disabled for safety."
            ),
            "ok": False,
            "error": "target_not_verified",
            "request_id": request_id,
        }, sender="command_agent")
        return

        # Blind keystroke / coordinate automation is disabled for safety.
        # Verified Accessibility recipient discovery and message submission are deferred to Phase 7.
        logger.warning(
            "CommandAgent: Blocked blind messaging automation for app='%s' (verified AX target unavailable).",
            app_name,
        )
        self.bus.emit("AGENT_RESPONSE_COMPLETE", {
            "text": (
                f"I cannot automatically send messages in {app_name} yet because verified "
                "Accessibility recipient discovery is not available. Blind keystroke automation "
                "is disabled for safety."
            ),
            "ok": False,
            "error": "target_not_verified",
            "request_id": request_id,
        }, sender="command_agent")
        return

    def handle_open_reflex(self, payload: Dict[str, Any]):
        # Priority 1: Direct 'app' key
        app_name = payload.get("app")
        request_id = payload.get("request_id")
        
        # Priority 2: Fallback to match_groups (Legacy)
        if not app_name:
            match_groups = payload.get("match_groups", [])
            if len(match_groups) >= 2:
                app_name = match_groups[1]
                
        if app_name:
            result_msg = self.handle_open({
                "app": app_name,
                "session_id": str(payload.get("session_id") or ""),
                "request_id": request_id,
            })
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": result_msg,
                "request_id": request_id
            }, sender="command_agent")

    def handle_close_reflex(self, payload: Dict[str, Any]):
        match_groups = payload.get("match_groups", [])
        request_id = payload.get("request_id")
        if len(match_groups) >= 2:
            app_name = str(match_groups[1]).strip()
            from core.permissions import PermissionAction, PermissionDecision, RiskLevel, permission_manager
            perm = permission_manager.check(
                PermissionAction(
                    tool_id="command",
                    action="close_app",
                    risk_level=RiskLevel.HIGH,
                    target=app_name,
                    requires_confirmation=True,
                ),
                confirmation_token=payload.get("confirmation_token"),
            )
            if perm.decision != PermissionDecision.ALLOW:
                self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                    "text": f"Confirmation required before closing {app_name}, Sir.",
                    "error": "confirmation_required",
                    "confirmation_token": perm.confirmation_token,
                    "request_id": request_id,
                }, sender="command_agent")
                return
            try:
                # Safe Execution (requires bound confirmation token)
                SecurityManager.execute_safe(["pkill", "-i", app_name])
                msg = f"Successfully closed {app_name}, Sir."
                logger.info(f"✅ App Closed: {app_name}")
                self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                    "text": msg,
                    "request_id": request_id
                }, sender="command_agent")
            except Exception as e:
                logger.error(f"❌ Failed to close {app_name}: {e}")
                self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                    "text": f"Error closing {app_name}: {str(e)}",
                    "request_id": request_id
                }, sender="command_agent")

    def handle_app_store_search(self, query: str):
        if not query: return
        logger.info(f"🍎 CommandAgent: Searching App Store for -> {query}")
        url = f"https://www.apple.com/us/search/{query.replace(' ', '-')}"
        # 🛡️ Safe Execution
        try:
            SecurityManager.execute_safe(["open", url], check=False)
        except Exception as e:
            logger.error(f"❌ App Store Search Failed: {e}")

    def handle_camera_control(self, payload: Dict[str, Any]):
        """Handles camera on/off commands."""
        action = payload.get("action", "").lower()
        request_id = payload.get("request_id")
        
        # Normalize action
        if action in ["on", "start", "enable", "activate", "open"]:
            logger.info("📹 CommandAgent: Activating camera...")
            self.bus.emit("START_VISION", {"request_id": request_id})
            self.bus.emit("UI_CAMERA_CONTROL", {"action": "on", "request_id": request_id})
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Camera activated, Sir. Visual processing online.",
                "request_id": request_id
            }, sender="command_agent")
        elif action in ["off", "stop", "disable", "deactivate", "close"]:
            logger.info("📹 CommandAgent: Deactivating camera...")
            self.bus.emit("STOP_VISION", {"request_id": request_id})
            self.bus.emit("UI_CAMERA_CONTROL", {"action": "off", "request_id": request_id})
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Camera deactivated, Sir.",
                "request_id": request_id
            }, sender="command_agent")
        else:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Please specify 'on' or 'off' for camera control.",
                "request_id": request_id
            }, sender="command_agent")

    def heartbeat(self):
        self.bus.emit("AGENT_HEARTBEAT", {"agent": "command_agent"})
