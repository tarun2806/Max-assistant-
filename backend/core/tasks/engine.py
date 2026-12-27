import concurrent.futures
import hashlib
import inspect
import json
import logging
import re
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from core.permissions import (
    PermissionAction,
    PermissionDecision,
    PermissionManager,
    RiskLevel,
    permission_manager as default_permission_manager,
)
from core.tasks.models import StepStatus, TaskRecord, TaskStatus, TaskStep, ToolSpec
from core.tasks.registry import ToolRegistry, build_default_tool_registry
from core.tasks.store import TaskStore

logger = logging.getLogger("TASK_ENGINE")


def _params_target_digest(tool_id: str, params: Dict[str, Any], task_id: str = "") -> str:
    """Canonical SHA-256 binding approval tokens to the exact task, tool, and parameters."""
    canonical = json.dumps(
        {"task_id": task_id or "", "tool_id": tool_id, "params": params},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _topological_sort(steps: List[TaskStep]) -> List[TaskStep]:
    """Dependency-aware DAG ordering; raises ValueError on cycles or unknown deps."""
    by_id = {s.step_id: s for s in steps}
    if len(by_id) != len(steps):
        raise ValueError("Duplicate step_id in task plan.")

    state: Dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    ordered: List[TaskStep] = []

    def _visit(step: TaskStep) -> None:
        st = state.get(step.step_id, 0)
        if st == 1:
            raise ValueError(f"Dependency cycle detected at step '{step.step_id}'.")
        if st == 2:
            return
        state[step.step_id] = 1
        for dep_id in step.depends_on:
            if dep_id not in by_id:
                raise ValueError(f"Step '{step.step_id}' depends on unknown step '{dep_id}'.")
            _visit(by_id[dep_id])
        state[step.step_id] = 2
        ordered.append(step)

    for s in steps:
        _visit(s)
    return ordered


def _plan_clause(clause: str, idx: int) -> Optional[TaskStep]:
    """Deterministically maps a natural-language clause to a structured TaskStep."""
    text = clause.strip()
    low = text.lower()
    step_id = f"s{idx}"

    # Specific desktop workflow clauses (checked before generic file/app patterns)
    m = re.match(r"^(?:verify|confirm|check)\s+(?:that\s+)?(?:app(?:lication)?\s+)?(.+?)\s+is\s+running$", low)
    if m:
        return TaskStep(step_id=step_id, tool_id="app.verify_running", params={"app_name": text[m.start(1):m.end(1)].strip()}, description=text, expected_keys=["running"])

    m = re.match(r"^(?:inspect|list|show)\s+(?:the\s+)?(?:accessible\s+)?(?:ui|controls|buttons|elements)(?:\s+(?:in|of|for)\s+(.+))?$", low)
    if m:
        app_target = text[m.start(1):m.end(1)].strip() if m.group(1) else ""
        params = {"app_name": app_target} if app_target else {}
        return TaskStep(step_id=step_id, tool_id="ui.inspect_elements", params=params, description=text, expected_keys=["elements"])

    m = re.match(r"^click\s+(?:the\s+)?(?:button\s+)?[\"']?([^\"']+?)[\"']?(?:\s+in\s+(.+))?$", low)
    if m:
        lbl = text[m.start(1):m.end(1)].strip()
        params = {"label": lbl}
        if m.group(2):
            params["app_name"] = text[m.start(2):m.end(2)].strip()
        return TaskStep(step_id=step_id, tool_id="ui.click_verified", params=params, description=text, max_retries=0, expected_keys=["verified"])

    m = re.match(r"^(?:list|show)\s+(?:files\s+in\s+|dir\s+|directory\s+)?(.+)$", low)
    if m:
        return TaskStep(step_id=step_id, tool_id="fs.list_dir", params={"path": text[m.start(1):].strip()}, description=text)

    m = re.match(r"^(?:read|view|inspect)\s+(?:file\s+)?(.+)$", low)
    if m:
        return TaskStep(step_id=step_id, tool_id="fs.read_file", params={"path": text[m.start(1):].strip()}, description=text)

    m = re.match(r"^(?:delete|remove)\s+(?:file\s+)?(.+)$", low)
    if m:
        return TaskStep(step_id=step_id, tool_id="fs.delete_file", params={"path": text[m.start(1):].strip()}, description=text, max_retries=0)

    m = re.match(r"^(?:open|launch)\s+(.+)$", low)
    if m:
        return TaskStep(step_id=step_id, tool_id="app.launch", params={"app_name": text[m.start(1):].strip()}, description=text)

    m = re.match(r"^(?:close|quit)\s+(.+)$", low)
    if m:
        return TaskStep(step_id=step_id, tool_id="app.close", params={"app_name": text[m.start(1):].strip()}, description=text, max_retries=0)

    m = re.match(r"^(?:search memory for|recall)\s+(.+)$", low)
    if m:
        return TaskStep(step_id=step_id, tool_id="memory.search", params={"query": text[m.start(1):].strip()}, description=text)

    m = re.match(r"^(?:fetch|scrape)\s+(https?://\S+)$", low)
    if m:
        return TaskStep(step_id=step_id, tool_id="browser.scrape_pinned", params={"url": text[m.start(1):].strip()}, description=text)

    if re.match(r"^(?:check|show|explain|get)?\s*(?:the\s+|my\s+)?system\s+(?:status|overview|health)$", low):
        return TaskStep(step_id=step_id, tool_id="system.overview", params={}, description=text)

    if re.match(r"^(?:check|show|get|what\s+is)?\s*(?:the\s+|my\s+)?(?:active|frontmost|current)\s+app(?:lication)?$", low):
        return TaskStep(step_id=step_id, tool_id="system.active_app", params={}, description=text)

    return None


class AutonomousTaskEngine:
    """
    Central, bounded, permission-enforced autonomous task execution engine.

    Guarantees:
      - Structured DAG plans validated before execution (no cycles, no unknown tools).
      - Parameter-bound single-use approval tokens via PermissionManager.
      - Strict timeouts, bounded exponential-backoff retries ONLY for idempotent tools.
      - Verification inspects actual result['ok'] and expected_keys.
      - Persistent redacted task records via TaskStore.
      - Instant per-task cancellation that halts subsequent steps.
    """

    def __init__(
        self,
        registry: Optional[ToolRegistry] = None,
        store: Optional[TaskStore] = None,
        perm_mgr: Optional[PermissionManager] = None,
        browser_manager=None,
    ):
        if registry is None:
            if browser_manager is None:
                try:
                    from core.control.browser_manager import get_shared_browser_manager
                    browser_manager = get_shared_browser_manager()
                except Exception:
                    browser_manager = None
            self.browser_manager = browser_manager
            self.registry = build_default_tool_registry(browser_manager=self.browser_manager)
        else:
            reg_mgr = getattr(registry, "browser_manager", None)
            if browser_manager is not None and reg_mgr is not None and reg_mgr is not browser_manager:
                raise ValueError("Injected registry browser_manager does not match engine browser_manager.")
            self.registry = registry
            self.browser_manager = reg_mgr if reg_mgr is not None else browser_manager
        self.store = store or TaskStore()
        self.permissions = perm_mgr or default_permission_manager
        self._lock = threading.RLock()
        self._active: Dict[str, TaskRecord] = {}
        self._cancelled: set = set()
        self._running_tasks: set = set()
        self._cancel_events: Dict[str, threading.Event] = {}
        self._active_workers: Dict[str, threading.Thread] = {}
        self._pending_tokens: Dict[Tuple[str, str], str] = {}  # (task_id, step_id) -> token
        self._session_current_task: Dict[str, Tuple[str, int]] = {}  # session_id -> (task_id, generation)
        self._session_gen_counter: Dict[str, int] = {}
        self._tts_reservations: Dict[str, Tuple[str, str, int]] = {}  # dispatch_id -> (task_id, session_id, generation)

    def get_task_generation(self, task_id: str, session_id: str = "") -> Optional[int]:
        """Returns the current ownership generation for task_id in session_id, if it is the owner."""
        sid = session_id or ""
        with self._lock:
            owner = self._session_current_task.get(sid)
            if owner is not None and owner[0] == task_id:
                return owner[1]
        return None

    def can_publish_task_result(
        self,
        task_id: str,
        session_id: str = "",
        generation: Optional[int] = None,
    ) -> bool:
        """
        Single authoritative guard preventing cancelled or superseded tasks from
        publishing stale results, events, or TTS speech.
        """
        sid = session_id or ""
        with self._lock:
            if task_id in self._cancelled:
                return False
            owner = self._session_current_task.get(sid)
            if owner is None or owner[0] != task_id:
                return False
            if generation is not None and owner[1] != int(generation):
                return False
            return True

    def publish_if_current(
        self,
        task_id: str,
        session_id: str = "",
        generation: Optional[int] = None,
        publish=None,
    ) -> bool:
        """
        Atomically validates task ownership and invokes a fast, non-blocking
        publication callback under the engine RLock so supersession or
        cancellation cannot interleave between validation and publication.
        """
        sid = session_id or ""
        with self._lock:
            if task_id in self._cancelled:
                return False
            owner = self._session_current_task.get(sid)
            if owner is None or owner[0] != task_id:
                return False
            if generation is not None and owner[1] != int(generation):
                return False
            if callable(publish):
                ret = publish()
                if inspect.isawaitable(ret):
                    if inspect.iscoroutine(ret):
                        ret.close()
                    raise TypeError("publish_if_current requires a synchronous non-awaitable callback.")
            return True

    def reserve_tts_dispatch(self, task_id: str, session_id: str, generation: int, dispatch_id: str) -> bool:
        """Creates a single-use TTS dispatch reservation bound to the current task owner."""
        if not task_id or not dispatch_id or isinstance(generation, bool) or not isinstance(generation, int):
            return False
        sid = session_id or ""
        with self._lock:
            if task_id in self._cancelled:
                return False
            owner = self._session_current_task.get(sid)
            if owner is None or owner != (task_id, generation):
                return False
            self._tts_reservations[dispatch_id] = (task_id, sid, generation)
            return True

    def consume_tts_dispatch(self, dispatch_id: str, task_id: str, session_id: str, generation: int) -> bool:
        """Atomically consumes a single-use TTS reservation if the task is still current."""
        ok, _ = self.launch_tts_if_current(dispatch_id, task_id, session_id, generation, launch=None)
        return ok

    def launch_tts_if_current(
        self,
        dispatch_id: str,
        task_id: str,
        session_id: str,
        generation: int,
        launch=None,
    ):
        """
        Atomically validates and consumes a single-use TTS dispatch reservation, then
        executes the short synchronous process-launch callback before releasing _lock.
        Rejects awaitable callbacks explicitly.
        """
        if not task_id or not dispatch_id or isinstance(generation, bool) or not isinstance(generation, int):
            return False, None
        sid = session_id or ""
        with self._lock:
            entry = self._tts_reservations.pop(dispatch_id, None)
            if entry is None or entry != (task_id, sid, generation):
                return False, None
            if task_id in self._cancelled:
                return False, None
            owner = self._session_current_task.get(sid)
            if owner is None or owner != (task_id, generation):
                return False, None
            if launch is None:
                return True, None
            ret = launch()
            if inspect.isawaitable(ret):
                if inspect.iscoroutine(ret):
                    ret.close()
                raise TypeError("launch_tts_if_current requires a synchronous non-awaitable callback.")
            return True, ret

    def is_worker_active(self, task_id: str) -> bool:
        """Returns True if an underlying execution thread for task_id is still alive."""
        with self._lock:
            t = self._active_workers.get(task_id)
            return bool(t is not None and t.is_alive())

    def plan_request(self, request: str, session_id: str = "", explicit_steps: Optional[List[Dict[str, Any]]] = None) -> TaskRecord:
        now = time.time()
        task_id = f"task_{uuid.uuid4().hex[:12]}"
        req_text = (request or "").strip()

        if explicit_steps is not None:
            steps = [TaskStep.from_dict(s) for s in explicit_steps]
        else:
            clauses = [c.strip() for c in re.split(r"\b(?:and then|then)\b|;", req_text, flags=re.IGNORECASE) if c.strip()]
            steps = []
            prev_id: Optional[str] = None
            for i, clause in enumerate(clauses, start=1):
                step = _plan_clause(clause, i)
                if step is None:
                    rec = TaskRecord(
                        task_id=task_id,
                        request=req_text,
                        goal=req_text,
                        steps=[],
                        status=TaskStatus.NEEDS_CLARIFICATION,
                        session_id=session_id,
                        created_at=now,
                        updated_at=now,
                        final_summary=f"Could not map '{clause}' to a supported safe tool. Please clarify.",
                    )
                    self.store.save(rec)
                    return rec
                if prev_id is not None:
                    step.depends_on.append(prev_id)
                prev_id = step.step_id
                steps.append(step)

        ordered = _topological_sort(steps)
        if explicit_steps is not None:
            for step in ordered:
                valid, val_err = self.registry.validate_params(step.tool_id, step.params)
                if not valid:
                    rec = TaskRecord(
                        task_id=task_id,
                        request=req_text,
                        goal=req_text,
                        steps=ordered,
                        status=TaskStatus.FAILED,
                        session_id=session_id,
                        created_at=now,
                        updated_at=now,
                        error=val_err,
                        final_summary=f"Plan validation failed: {val_err}",
                    )
                    self.store.save(rec)
                    return rec
        rec = TaskRecord(
            task_id=task_id,
            request=req_text,
            goal=req_text,
            steps=ordered,
            status=TaskStatus.PENDING,
            session_id=session_id,
            created_at=now,
            updated_at=now,
        )
        with self._lock:
            self._active[task_id] = rec
        self.store.save(rec)
        return rec

    def _get_record(self, task_id: str, session_id: Optional[str] = None) -> Optional[TaskRecord]:
        with self._lock:
            rec = self._active.get(task_id)
        if rec is not None:
            if session_id is not None and rec.session_id != session_id:
                return None
            return rec
        return self.store.get(task_id, session_id=session_id)

    def get_task(self, task_id: str, session_id: Optional[str] = None) -> Optional[TaskRecord]:
        return self._get_record(task_id, session_id=session_id)

    def list_tasks(self, session_id: Optional[str] = None, limit: int = 30) -> List[Dict[str, Any]]:
        return self.store.list_recent(session_id=session_id, limit=limit)

    def cancel_task(self, task_id: str, session_id: Optional[str] = None) -> Optional[TaskRecord]:
        rec = self._get_record(task_id, session_id=session_id)
        if rec is None:
            return None
        with self._lock:
            self._cancelled.add(task_id)
            for did in [k for k, v in self._tts_reservations.items() if v[0] == task_id]:
                self._tts_reservations.pop(did, None)
            ev = self._cancel_events.get(task_id)
            if ev is not None:
                ev.set()
            worker = self._active_workers.get(task_id)
            worker_alive = bool(worker is not None and worker.is_alive())
            toks = [v for (tid, _), v in list(self._pending_tokens.items()) if tid == task_id]
            for (tid, sid) in list(self._pending_tokens.keys()):
                if tid == task_id:
                    self._pending_tokens.pop((tid, sid), None)
        for tok in toks:
            self.permissions.revoke_confirmation(tok)
        rec.status = TaskStatus.CANCELLED
        rec.updated_at = time.time()
        rec.final_summary = (
            "Cancellation requested; underlying operation is still finishing."
            if worker_alive
            else "Task cancelled by user."
        )
        for s in rec.steps:
            if s.status in (StepStatus.PENDING, StepStatus.AWAITING_APPROVAL, StepStatus.RUNNING):
                s.status = StepStatus.CANCELLED
                s.approval_token = None
        self.store.save(rec)
        return rec

    def approve_step(self, task_id: str, confirmation_token: str, session_id: str = "") -> TaskRecord:
        return self.run_task(task_id, confirmation_token=confirmation_token, session_id=session_id)

    def get_pending_approval_token(self, task_id: str, session_id: str = "") -> Optional[str]:
        """Returns the live in-memory approval token only for the owning session."""
        rec = self.get_task(task_id, session_id=session_id)
        if rec is None or rec.status != TaskStatus.AWAITING_APPROVAL:
            return None
        with self._lock:
            for s in rec.steps:
                if s.status == StepStatus.AWAITING_APPROVAL:
                    tok = self._pending_tokens.get((task_id, s.step_id)) or s.approval_token
                    if tok:
                        return tok
        return None

    def is_multi_step_task_request(self, text: str) -> bool:
        """
        Deterministically distinguishes valid multi-step task requests from
        ordinary conversational questions (never starts tasks on chat/questions).
        """
        raw = (text or "").strip()
        if not raw or raw.endswith("?"):
            return False
        clauses = [c.strip() for c in re.split(r"\b(?:and then|then)\b|;", raw, flags=re.IGNORECASE) if c.strip()]
        if len(clauses) < 2:
            return False
        return all(_plan_clause(c, i) is not None for i, c in enumerate(clauses, start=1))

    def recover_interrupted_tasks(self) -> Dict[str, List[str]]:
        """
        Safe startup recovery for tasks persisted before a restart/crash:
          - Completed steps are always preserved and never repeated.
          - RUNNING non-idempotent steps become FAILED ('interrupted_uncertain_outcome').
          - RUNNING idempotent/pending tasks reset to PENDING (resumable).
          - AWAITING_APPROVAL tasks keep their state with stale approval_token cleared.
        """
        resumable: List[str] = []
        uncertain: List[str] = []
        reapproval: List[str] = []

        for raw in self.store.list_recent(session_id=None, limit=100):
            rec = TaskRecord.from_dict(raw)
            changed = False
            if rec.status == TaskStatus.AWAITING_APPROVAL:
                for s in rec.steps:
                    if s.approval_token is not None:
                        s.approval_token = None
                        changed = True
                reapproval.append(rec.task_id)
            elif rec.status == TaskStatus.RUNNING:
                in_flight = next((s for s in rec.steps if s.status == StepStatus.RUNNING), None)
                spec = self.registry.get(in_flight.tool_id) if in_flight else None
                if in_flight is not None and spec is not None and not spec.idempotent:
                    in_flight.status = StepStatus.FAILED
                    in_flight.error = "interrupted_uncertain_outcome"
                    rec.status = TaskStatus.FAILED
                    rec.error = "Task interrupted during non-idempotent step; manual review required."
                    rec.final_summary = rec.error
                    uncertain.append(rec.task_id)
                else:
                    if in_flight is not None:
                        in_flight.status = StepStatus.PENDING
                    rec.status = TaskStatus.PENDING
                    resumable.append(rec.task_id)
                changed = True

            if changed:
                rec.updated_at = time.time()
                self.store.save(rec)
                with self._lock:
                    self._active[rec.task_id] = rec

        return {"resumable": resumable, "uncertain": uncertain, "reapproval": reapproval}

    def _invoke_with_timeout(self, task_id: str, spec: ToolSpec, params: Dict[str, Any]) -> Dict[str, Any]:
        """
        Runs handler in a tracked daemon thread with bounded join timeout.
        Python threads cannot be forcibly killed; if join times out, the worker
        stays registered in `_active_workers` so callers know it is still alive
        and no overlapping retry is launched.
        """
        box: Dict[str, Any] = {}
        done = threading.Event()

        def _runner():
            try:
                box["result"] = spec.handler(params)
            except Exception as exc:
                box["error"] = exc
            finally:
                done.set()
                with self._lock:
                    cur = self._active_workers.get(task_id)
                    if cur is threading.current_thread():
                        self._active_workers.pop(task_id, None)

        worker = threading.Thread(target=_runner, daemon=True, name=f"max_task_{task_id}")
        with self._lock:
            self._active_workers[task_id] = worker
        worker.start()

        if not done.wait(timeout=spec.timeout_s):
            raise concurrent.futures.TimeoutError(f"Step timed out after {spec.timeout_s}s.")
        if "error" in box:
            raise box["error"]
        return box["result"]

    def _verify_result(self, step: TaskStep, outcome: Any) -> Tuple[bool, str]:
        if not isinstance(outcome, dict):
            return False, "Tool returned non-dict result."
        if not outcome.get("ok"):
            return False, outcome.get("message") or outcome.get("error") or "Tool reported failure."
        data = outcome.get("data") or {}
        for key in step.expected_keys:
            if key not in data:
                return False, f"Verification failed: expected key '{key}' missing from output."
        return True, ""

    def run_task(self, task_id: str, confirmation_token: Optional[str] = None, session_id: str = "") -> TaskRecord:
        rec = self._get_record(task_id, session_id=session_id)
        if rec is None:
            raise KeyError(f"Task '{task_id}' not found.")
        if rec.status in (TaskStatus.COMPLETED, TaskStatus.CANCELLED, TaskStatus.NEEDS_CLARIFICATION):
            return rec
        with self._lock:
            if task_id in self._running_tasks:
                return rec
            worker = self._active_workers.get(task_id)
            if worker is not None and worker.is_alive():
                return rec
            self._running_tasks.add(task_id)
            sid = rec.session_id or ""
            cur_owner = self._session_current_task.get(sid)
            if cur_owner is None or cur_owner[0] != task_id:
                nxt_gen = self._session_gen_counter.get(sid, 0) + 1
                self._session_gen_counter[sid] = nxt_gen
                self._session_current_task[sid] = (task_id, nxt_gen)
                for did in [k for k, v in self._tts_reservations.items() if v[1] == sid and v[0] != task_id]:
                    self._tts_reservations.pop(did, None)

        try:
            return self._run_task_body(rec, task_id, confirmation_token=confirmation_token)
        finally:
            with self._lock:
                self._running_tasks.discard(task_id)

    def _run_task_body(self, rec: TaskRecord, task_id: str, confirmation_token: Optional[str] = None) -> TaskRecord:

        ordered = _topological_sort(rec.steps)
        by_id = {s.step_id: s for s in ordered}
        rec.status = TaskStatus.RUNNING
        rec.updated_at = time.time()
        self.store.save(rec)

        token_for_next = confirmation_token
        for step in ordered:
            with self._lock:
                is_cancelled = task_id in self._cancelled
            if is_cancelled:
                step.status = StepStatus.CANCELLED
                rec.status = TaskStatus.CANCELLED
                rec.final_summary = "Task cancelled."
                break

            if step.status in (StepStatus.COMPLETED, StepStatus.SKIPPED):
                continue

            # Dependency check
            if any(by_id[d].status != StepStatus.COMPLETED for d in step.depends_on):
                step.status = StepStatus.SKIPPED
                step.error = "Prerequisite step did not complete."
                continue

            # Condition check
            if step.condition:
                cond_step = by_id.get(step.condition.get("step_id", ""))
                want_ok = bool(step.condition.get("equals_ok", True))
                if cond_step is None or ((cond_step.status == StepStatus.COMPLETED) != want_ok):
                    step.status = StepStatus.SKIPPED
                    continue

            # Propagate inspect -> click target identity & discovery timestamp BEFORE validation/approval
            if step.status == StepStatus.PENDING and step.tool_id == "ui.click_verified":
                inspect_dep = next(
                    (
                        by_id[d]
                        for d in reversed(step.depends_on)
                        if by_id[d].tool_id == "ui.inspect_elements" and by_id[d].status == StepStatus.COMPLETED
                    ),
                    None,
                )
                if inspect_dep is not None:
                    idata = (inspect_dep.result or {}).get("data") or {}
                    elements = list(idata.get("elements") or [])
                    needle = str(step.params.get("label", "")).strip().lower()
                    exact = [el for el in elements if el.lower() == needle]
                    matches = exact if exact else [el for el in elements if needle and needle in el.lower()]
                    if not matches:
                        err_msg = "target_not_found"
                        step.status = StepStatus.FAILED
                        step.error = err_msg
                        rec.status = TaskStatus.FAILED
                        rec.error = err_msg
                        rec.final_summary = f"Control '{step.params.get('label', '')}' was not found during UI inspection."
                        break
                    if len(matches) > 1:
                        err_msg = "ambiguous_target"
                        step.status = StepStatus.FAILED
                        step.error = err_msg
                        rec.status = TaskStatus.FAILED
                        rec.error = err_msg
                        rec.final_summary = f"Ambiguous control '{step.params.get('label', '')}': matches {', '.join(matches[:5])}. Please clarify."
                        break
                    step.params["label"] = matches[0]
                    if not step.params.get("app_name") and idata.get("app"):
                        step.params["app_name"] = idata["app"]
                    if step.params.get("discovered_at") is None and idata.get("discovered_at") is not None:
                        step.params["discovered_at"] = float(idata["discovered_at"])

            # Schema validation
            valid, err_msg = self.registry.validate_params(step.tool_id, step.params)
            if not valid:
                step.status = StepStatus.FAILED
                step.error = err_msg
                rec.status = TaskStatus.FAILED
                rec.error = err_msg
                break

            spec = self.registry.get(step.tool_id)
            assert spec is not None

            # Permission & parameter-bound approval gate
            target = _params_target_digest(step.tool_id, step.params, task_id=task_id)
            use_token = token_for_next if step.status == StepStatus.AWAITING_APPROVAL else None
            perm = self.permissions.check(
                PermissionAction(
                    tool_id=step.tool_id,
                    action="execute_step",
                    risk_level=spec.risk_level,
                    target=target,
                    session_id=rec.session_id,
                    requires_confirmation=spec.requires_approval,
                ),
                confirmation_token=use_token,
            )
            step.audit_id = perm.audit_id
            if perm.decision == PermissionDecision.REQUIRE_CONFIRMATION:
                step.status = StepStatus.AWAITING_APPROVAL
                step.approval_token = perm.confirmation_token
                rec.status = TaskStatus.AWAITING_APPROVAL
                rec.current_step_id = step.step_id
                rec.updated_at = time.time()
                with self._lock:
                    if perm.confirmation_token:
                        self._pending_tokens[(task_id, step.step_id)] = perm.confirmation_token
                self.store.save(rec)
                return rec
            if perm.decision != PermissionDecision.ALLOW:
                step.status = StepStatus.FAILED
                step.error = perm.reason
                rec.status = TaskStatus.FAILED
                rec.error = perm.reason
                break

            # Clear consumed token
            token_for_next = None
            step.approval_token = None
            with self._lock:
                self._pending_tokens.pop((task_id, step.step_id), None)

            # Execute with bounded retries (ONLY for idempotent tools)
            rec.current_step_id = step.step_id
            step.status = StepStatus.RUNNING
            allowed_attempts = (1 + max(0, min(step.max_retries, 3))) if spec.idempotent else 1

            exec_params = dict(step.params)
            if rec.session_id:
                exec_params["_session_id"] = rec.session_id
            if use_token:
                exec_params["_confirmation_token"] = use_token

            succeeded = False
            last_err = ""
            timed_out = False
            for attempt in range(1, allowed_attempts + 1):
                if self.is_worker_active(task_id):
                    last_err = "timed_out_worker_still_running"
                    timed_out = True
                    break
                step.attempts += 1
                try:
                    outcome = self._invoke_with_timeout(task_id, spec, exec_params)
                    ok, verify_err = self._verify_result(step, outcome)
                    step.result = outcome
                    if ok:
                        succeeded = True
                        break
                    last_err = verify_err
                except concurrent.futures.TimeoutError:
                    # Never retry while the original worker thread may still be running
                    timed_out = True
                    last_err = (
                        "timed_out_worker_still_running"
                        if spec.idempotent
                        else "timed_out_uncertain_outcome"
                    )
                    break
                except Exception as exc:
                    last_err = f"Step error: {type(exc).__name__}"

                if attempt < allowed_attempts and not timed_out:
                    time.sleep(min(0.05 * (2 ** (attempt - 1)), 0.5))

            with self._lock:
                cancelled_mid_step = task_id in self._cancelled
            if cancelled_mid_step:
                step.status = StepStatus.CANCELLED
                rec.status = TaskStatus.CANCELLED
                rec.final_summary = "Task cancelled."
                break

            if succeeded:
                step.status = StepStatus.COMPLETED
                step.error = None
            else:
                step.status = StepStatus.FAILED
                step.error = last_err
                rec.status = TaskStatus.FAILED
                rec.error = last_err
                break

            rec.updated_at = time.time()
            self.store.save(rec)

        if rec.status == TaskStatus.RUNNING:
            rec.status = TaskStatus.COMPLETED
            rec.current_step_id = None
            completed_count = sum(1 for s in ordered if s.status == StepStatus.COMPLETED)
            rec.final_summary = f"Completed {completed_count}/{len(ordered)} step(s)."

        rec.updated_at = time.time()
        with self._lock:
            self._active[task_id] = rec
        self.store.save(rec)
        return rec


_engine_singleton: Optional[AutonomousTaskEngine] = None
_engine_lock = threading.Lock()


def get_task_engine() -> AutonomousTaskEngine:
    global _engine_singleton
    with _engine_lock:
        if _engine_singleton is None:
            _engine_singleton = AutonomousTaskEngine()
        return _engine_singleton
