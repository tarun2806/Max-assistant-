import logging
import time
import threading
import uuid
from enum import Enum
from typing import Dict, Any, List, Set, Optional
from core.agent_bus import AgentBus
from core.capabilities import capability_manager
from core.security_manager import SecurityManager

logger = logging.getLogger("EXECUTION_ENGINE")


class TaskState(str, Enum):
    CREATED = "CREATED"
    PLANNING = "PLANNING"
    READY = "READY"
    RUNNING = "RUNNING"
    WAITING = "WAITING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"

class ExecutionEngine:
    """
    MAX OS v4.0 Execution Engine (Closed-Loop Motor Control)
    Responsibility: Executes DAG, monitors for failures, and triggers recovery loops.
    Features: Parallel Execution, Security Gating, Execution Tracing.
    """
    def __init__(self, bus: AgentBus):
        self.bus = bus
        self.active_plans: Dict[str, Dict] = {}
        self.lock = threading.Lock() # 🔒 Concurrency Guard
        self.MAX_REPLANS = 3
        
        # Neural Wiring
        self.bus.subscribe("PLAN_READY", self._load_plan)
        self.bus.subscribe("PLAN_UPDATED", self._update_plan)
        self.bus.subscribe("TASK_COMPLETED", self._on_task_completed)

    def _load_plan(self, payload: Dict[str, Any]):
        dag = payload.get("dag")
        request_id = payload.get("request_id")
        if not dag or not isinstance(dag, dict) or not isinstance(dag.get("tasks"), dict) or not dag["tasks"]:
            logger.warning("ExecutionEngine: Rejected empty or invalid DAG.")
            self.bus.emit("PLAN_FINALIZED", {
                "plan_id": None,
                "outcome": "invalid_plan",
                "trace": [],
                "request_id": request_id,
            })
            return

        plan_id = f"plan_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
        task_states = {tid: TaskState.CREATED for tid in dag["tasks"]}

        with self.lock:
            self.active_plans[plan_id] = {
                "dag": dag,
                "task_states": task_states,
                "completed_tasks": set(),
                "failed_tasks": set(),
                "running_tasks": set(),
                "trace": [],
                "request_id": request_id,
                "replan_count": 0,
                "status": "executing",
            }

        logger.info("⚙️ ExecutionEngine: New Plan '%s' initialized (%d tasks).", plan_id, len(dag["tasks"]))
        self._trigger_eligible_tasks(plan_id)

    def _update_plan(self, payload: Dict[str, Any]):
        """Integrates a recovery DAG into an existing plan."""
        plan_id = payload.get("plan_id")
        new_dag = payload.get("dag")
        
        with self.lock:
            if plan_id in self.active_plans and new_dag:
                plan = self.active_plans[plan_id]
                # Merge tasks and dependencies
                plan["dag"]["tasks"].update(new_dag.get("tasks", {}))
                plan["dag"]["dependencies"].update(new_dag.get("dependencies", {}))
                plan["status"] = "executing"
                plan["replan_count"] += 1
                
                logger.info(f"🔄 ExecutionEngine: Plan '{plan_id}' updated with recovery strategy.")
        
        # Trigger outside lock to avoid long holding if not needed (though dispatch is fast)
        self._trigger_eligible_tasks(plan_id)

    def _trigger_eligible_tasks(self, plan_id: str):
        with self.lock:
            plan = self.active_plans.get(plan_id)
            if not plan or plan["status"] != "executing": return
            
            dag = plan["dag"]
            completed = plan["completed_tasks"]
            failed = plan["failed_tasks"]
            running = plan["running_tasks"]
            tasks = dag["tasks"]
            dependencies = dag.get("dependencies", {})
            
            executed_this_cycle = False
            
            for task_id, task_data in tasks.items():
                # 1. Skip if processed or processing
                if task_id in completed or task_id in failed or task_id in running:
                    continue
                
                # 2. Check Dependencies
                task_deps = dependencies.get(task_id, [])
                if not all(dep in completed for dep in task_deps):
                    continue # dependencies not met
                    
                # 3. Security Check (Gating)
                if task_data.get("agent") == "command_agent":
                    cmd = task_data.get("params", {}).get("command")
                    if cmd and not SecurityManager.validate_command(cmd):
                        logger.error(f"🛡️ Security Block: ExecutionEngine denied task {task_id} (unsafe command).")
                        plan["failed_tasks"].add(task_id)
                        plan["trace"].append({
                            "task_id": task_id,
                            "status": "blocked",
                            "error": "Security Policy Violation",
                            "timestamp": time.time()
                        })
                        continue

                # 4. Resolve target event via CapabilityManager first, then explicit EXECUTE_<AGENT> fallback
                action_name = task_data.get("action", "")
                agent_name = task_data.get("agent", "")
                target_event = capability_manager.resolve_event(action_name)
                if not target_event and agent_name:
                    candidate_event = f"EXECUTE_{agent_name.upper()}"
                    if candidate_event in self.bus.subscribers:
                        target_event = candidate_event

                if not target_event:
                    logger.error("ExecutionEngine: Unknown capability/action '%s' for task %s.", action_name, task_id)
                    plan["failed_tasks"].add(task_id)
                    plan["task_states"][task_id] = TaskState.FAILED
                    plan["last_error"] = f"Unknown capability: {action_name}"
                    plan["trace"].append({
                        "task_id": task_id,
                        "status": "failed",
                        "error": plan["last_error"],
                        "timestamp": time.time(),
                    })
                    continue

                # 5. Dispatch (Parallel Safe)
                running.add(task_id)
                plan["task_states"][task_id] = TaskState.RUNNING

                logger.info("🚀 ExecutionEngine: Dispatching %s (%s -> %s)", task_id, action_name, target_event)

                self.bus.emit(target_event, {
                    "plan_id": plan_id,
                    "task_id": task_id,
                    "action": action_name,
                    "params": task_data.get("params", {}),
                    "request_id": plan["request_id"],
                })
                
                plan["trace"].append({
                    "task_id": task_id,
                    "status": "started",
                    "timestamp": time.time()
                })
                executed_this_cycle = True

            # Completion/Stall Check
            total_tasks = len(tasks)
            if not executed_this_cycle and len(running) == 0:
                # No tasks running, none started. Are we done?
                if len(completed) >= total_tasks:
                   self._finalize_plan_locked(plan_id, "success")
                elif len(failed) > 0:
                   self._handle_stalled_plan_locked(plan_id)

    def _on_task_completed(self, payload: Dict[str, Any]):
        plan_id = payload.get("plan_id")
        task_id = payload.get("task_id")
        status = payload.get("status", "success")
        
        request_id = None
        with self.lock:
            if plan_id not in self.active_plans:
                return
            plan = self.active_plans[plan_id]
            request_id = plan.get("request_id")
            if task_id in plan["running_tasks"]:
                plan["running_tasks"].remove(task_id)
            for entry in reversed(plan["trace"]):
                if entry["task_id"] == task_id and entry["status"] == "started":
                    entry["status"] = status
                    entry["duration"] = time.time() - entry["timestamp"]
                    entry["result"] = str(payload.get("result"))[:100]
                    break

        self.bus.emit("STEP_RESULT", {
            "plan_id": plan_id,
            "task_id": task_id,
            "status": status,
            "result": payload.get("result"),
            "error": payload.get("error"),
            "request_id": request_id,
        })

        with self.lock:
            plan = self.active_plans.get(plan_id)
            if not plan:
                return
            if status == "success":
                plan["completed_tasks"].add(task_id)
                plan["task_states"][task_id] = TaskState.COMPLETED
            else:
                logger.warning("⚠️ Task %s failed in plan %s.", task_id, plan_id)
                plan["failed_tasks"].add(task_id)
                plan["task_states"][task_id] = TaskState.FAILED
                plan["last_error"] = payload.get("error", "Unknown failure")

        self._trigger_eligible_tasks(plan_id)

    def _handle_stalled_plan_locked(self, plan_id: str):
        """Internal handler assumes lock is held by caller OR re-checks."""
        # Note: If called from _trigger_eligible_tasks, lock IS held.
        # Defensive programming: active_plans check
        if plan_id not in self.active_plans: return
        plan = self.active_plans[plan_id]
        if plan["status"] == "paused":
            return
        
        if plan["replan_count"] < self.MAX_REPLANS:
            plan["status"] = "paused"
            logger.info(f"🧠 ExecutionEngine: Plan stalled. Reqd replan ({plan['replan_count']}/{self.MAX_REPLANS})")
            
            failed_task_id = list(plan["failed_tasks"])[-1] if plan["failed_tasks"] else "unknown"
            
            self.bus.emit("REPLAN_REQUEST", {
                "plan_id": plan_id,
                "failed_task_id": failed_task_id,
                "original_dag": plan["dag"],
                "completed_tasks": list(plan["completed_tasks"]),
                "error": plan.get("last_error"),
                "request_id": plan["request_id"],
            })
        else:
            self._finalize_plan_locked(plan_id, "aborted")

    def _finalize_plan_locked(self, plan_id: str, outcome: str):
        if plan_id not in self.active_plans: return
        plan = self.active_plans.pop(plan_id)
        logger.info(f"🏁 ExecutionEngine: Plan {plan_id} finished: {outcome}")
        
        self.bus.emit("PLAN_FINALIZED", {
            "plan_id": plan_id,
            "outcome": outcome,
            "trace": plan["trace"], # Export trace
            "request_id": plan["request_id"]
        })

    def heartbeat(self):
        self.bus.emit("AGENT_HEARTBEAT", {"agent": "execution_engine"})
