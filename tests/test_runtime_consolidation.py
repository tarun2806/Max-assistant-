import asyncio
import threading
import time
from unittest.mock import MagicMock

import pytest

from core.agent_bus import AgentBus
from core.capabilities import capability_manager
from core.execution_engine import ExecutionEngine, TaskState
from core.intent_router import IntentRouter
from core.planner_agent import PlannerAgent
from core.workflow_engine import WorkflowEngine
from agents.telemetry_agent import TelemetryAgent


def _wait_until(predicate, timeout=2.0, interval=0.02):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


# --- AgentBus Tests ---

def test_agent_bus_sync_and_async_dispatch_with_isolation():
    bus = AgentBus()
    received = []
    errors_triggered = threading.Event()

    def bad_sync(payload):
        errors_triggered.set()
        raise RuntimeError("sync boom")

    def good_sync(payload):
        received.append(("sync", payload.get("msg")))

    async def bad_async(payload):
        await asyncio.sleep(0.01)
        raise RuntimeError("async boom")

    async def good_async(payload):
        await asyncio.sleep(0.01)
        received.append(("async", payload.get("msg")))

    assert bus.subscribe("TEST_EVT", bad_sync) is True
    assert bus.subscribe("TEST_EVT", good_sync) is True
    assert bus.subscribe("TEST_EVT", bad_async) is True
    assert bus.subscribe("TEST_EVT", good_async) is True

    bus.start()
    try:
        assert bus.wait_for_loop(timeout=2.0)
        bus.emit("TEST_EVT", {"msg": "hello"})

        assert _wait_until(lambda: ("sync", "hello") in received and ("async", "hello") in received)
        assert errors_triggered.is_set()
    finally:
        bus.stop()


def test_agent_bus_duplicate_unsubscribe_and_validation():
    bus = AgentBus()

    def handler(payload):
        pass

    with pytest.raises(ValueError):
        bus.subscribe("", handler)

    with pytest.raises(TypeError):
        bus.subscribe("VALID", "not_callable")  # type: ignore[arg-type]

    assert bus.subscribe("EVT_DUP", handler) is True
    assert bus.subscribe("EVT_DUP", handler) is False
    assert len(bus.subscribers["EVT_DUP"]) == 1

    assert bus.unsubscribe("EVT_DUP", handler) is True
    assert bus.unsubscribe("EVT_DUP", handler) is False
    assert len(bus.subscribers["EVT_DUP"]) == 0


def test_agent_bus_shutdown_ignores_post_stop_events():
    bus = AgentBus()
    bus.start()
    assert bus.wait_for_loop(timeout=2.0)
    bus.stop()

    q_before = bus.event_queue.qsize()
    bus.emit("AFTER_STOP", {"x": 1})
    assert bus.event_queue.qsize() == q_before


# --- ExecutionEngine Tests ---

def test_execution_engine_rejects_empty_dag():
    mock_bus = MagicMock()
    engine = ExecutionEngine(mock_bus)
    engine._load_plan({"dag": {"tasks": {}}, "request_id": "req_empty"})
    mock_bus.emit.assert_called_once()
    event_name, payload = mock_bus.emit.call_args[0]
    assert event_name == "PLAN_FINALIZED"
    assert payload["outcome"] == "invalid_plan"


def test_execution_engine_resolves_capability_and_includes_original_dag_on_replan():
    mock_bus = MagicMock()
    mock_bus.subscribers = {}
    engine = ExecutionEngine(mock_bus)

    capability_manager.register(
        "test_cap_phase2",
        "Test capability",
        {"x": "str"},
        "TEST_CAP_EVENT",
    )
    try:
        dag = {
            "tasks": {
                "T1": {"agent": "unknown_agent", "action": "test_cap_phase2", "params": {"x": "1"}},
            },
            "dependencies": {},
        }
        engine._load_plan({"dag": dag, "request_id": "req_cap"})
        emitted_events = [c[0][0] for c in mock_bus.emit.call_args_list]
        assert "TEST_CAP_EVENT" in emitted_events

        plan_id = next(iter(engine.active_plans.keys()))
        assert engine.active_plans[plan_id]["task_states"]["T1"] == TaskState.RUNNING

        # Simulate failure -> must emit REPLAN_REQUEST containing original_dag
        engine._on_task_completed({
            "plan_id": plan_id,
            "task_id": "T1",
            "status": "failure",
            "error": "simulated failure",
        })
        replan_calls = [c[0][1] for c in mock_bus.emit.call_args_list if c[0][0] == "REPLAN_REQUEST"]
        assert len(replan_calls) == 1
        assert replan_calls[0]["original_dag"] == dag
        assert engine.active_plans[plan_id]["task_states"]["T1"] == TaskState.FAILED
    finally:
        capability_manager.registry.pop("test_cap_phase2", None)


def test_execution_engine_fails_explicitly_on_unknown_capability():
    mock_bus = MagicMock()
    mock_bus.subscribers = {}
    engine = ExecutionEngine(mock_bus)

    dag = {
        "tasks": {
            "T1": {"agent": "no_such_agent", "action": "no_such_action", "params": {}},
        },
        "dependencies": {},
    }
    engine._load_plan({"dag": dag, "request_id": "req_unk"})
    replan_calls = [c[0][1] for c in mock_bus.emit.call_args_list if c[0][0] == "REPLAN_REQUEST"]
    assert len(replan_calls) == 1
    assert "Unknown capability" in replan_calls[0]["error"]


# --- PlannerAgent Tests ---

@pytest.mark.asyncio
async def test_planner_replan_handles_missing_original_dag_tasks():
    mock_bus = MagicMock()
    mock_llm = MagicMock()

    async def fake_generate(prompt):
        return '{"tasks": {"T2": {"agent": "cognition_agent", "action": "think", "params": {"text": "ok"}}}, "dependencies": {}}'

    mock_llm.generate = fake_generate
    planner = PlannerAgent(mock_bus, llm_client=mock_llm)

    # Should NOT raise KeyError even when original_dag / tasks are missing
    await planner._replan_neural({
        "plan_id": "plan_test",
        "failed_task_id": "T1",
        "error": "boom",
        "request_id": "req_replan",
    })
    event_name, payload = mock_bus.emit.call_args[0]
    assert event_name == "PLAN_UPDATED"
    assert payload["plan_id"] == "plan_test"


# --- WorkflowEngine Tests ---

@pytest.mark.asyncio
async def test_workflow_engine_emits_standardized_payloads(monkeypatch):
    import core.workflow_engine as wf_mod

    emitted = []
    monkeypatch.setattr(wf_mod.bus, "emit", lambda name, payload=None, **kw: emitted.append((name, payload)))

    engine = WorkflowEngine()
    engine.workflows["test_wf"] = {
        "name": "Test Workflow",
        "steps": [
            {"name": "Open", "action": "open_app", "params": {"app_name": "Safari"}},
            {"name": "Search", "action": "search_web", "params": {"query": "python"}},
        ],
    }
    await engine.execute_workflow("test_wf")

    names = [n for n, _ in emitted]
    assert names[0] == "WORKFLOW_STARTED"
    assert names[-1] == "WORKFLOW_COMPLETED"
    open_evt = next(p for n, p in emitted if n == "OPEN_APP")
    assert open_evt["app"] == "Safari"
    search_evt = next(p for n, p in emitted if n == "EXECUTE_COMMAND_AGENT")
    assert search_evt["params"]["query"] == "python"


# --- IntentRouter Cross-Thread Safety Tests ---

def test_intent_router_dispatches_safely_across_threads():
    bus = AgentBus()
    router = IntentRouter(bus)
    bus.start()
    try:
        assert bus.wait_for_loop(timeout=2.0)
        done = threading.Event()
        orig = router._async_route

        async def wrapped(payload):
            await orig(payload)
            done.set()

        router._async_route = wrapped  # type: ignore[assignment]
        t = threading.Thread(target=lambda: router.route({"text": "hello", "request_id": "r_thr"}))
        t.start()
        t.join(timeout=2.0)
        assert done.wait(timeout=2.0)
    finally:
        bus.stop()


# --- TelemetryAgent Lifecycle Test ---

def test_telemetry_agent_start_returns_instance_and_stop_halts():
    mock_bus = MagicMock()
    agent = TelemetryAgent(mock_bus)
    started = agent.start()
    try:
        assert started is agent
        assert agent.running is True
        # Second start() is idempotent
        assert agent.start() is agent
    finally:
        agent.stop()
        assert agent.running is False


# --- Phase 2 Correction: Deterministic Shutdown & Lifecycle Tests ---

def test_agent_bus_stop_idle_and_repeated_stop_idempotent():
    bus = AgentBus()
    bus.start()
    assert bus.wait_for_loop(timeout=2.0)
    bus.stop()
    # Repeated stop must be a safe no-op
    bus.stop()
    bus.stop()
    assert bus.running is False
    assert bus.loop is None


def test_agent_bus_stop_while_async_and_sync_handlers_running():
    bus = AgentBus()
    async_started = threading.Event()
    async_cancelled = threading.Event()
    sync_started = threading.Event()

    async def slow_async(payload):
        async_started.set()
        try:
            await asyncio.sleep(5.0)
        except asyncio.CancelledError:
            async_cancelled.set()
            raise

    def slow_sync(payload):
        sync_started.set()
        time.sleep(0.15)

    bus.subscribe("SLOW_ASYNC", slow_async)
    bus.subscribe("SLOW_SYNC", slow_sync)

    bus.start()
    assert bus.wait_for_loop(timeout=2.0)
    bus.emit("SLOW_ASYNC", {})
    bus.emit("SLOW_SYNC", {})

    assert async_started.wait(timeout=2.0)
    assert sync_started.wait(timeout=2.0)

    bus.stop(timeout=2.0)
    assert async_cancelled.is_set()
    assert bus.loop is None
    assert bus.event_queue.qsize() == 0


def test_agent_bus_start_stop_start_lifecycle():
    bus = AgentBus()
    seen = []

    def handler(payload):
        seen.append(payload.get("phase"))

    bus.subscribe("PHASE_EVT", handler)

    # First cycle
    bus.start()
    assert bus.wait_for_loop(timeout=2.0)
    bus.emit("PHASE_EVT", {"phase": 1})
    assert _wait_until(lambda: 1 in seen)
    bus.stop()

    # Post-stop event ignored
    bus.emit("PHASE_EVT", {"phase": 99})

    # Second cycle (must work cleanly with recreated executor & loop)
    bus.start()
    assert bus.wait_for_loop(timeout=2.0)
    bus.emit("PHASE_EVT", {"phase": 2})
    assert _wait_until(lambda: 2 in seen)
    bus.stop()

    assert 1 in seen
    assert 2 in seen
    assert 99 not in seen


def test_agent_bus_handler_exception_during_shutdown_is_isolated():
    bus = AgentBus()
    started = threading.Event()

    async def failing_on_cancel(payload):
        started.set()
        try:
            await asyncio.sleep(5.0)
        except asyncio.CancelledError:
            raise RuntimeError("cleanup error during shutdown")

    bus.subscribe("FAIL_CANCEL", failing_on_cancel)
    bus.start()
    assert bus.wait_for_loop(timeout=2.0)
    bus.emit("FAIL_CANCEL", {})
    assert started.wait(timeout=2.0)

    # Must not raise despite handler failing during cancellation
    bus.stop(timeout=2.0)
    assert bus.loop is None


# --- Phase 2 Final Closure: Startup Lifecycle Verification ---

def test_finalize_boot_state_required_failure_sets_error_and_cleans_up():
    import main as max_main
    from core.kernel_state import KernelStateManager, SystemState

    state_mgr = KernelStateManager()
    prev = state_mgr.current_state
    prev_last = state_mgr._last_state_change
    try:
        state_mgr.current_state = SystemState.CONNECTING
        state_mgr._last_state_change = 0.0
        mock_bus = MagicMock()
        mock_telemetry = MagicMock()

        result = max_main.finalize_boot_state(
            failed_required=[("memory", "boom")],
            failed_optional=[],
            instances={"telemetry": mock_telemetry},
            bus=mock_bus,
            state_mgr=state_mgr,
        )
        assert result == SystemState.ERROR
        assert state_mgr.get_state() == SystemState.ERROR
        mock_telemetry.stop.assert_called_once()
        event_name, payload = mock_bus.emit.call_args[0]
        assert event_name == "SYSTEM_ERROR"
        assert payload["fatal"] is True
    finally:
        state_mgr.current_state = prev
        state_mgr._last_state_change = prev_last


def test_finalize_boot_state_optional_failure_sets_degraded():
    import main as max_main
    from core.kernel_state import KernelStateManager, SystemState

    state_mgr = KernelStateManager()
    prev = state_mgr.current_state
    prev_last = state_mgr._last_state_change
    try:
        state_mgr.current_state = SystemState.CONNECTING
        state_mgr._last_state_change = 0.0
        mock_bus = MagicMock()
        mock_telemetry = MagicMock()

        result = max_main.finalize_boot_state(
            failed_required=[],
            failed_optional=[("vision", "camera unavailable")],
            instances={"telemetry": mock_telemetry},
            bus=mock_bus,
            state_mgr=state_mgr,
        )
        assert result == SystemState.DEGRADED
        assert state_mgr.get_state() == SystemState.DEGRADED
        mock_telemetry.stop.assert_not_called()
        event_name, payload = mock_bus.emit.call_args[0]
        assert event_name == "SYSTEM_BOOT"
        assert payload["status"] == "degraded"
    finally:
        state_mgr.current_state = prev
        state_mgr._last_state_change = prev_last


def test_finalize_boot_state_all_ok_sets_ready():
    import main as max_main
    from core.kernel_state import KernelStateManager, SystemState

    state_mgr = KernelStateManager()
    prev = state_mgr.current_state
    prev_last = state_mgr._last_state_change
    try:
        state_mgr.current_state = SystemState.CONNECTING
        state_mgr._last_state_change = 0.0
        mock_bus = MagicMock()

        result = max_main.finalize_boot_state(
            failed_required=[],
            failed_optional=[],
            instances={},
            bus=mock_bus,
            state_mgr=state_mgr,
        )
        assert result == SystemState.READY
        assert state_mgr.get_state() == SystemState.READY
        event_name, payload = mock_bus.emit.call_args[0]
        assert event_name == "SYSTEM_BOOT"
        assert payload["status"] == "online"
    finally:
        state_mgr.current_state = prev
        state_mgr._last_state_change = prev_last


