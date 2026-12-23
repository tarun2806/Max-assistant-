import sys
import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from core.permissions import PermissionManager, RiskLevel
from core.tasks import (
    AutonomousTaskEngine,
    StepStatus,
    TaskStatus,
    TaskStore,
    ToolRegistry,
    ToolSpec,
)


def _make_engine(tmp_path: Path):
    reg = ToolRegistry()
    perm = PermissionManager()
    store = TaskStore(db_path=tmp_path / "tasks.db")
    engine = AutonomousTaskEngine(registry=reg, store=store, perm_mgr=perm)
    return engine, reg, store, perm


def test_planning_multi_step_clarification_and_cycle_rejection(tmp_path):
    engine, _, _, _ = _make_engine(tmp_path)

    # Multi-step natural language request
    rec = engine.plan_request("open Notes and then list /tmp", session_id="s1")
    assert rec.status == TaskStatus.PENDING
    assert [s.tool_id for s in rec.steps] == ["app.launch", "fs.list_dir"]
    assert rec.steps[1].depends_on == ["s1"]

    # Ambiguous/unsupported request returns needs_clarification
    clarify = engine.plan_request("do something magical", session_id="s1")
    assert clarify.status == TaskStatus.NEEDS_CLARIFICATION
    assert clarify.steps == []

    # Dependency cycle rejected
    with pytest.raises(ValueError, match="cycle"):
        engine.plan_request(
            "bad dag",
            explicit_steps=[
                {"step_id": "a", "tool_id": "fs.list_dir", "params": {"path": "/"}, "depends_on": ["b"]},
                {"step_id": "b", "tool_id": "fs.list_dir", "params": {"path": "/"}, "depends_on": ["a"]},
            ],
        )


def test_schema_validation_verification_and_conditional_skip(tmp_path):
    engine, reg, _, _ = _make_engine(tmp_path)
    reg.register(ToolSpec(
        tool_id="demo.echo",
        description="Echoes value",
        input_schema={"text": str},
        output_schema={"echoed": "str"},
        risk_level=RiskLevel.READ_ONLY,
        handler=lambda p: {"ok": True, "data": {"echoed": p["text"]}},
    ))
    reg.register(ToolSpec(
        tool_id="demo.incomplete",
        description="Omits expected key",
        input_schema={},
        output_schema={"result": "str"},
        risk_level=RiskLevel.READ_ONLY,
        handler=lambda p: {"ok": True, "data": {}},
    ))

    # Schema rejects extra/missing/wrong-type params
    assert reg.validate_params("demo.echo", {"text": "hi", "extra": 1})[0] is False
    assert reg.validate_params("demo.echo", {})[0] is False
    assert reg.validate_params("demo.echo", {"text": 123})[0] is False

    # Verification catches missing expected_keys
    rec_bad = engine.plan_request(
        "verify fail",
        explicit_steps=[{"step_id": "s1", "tool_id": "demo.incomplete", "params": {}, "expected_keys": ["result"]}],
    )
    done_bad = engine.run_task(rec_bad.task_id)
    assert done_bad.status == TaskStatus.FAILED
    assert "expected key 'result'" in (done_bad.error or "")

    # Multi-step with condition skips dependent step when condition fails
    rec_ok = engine.plan_request(
        "chain",
        explicit_steps=[
            {"step_id": "s1", "tool_id": "demo.echo", "params": {"text": "hello"}, "expected_keys": ["echoed"]},
            {"step_id": "s2", "tool_id": "demo.echo", "params": {"text": "skip"}, "condition": {"step_id": "s1", "equals_ok": False}},
            {"step_id": "s3", "tool_id": "demo.echo", "params": {"text": "run"}, "depends_on": ["s1"]},
        ],
    )
    done_ok = engine.run_task(rec_ok.task_id)
    assert done_ok.status == TaskStatus.COMPLETED
    by_id = {s.step_id: s for s in done_ok.steps}
    assert by_id["s1"].status == StepStatus.COMPLETED
    assert by_id["s2"].status == StepStatus.SKIPPED
    assert by_id["s3"].status == StepStatus.COMPLETED


def test_retries_idempotent_only_and_never_non_idempotent(tmp_path):
    engine, reg, _, _ = _make_engine(tmp_path)
    calls = {"idem": 0, "non_idem": 0}

    def _flaky(p):
        calls["idem"] += 1
        if calls["idem"] < 2:
            return {"ok": False, "message": "transient"}
        return {"ok": True, "data": {"ok": True}}

    def _fail_once(p):
        calls["non_idem"] += 1
        return {"ok": False, "message": "uncertain"}

    reg.register(ToolSpec(
        tool_id="demo.flaky",
        description="Idempotent flaky",
        input_schema={},
        output_schema={},
        risk_level=RiskLevel.READ_ONLY,
        idempotent=True,
        handler=_flaky,
    ))
    reg.register(ToolSpec(
        tool_id="demo.non_idem",
        description="Non-idempotent",
        input_schema={},
        output_schema={},
        risk_level=RiskLevel.LOW,
        idempotent=False,
        handler=_fail_once,
    ))

    r1 = engine.run_task(engine.plan_request("retry", explicit_steps=[{"step_id": "s1", "tool_id": "demo.flaky", "max_retries": 2}]).task_id)
    assert r1.status == TaskStatus.COMPLETED
    assert calls["idem"] == 2

    r2 = engine.run_task(engine.plan_request("no retry", explicit_steps=[{"step_id": "s1", "tool_id": "demo.non_idem", "max_retries": 3}]).task_id)
    assert r2.status == TaskStatus.FAILED
    assert calls["non_idem"] == 1  # Never retried!


def test_approval_parameter_binding_tampering_and_cancellation(tmp_path):
    engine, reg, store, _ = _make_engine(tmp_path)
    executed = []

    reg.register(ToolSpec(
        tool_id="fs.sensitive",
        description="Sensitive action",
        input_schema={"target": str},
        output_schema={},
        risk_level=RiskLevel.CRITICAL,
        requires_approval=True,
        reversible=False,
        idempotent=False,
        handler=lambda p: (executed.append(p["target"]) or {"ok": True, "data": {"target": p["target"]}}),
    ))

    rec = engine.plan_request(
        "delete target",
        session_id="sess-A",
        explicit_steps=[{"step_id": "s1", "tool_id": "fs.sensitive", "params": {"target": "a.txt"}}],
    )
    paused = engine.run_task(rec.task_id, session_id="sess-A")
    assert paused.status == TaskStatus.AWAITING_APPROVAL
    tok = paused.steps[0].approval_token
    assert tok is not None
    assert executed == []

    # Persisted record redacts token
    persisted = store.get(rec.task_id)
    assert persisted is not None
    assert persisted.steps[0].approval_token is None

    # Parameter tampering invalidates approval token
    paused.steps[0].params["target"] = "other.txt"
    tampered = engine.approve_step(rec.task_id, tok, session_id="sess-A")
    assert tampered.status == TaskStatus.AWAITING_APPROVAL
    assert executed == []

    # Restoring original target with valid token still requires fresh check after tampering
    rec2 = engine.plan_request(
        "delete legit",
        session_id="sess-A",
        explicit_steps=[{"step_id": "s1", "tool_id": "fs.sensitive", "params": {"target": "b.txt"}}],
    )
    p2 = engine.run_task(rec2.task_id, session_id="sess-A")
    done = engine.approve_step(rec2.task_id, p2.steps[0].approval_token, session_id="sess-A")
    assert done.status == TaskStatus.COMPLETED
    assert executed == ["b.txt"]

    # Cancel halts task immediately
    rec3 = engine.plan_request(
        "cancel me",
        session_id="sess-A",
        explicit_steps=[{"step_id": "s1", "tool_id": "fs.sensitive", "params": {"target": "c.txt"}}],
    )
    engine.run_task(rec3.task_id, session_id="sess-A")
    cancelled = engine.cancel_task(rec3.task_id, session_id="sess-A")
    assert cancelled.status == TaskStatus.CANCELLED
    assert executed == ["b.txt"]


def test_tasks_http_endpoints_auth_and_lifecycle(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import api.http_server as http_server

    engine, reg, _, _ = _make_engine(tmp_path)
    reg.register(ToolSpec(
        tool_id="demo.ping",
        description="Ping",
        input_schema={"msg": str},
        output_schema={"reply": "str"},
        risk_level=RiskLevel.READ_ONLY,
        handler=lambda p: {"ok": True, "data": {"reply": p["msg"]}},
    ))

    test_token = "phase8-test-token"
    monkeypatch.setenv("MAX_ACCESS_TOKEN", test_token)
    monkeypatch.setattr(http_server, "settings", MagicMock(access_token=test_token))
    monkeypatch.setattr("core.tasks.get_task_engine", lambda: engine)

    client = TestClient(http_server.app)
    headers = {"Authorization": f"Bearer {test_token}"}

    # Unauthenticated rejected
    assert client.get("/tasks").status_code in (401, 403)

    # Create & auto-run task
    r_create = client.post(
        "/tasks",
        json={
            "request": "ping test",
            "session_id": "s1",
            "steps": [{"step_id": "s1", "tool_id": "demo.ping", "params": {"msg": "pong"}, "expected_keys": ["reply"]}],
        },
        headers=headers,
    )
    assert r_create.status_code == 200
    task = r_create.json()["task"]
    assert task["status"] == "completed"
    assert task["steps"][0]["result"]["data"]["reply"] == "pong"

    # List & get
    assert len(client.get("/tasks", params={"session_id": "s1"}, headers=headers).json()["tasks"]) == 1
    assert client.get(f"/tasks/{task['task_id']}", params={"session_id": "s1"}, headers=headers).status_code == 200
    assert client.get(f"/tasks/{task['task_id']}", params={"session_id": "other"}, headers=headers).status_code == 404


def test_restart_recovery_uncertain_outcomes_and_routing(tmp_path):
    engine, reg, store, _ = _make_engine(tmp_path)

    # Ordinary questions never trigger autonomous tasks; valid multi-step requests do
    assert engine.is_multi_step_task_request("What is Python?") is False
    assert engine.is_multi_step_task_request("Tell me a joke") is False
    assert engine.is_multi_step_task_request("open Notes and then list /tmp") is True

    reg.register(ToolSpec(
        tool_id="demo.non_idem_slow",
        description="Non-idempotent",
        input_schema={},
        output_schema={},
        risk_level=RiskLevel.LOW,
        idempotent=False,
        timeout_s=0.1,
        handler=lambda p: {"ok": True},
    ))
    reg.register(ToolSpec(
        tool_id="demo.idem_step",
        description="Idempotent",
        input_schema={},
        output_schema={},
        risk_level=RiskLevel.READ_ONLY,
        idempotent=True,
        handler=lambda p: {"ok": True, "data": {"done": True}},
    ))

    # Simulate crashed task mid non-idempotent step
    crashed = engine.plan_request("crashed", explicit_steps=[{"step_id": "s1", "tool_id": "demo.non_idem_slow"}])
    crashed.status = TaskStatus.RUNNING
    crashed.steps[0].status = StepStatus.RUNNING
    store.save(crashed)

    # Simulate crashed task mid idempotent step
    resumable = engine.plan_request(
        "resumable",
        explicit_steps=[
            {"step_id": "s1", "tool_id": "demo.idem_step"},
            {"step_id": "s2", "tool_id": "demo.idem_step", "depends_on": ["s1"]},
        ],
    )
    resumable.status = TaskStatus.RUNNING
    resumable.steps[0].status = StepStatus.COMPLETED
    resumable.steps[1].status = StepStatus.RUNNING
    store.save(resumable)

    # New engine instance simulates process restart
    restarted = AutonomousTaskEngine(registry=reg, store=store)
    report = restarted.recover_interrupted_tasks()
    assert crashed.task_id in report["uncertain"]
    assert resumable.task_id in report["resumable"]

    assert restarted.get_task(crashed.task_id).status == TaskStatus.FAILED
    assert restarted.get_task(crashed.task_id).steps[0].error == "interrupted_uncertain_outcome"

    res = restarted.run_task(resumable.task_id)
    assert res.status == TaskStatus.COMPLETED
    assert res.steps[0].attempts == 0  # completed step was NOT repeated!


def test_timeout_non_blocking_and_concurrent_task_isolation(tmp_path):
    engine, reg, _, _ = _make_engine(tmp_path)
    release = threading.Event()

    def _blocking(p):
        release.wait(timeout=2.0)
        return {"ok": True}

    reg.register(ToolSpec(
        tool_id="demo.block",
        description="Blocks until released",
        input_schema={},
        output_schema={},
        risk_level=RiskLevel.LOW,
        idempotent=False,
        timeout_s=0.1,
        handler=_blocking,
    ))
    reg.register(ToolSpec(
        tool_id="demo.fast",
        description="Fast",
        input_schema={"v": str},
        output_schema={},
        risk_level=RiskLevel.READ_ONLY,
        handler=lambda p: {"ok": True, "data": {"v": p["v"]}},
    ))

    try:
        # Non-idempotent timeout returns promptly and marks uncertain
        t_block = engine.plan_request("block", session_id="sA", explicit_steps=[{"step_id": "s1", "tool_id": "demo.block"}])
        done = engine.run_task(t_block.task_id, session_id="sA")
        assert done.status == TaskStatus.FAILED
        assert done.error == "timed_out_uncertain_outcome"

        # Independent session task completes cleanly without interference
        t_fast = engine.plan_request("fast", session_id="sB", explicit_steps=[{"step_id": "s1", "tool_id": "demo.fast", "params": {"v": "ok"}}])
        assert engine.get_task(t_fast.task_id, session_id="sA") is None
        done_fast = engine.run_task(t_fast.task_id, session_id="sB")
        assert done_fast.status == TaskStatus.COMPLETED
    finally:
        release.set()


@pytest.mark.asyncio
async def test_timeout_tracks_active_worker_and_blocks_overlapping_retry(tmp_path):
    engine, reg, _, _ = _make_engine(tmp_path)
    release = threading.Event()
    calls = {"n": 0}

    def _stuck(p):
        calls["n"] += 1
        release.wait(timeout=2.0)
        return {"ok": True}

    reg.register(ToolSpec(
        tool_id="demo.stuck_idem",
        description="Idempotent but stuck",
        input_schema={},
        output_schema={},
        risk_level=RiskLevel.READ_ONLY,
        idempotent=True,
        timeout_s=0.1,
        handler=_stuck,
    ))

    rec = engine.plan_request("stuck", explicit_steps=[{"step_id": "s1", "tool_id": "demo.stuck_idem", "max_retries": 3}])
    try:
        done = engine.run_task(rec.task_id)
        assert done.status == TaskStatus.FAILED
        assert done.error == "timed_out_worker_still_running"
        assert calls["n"] == 1  # No overlapping retry launched!
        assert engine.is_worker_active(rec.task_id) is True

        # Cancellation acknowledges honestly while worker thread is still active
        cancelled = engine.cancel_task(rec.task_id)
        assert "still finishing" in cancelled.final_summary
    finally:
        release.set()


@pytest.mark.asyncio
async def test_cognition_agent_routes_multi_step_tasks_and_leaves_questions_alone(tmp_path):
    from unittest.mock import patch
    from agents.cognition_agent import CognitionAgent

    engine, reg, _, _ = _make_engine(tmp_path)
    reg.register(ToolSpec(
        tool_id="app.launch",
        description="Launch app",
        input_schema={"app_name": str},
        output_schema={},
        risk_level=RiskLevel.MEDIUM,
        handler=lambda p: {"ok": True, "data": {"app": p["app_name"]}},
    ))
    reg.register(ToolSpec(
        tool_id="fs.list_dir",
        description="List dir",
        input_schema={"path": str},
        output_schema={},
        risk_level=RiskLevel.READ_ONLY,
        handler=lambda p: {"ok": True, "data": {"entries": ["a.txt"]}},
    ))

    llm_called = {"count": 0}

    class _FakeLLM:
        async def generate_stream(self, *args, **kwargs):
            llm_called["count"] += 1
            yield "Python is a language."

    bus = MagicMock()
    bus.loop = None

    async def _empty_req(*args, **kwargs):
        return None

    bus.request = MagicMock(side_effect=_empty_req)

    with patch("core.neural_brain.NeuralBrain") as mock_nb, \
         patch("core.semantic_memory.SemanticMemory") as mock_sem:
        mock_nb.return_value.process.return_value = None
        mock_sem.return_value.query.return_value = []
        agent = CognitionAgent(bus, _FakeLLM())

    with patch("core.tasks.get_task_engine", return_value=engine):
        # 1. Ordinary question does NOT create a task
        await agent._think({"text": "What is Python?", "request_id": "q1", "session_id": "s1"})
        assert llm_called["count"] == 1
        assert engine.list_tasks(session_id="s1") == []

        # 2. Valid multi-step request DOES create & run a task without calling LLM
        await agent._think({"text": "open Notes and then list /tmp", "request_id": "t1", "session_id": "s1"})
        assert llm_called["count"] == 1
        tasks = engine.list_tasks(session_id="s1")
        assert len(tasks) == 1
        assert tasks[0]["status"] == "completed"
