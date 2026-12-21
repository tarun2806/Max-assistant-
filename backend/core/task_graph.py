import uuid
from enum import Enum
from typing import List, Dict, Any, Optional

class TaskStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    BLOCKED = "blocked"

class Task:
    def __init__(self, agent: str, action: str, params: Dict[str, Any] = None, dependencies: List[str] = None):
        self.id = str(uuid.uuid4())[:8]
        self.agent = agent
        self.action = action
        self.params = params or {}
        self.dependencies = dependencies or []
        self.status = TaskStatus.PENDING
        self.result = None
        self.error = None

    def to_dict(self):
        return {
            "id": self.id,
            "agent": self.agent,
            "action": self.action,
            "params": self.params,
            "dependencies": self.dependencies,
            "status": self.status.value,
            "result": self.result,
            "error": self.error
        }

class TaskGraph:
    """
    MAX OS v3.0 Task Graph (DAG)
    Manages the execution flow of multi-step cognitive plans.
    """
    def __init__(self, goal: str):
        self.goal = goal
        self.tasks: Dict[str, Task] = {}

    def add_task(self, agent: str, action: str, params: Dict[str, Any] = None, dependencies: List[str] = None) -> Task:
        task = Task(agent, action, params, dependencies)
        self.tasks[task.id] = task
        return task

    def get_executable_tasks(self) -> List[Task]:
        """Returns tasks that have all dependencies met and are pending."""
        executable = []
        for task in self.tasks.values():
            if task.status == TaskStatus.PENDING:
                # Check if all dependencies are completed
                deps_met = True
                for dep_id in task.dependencies:
                    dep = self.tasks.get(dep_id)
                    if not dep or dep.status != TaskStatus.COMPLETED:
                        deps_met = False
                        break
                
                if deps_met:
                    executable.append(task)
        return executable

    def update_task_status(self, task_id: str, status: TaskStatus, result: Any = None, error: str = None):
        if task_id in self.tasks:
            task = self.tasks[task_id]
            task.status = status
            if result is not None:
                task.result = result
            if error is not None:
                task.error = error

    def is_complete(self) -> bool:
        return all(t.status == TaskStatus.COMPLETED for t in self.tasks.values())

    def has_errors(self) -> bool:
        return any(t.status == TaskStatus.FAILED for t in self.tasks.values())

    def to_dict(self):
        return {
            "goal": self.goal,
            "tasks": {t.id: t.to_dict() for t in self.tasks.values()},
            "dependencies": {t.id: t.dependencies for t in self.tasks.values()},
            "complete": self.is_complete(),
            "failed": self.has_errors()
        }
