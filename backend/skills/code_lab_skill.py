import os
import subprocess
import logging
import uuid
from typing import Dict, Any
from core.agent_bus import AgentBus
from core.capabilities import capability_manager

logger = logging.getLogger("CODE_LAB_SKILL")

class CodeLabSkill:
    """
    MAX OS v5.0 Code Brewing Lab
    Responsibility: Autonomous script writing and execution for complex system tasks.
    """
    def __init__(self, bus: AgentBus):
        self.bus = bus
        self.workspace = os.path.abspath(os.path.join(os.getcwd(), "backend", "data", "code_lab"))
        os.makedirs(self.workspace, exist_ok=True)
        
        # Subscriptions
        self.bus.subscribe("EXECUTE_CODE_LAB", self.handle_execution)
        
        # 🧩 Register Strategic Capabilities
        capability_manager.register(
            "execute_python_script",
            "Writes and executes a Python script to perform complex system operations or calculations.",
            {
                "script_content": "The full Python code to execute",
                "script_name": "Optional name for the script (defaults to random uuid)"
            },
            "EXECUTE_CODE_LAB"
        )

    def handle_execution(self, payload: Dict[str, Any]):
        script_content = payload.get("script_content")
        script_name = payload.get("script_name", f"task_{uuid.uuid4().hex[:8]}.py")
        request_id = payload.get("request_id")

        if not script_content:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Sir, I need the actual code to brew the script.",
                "request_id": request_id
            })
            return

        # Ensure .py extension
        if not script_name.endswith(".py"):
            script_name += ".py"

        script_path = os.path.join(self.workspace, script_name)
        
        logger.info(f"🧪 Brewing script: {script_name}")
        
        try:
            # Write the script
            with open(script_path, "w") as f:
                f.write(script_content)

            # Execute the script
            # We run it in a subprocess to prevent it from crashing the main OS
            # Note: In a real production environment, this should be containerized or heavily sandboxed.
            result = subprocess.run(
                ["python3", script_path],
                capture_output=True,
                text=True,
                timeout=30 # 30 second limit
            )

            stdout = result.stdout.strip()
            stderr = result.stderr.strip()
            exit_code = result.returncode

            if exit_code == 0:
                response_text = f"Master, the code execution was successful. Output:\n\n```text\n{stdout}\n```"
                if not stdout:
                    response_text = "Master, the script executed successfully but returned no output."
            else:
                response_text = f"Sir, there was an error in the code execution:\n\n```text\n{stderr}\n```"

            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": response_text,
                "data": {
                    "stdout": stdout,
                    "stderr": stderr,
                    "exit_code": exit_code,
                    "script_path": script_path
                },
                "request_id": request_id
            })

        except subprocess.TimeoutExpired:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Sir, the code execution timed out (30s limit exceeded). I've halted the process.",
                "request_id": request_id
            })
        except Exception as e:
            logger.error(f"❌ Code Lab Error: {e}")
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"An unexpected error occurred in the lab: {str(e)}",
                "request_id": request_id
            })
