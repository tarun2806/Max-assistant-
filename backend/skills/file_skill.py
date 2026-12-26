import os
import logging
from typing import Dict, Any
from core.agent_bus import AgentBus
from core.security_manager import SecurityManager
from core.capabilities import capability_manager
from core.permissions import PermissionAction, PermissionDecision, RiskLevel, permission_manager

logger = logging.getLogger("SKILL_FILE_SYSTEM")

class FileSkill:
    """
    MAX OS v4.0 File System Skill
    Manages local file operations and search with Safe Access Control (SAC).
    """
    def __init__(self, bus: AgentBus):
        self.bus = bus
        self.bus.subscribe("FILE_SEARCH_REQUEST", self.handle_search)
        self.bus.subscribe("FILE_OPEN_REQUEST", self.handle_open)
        self.bus.subscribe("FILE_CREATE_REQUEST", self.handle_create)
        self.bus.subscribe("EXECUTE_FILE_SKILL", self.handle_task)
        
        # 🧩 Register Strategic Capabilities
        capability_manager.register(
            "create_file",
            "Creates a new file with content at a specified path.",
            {"path": "Full file path", "content": "Text content"},
            "EXECUTE_FILE_SKILL",
            risk_level=RiskLevel.HIGH,
            requires_confirmation=True,
            category="filesystem",
        )
        capability_manager.register(
            "print_file",
            "Sends a local file to the default system printer.",
            {"path": "Full file path"},
            "EXECUTE_FILE_SKILL",
            risk_level=RiskLevel.HIGH,
            requires_confirmation=True,
            category="filesystem",
        )

    def handle_task(self, payload: Dict[str, Any]):
        action = payload.get("action")
        params = payload.get("params", {})
        
        if action == "create_file":
            self.handle_create({
                "path": params.get("path"),
                "content": params.get("content", ""),
                "request_id": payload.get("request_id")
            })
        elif action == "print_file":
            self.handle_print({
                "path": params.get("path"),
                "request_id": payload.get("request_id")
            })

    def handle_create(self, payload: Dict[str, Any]):
        path = payload.get("path")
        content = payload.get("content", "")
        request_id = payload.get("request_id")
        plan_id = payload.get("plan_id")
        task_id = payload.get("task_id")
        
        if not path:
            if plan_id:
                self.bus.emit("TASK_COMPLETED", {"plan_id": plan_id, "task_id": task_id, "status": "failure", "error": "Missing path"})
            return
        
        # Expand user path (e.g. ~/Desktop)
        full_path = os.path.expanduser(path)
        
        # 🛡️ Security Check
        if not SecurityManager.validate_path(full_path, "write"):
            error_msg = "Security protocols: Write access denied for requested path."
            self.bus.emit("SPEAK_REQUEST", {"text": f"I cannot create files in that directory due to security protocols, Sir."})
            if plan_id:
                self.bus.emit("TASK_COMPLETED", {"plan_id": plan_id, "task_id": task_id, "status": "failure", "error": error_msg, "request_id": request_id})
            return

        import hashlib
        content_digest = hashlib.sha256(str(content).encode("utf-8")).hexdigest()[:12]
        perm = permission_manager.check(
            PermissionAction(
                tool_id="file_skill",
                action="create_file",
                risk_level=RiskLevel.HIGH,
                target=f"{full_path}:{content_digest}",
                session_id=str(payload.get("session_id") or ""),
                requires_confirmation=True,
            ),
            confirmation_token=payload.get("confirmation_token"),
        )
        if perm.decision != PermissionDecision.ALLOW:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"User confirmation is required before creating {path}.",
                "error": "confirmation_required",
                "confirmation_token": perm.confirmation_token,
                "request_id": request_id,
            })
            if plan_id:
                self.bus.emit("TASK_COMPLETED", {"plan_id": plan_id, "task_id": task_id, "status": "failure", "error": "confirmation_required", "request_id": request_id})
            return

        try:
            logger.info(f"📂 Skill: Creating file -> {full_path}")
            os.makedirs(os.path.dirname(full_path), exist_ok=True)
            with open(full_path, "w") as f:
                f.write(content)
            
            response = f"I've created the file at {path}, Sir."
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": response,
                "request_id": request_id
            })
            
            # RULE: Signal completion
            if plan_id:
                self.bus.emit("TASK_COMPLETED", {
                    "plan_id": plan_id,
                    "task_id": task_id,
                    "status": "success",
                    "result": f"File created: {path}",
                    "request_id": request_id
                })
        except Exception as e:
            logger.error(f"❌ File Creation Error: {e}")
            self.bus.emit("SPEAK_REQUEST", {"text": "I encountered a permission error while creating the file, Sir."})
            if plan_id:
                self.bus.emit("TASK_COMPLETED", {"plan_id": plan_id, "task_id": task_id, "status": "failure", "error": str(e), "request_id": request_id})

    def handle_search(self, payload: Dict[str, Any]):
        query = payload.get("query")
        logger.info(f"📂 Skill: Searching for '{query}'")
        
        # macOS 'mdfind' for rapid metadata search
        try:
            # 🛡️ Safe Execution
            process = SecurityManager.execute_safe(["mdfind", "-name", query], capture_output=True, text=True)
            results = process.stdout.split('\n')
            
            results = [r for r in results if r]
            if results:
                response = f"I found several matches, Sir. The top result is {os.path.basename(results[0])}."
                self.bus.emit("FILE_FOUND", {"path": results[0]})
            else:
                response = "I couldn't find any files matching that description, Sir."
            
            self.bus.emit("SPEAK_REQUEST", {"text": response})
        except Exception as e:
            logger.error(f"❌ Search Error: {e}")
            self.bus.emit("SPEAK_REQUEST", {"text": "My indexing systems are currently syncing, Sir."})

    def handle_open(self, payload: Dict[str, Any]):
        path = payload.get("path")
        if not path:
            return
        full_path = os.path.expanduser(path)
        if not SecurityManager.validate_path(full_path, "read"):
            logger.warning("Security Block: Denied open access to %s", full_path)
            self.bus.emit("SPEAK_REQUEST", {"text": "Security protocols prevent me from opening that file, Sir."})
            return
        try:
            SecurityManager.execute_safe(["open", full_path])
            self.bus.emit("SPEAK_REQUEST", {"text": f"Opening requested file, Sir."})
        except Exception as e:
            logger.error(f"❌ Open Error: {e}")
            self.bus.emit("SPEAK_REQUEST", {"text": "I cannot open that file, Sir."})

    def handle_print(self, payload: Dict[str, Any]):
        path = payload.get("path")
        request_id = payload.get("request_id")
        plan_id = payload.get("plan_id")
        task_id = payload.get("task_id")
        
        if not path:
             if plan_id:
                self.bus.emit("TASK_COMPLETED", {"plan_id": plan_id, "task_id": task_id, "status": "failure", "error": "No path provided"})
             return
             
        full_path = os.path.expanduser(path)
        
        if not SecurityManager.validate_path(full_path, "read"):
             error_msg = "Security protocols: Read access denied for printing."
             self.bus.emit("SPEAK_REQUEST", {"text": "Security protocols prevent me from accessing that file for printing."})
             if plan_id:
                  self.bus.emit("TASK_COMPLETED", {"plan_id": plan_id, "task_id": task_id, "status": "failure", "error": error_msg, "request_id": request_id})
             return

        perm = permission_manager.check(
            PermissionAction(
                tool_id="file_skill",
                action="print_file",
                risk_level=RiskLevel.HIGH,
                target=full_path,
                session_id=str(payload.get("session_id") or ""),
                requires_confirmation=True,
            ),
            confirmation_token=payload.get("confirmation_token"),
        )
        if perm.decision != PermissionDecision.ALLOW:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"User confirmation is required before printing {os.path.basename(full_path)}.",
                "error": "confirmation_required",
                "confirmation_token": perm.confirmation_token,
                "request_id": request_id,
            })
            if plan_id:
                self.bus.emit("TASK_COMPLETED", {"plan_id": plan_id, "task_id": task_id, "status": "failure", "error": "confirmation_required", "request_id": request_id})
            return

        logger.info(f"🖨️ Skill: Printing file -> {full_path}")
        try:
            # 🛡️ Safe Execution
            SecurityManager.execute_safe(["lp", full_path])
            
            self.bus.emit("SPEAK_REQUEST", {"text": f"Sending {os.path.basename(full_path)} to the printer, Sir."})
            
            if plan_id:
                self.bus.emit("TASK_COMPLETED", {
                    "plan_id": plan_id,
                    "task_id": task_id,
                    "status": "success",
                    "result": f"Sent to printer: {os.path.basename(full_path)}",
                    "request_id": request_id
                })
        except Exception as e:
             self.bus.emit("SPEAK_REQUEST", {"text": "I couldn't establish a link with your printer, Sir."})
             if plan_id:
                  self.bus.emit("TASK_COMPLETED", {"plan_id": plan_id, "task_id": task_id, "status": "failure", "error": str(e), "request_id": request_id})

    def heartbeat(self):
        self.bus.emit("AGENT_HEARTBEAT", {"agent": "skill_file_system"})
