import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def test_phase12_speech_summary_and_untrusted_guards():
    from core.voice.session import (
        format_task_speech_summary,
        is_ambiguous_confirmation,
        is_untrusted_voice_source,
        parse_voice_confirmation,
    )

    assert parse_voice_confirmation("Yes, confirm") == "confirm"
    assert parse_voice_confirmation("confirm it") == "confirm"
    assert parse_voice_confirmation("No, cancel") == "cancel"
    assert parse_voice_confirmation("yes") is None

    assert is_ambiguous_confirmation("yes") is True
    assert is_ambiguous_confirmation("ok") is True
    assert is_ambiguous_confirmation("Yes, confirm") is False
    assert is_ambiguous_confirmation("open chrome") is False

    for bad_src in ("browser", "web", "webpage", "ocr", "untrusted", "page"):
        assert is_untrusted_voice_source(bad_src) is True
    assert is_untrusted_voice_source("voice") is False

    # Honest unverified completion (never claims false success)
    unverified_rec = SimpleNamespace(
        status=SimpleNamespace(value="completed"),
        steps=[SimpleNamespace(status=SimpleNamespace(value="completed"), result={"data": {"verified": False}})],
        final_summary="secret-password-should-not-speak",
    )
    msg = format_task_speech_summary(unverified_rec)
    assert "couldn't verify" in msg.lower()
    assert "secret-password" not in msg

    # Still-finishing cancellation reported honestly
    cancelling_rec = SimpleNamespace(
        status=SimpleNamespace(value="cancelled"),
        steps=[],
        final_summary="Cancellation requested; underlying operation is still finishing.",
    )
    assert "still finishing" in format_task_speech_summary(cancelling_rec).lower()

    # Awaiting approval never leaks token
    wait_rec = SimpleNamespace(status=SimpleNamespace(value="awaiting_approval"), steps=[], final_summary="")
    wmsg = format_task_speech_summary(wait_rec)
    assert "yes, confirm" in wmsg.lower()


def test_phase12_voice_approval_ambiguity_untrusted_and_isolation(tmp_path, monkeypatch):
    from core.intent_router import IntentRouter
    from core.permissions import PermissionManager, RiskLevel
    from core.tasks.engine import AutonomousTaskEngine
    from core.tasks.models import ToolSpec
    from core.tasks.registry import ToolRegistry
    from core.tasks.store import TaskStore

    called = {"count": 0}

    def _sensitive_handler(params):
        called["count"] += 1
        return {"ok": True, "data": {"verified": True, "typed_length": len(params.get("text", ""))}}

    reg = ToolRegistry()
    reg.register(ToolSpec(
        tool_id="voice.test_sensitive",
        description="Test sensitive action requiring approval",
        input_schema={"text": str},
        output_schema={"verified": "bool"},
        risk_level=RiskLevel.HIGH,
        requires_approval=True,
        reversible=False,
        idempotent=False,
        handler=_sensitive_handler,
    ))
    engine = AutonomousTaskEngine(
        registry=reg,
        store=TaskStore(db_path=tmp_path / "p12.db"),
        perm_mgr=PermissionManager(confirmation_ttl_s=30.0),
    )
    monkeypatch.setattr("core.tasks.get_task_engine", lambda: engine)

    emitted = []
    bus = MagicMock()
    bus.emit = lambda event, payload: emitted.append((event, payload))
    router = IntentRouter(bus=bus)

    # Create awaiting_approval task in sess-v1 with sensitive text
    secret = "my-private-typed-text"
    rec = engine.plan_request(
        "type text",
        session_id="sess-v1",
        explicit_steps=[{"step_id": "s1", "tool_id": "voice.test_sensitive", "params": {"text": secret}}],
    )
    rec = engine.run_task(rec.task_id, session_id="sess-v1")
    assert rec.status.value == "awaiting_approval"
    tok = rec.steps[0].approval_token

    from core.voice.session import issue_voice_provenance_marker

    def _vp(sid, rid):
        return issue_voice_provenance_marker(sid, rid)

    # 1. Ambiguous bare "yes" must NOT approve
    asyncio.run(router._async_route({"text": "yes", "source": "voice", "session_id": "sess-v1", "request_id": "r1", "_voice_provenance": _vp("sess-v1", "r1")}))
    assert called["count"] == 0
    assert emitted[-1][0] == "AGENT_RESPONSE_COMPLETE"
    assert emitted[-1][1].get("needs_clarification") is True

    # 2. Untrusted browser source saying "Yes, confirm" must NOT approve
    asyncio.run(router._async_route({"text": "Yes, confirm", "source": "browser", "session_id": "sess-v1", "request_id": "r2", "_voice_provenance": _vp("sess-v1", "r2")}))
    assert called["count"] == 0

    # 3. Wrong session saying "Yes, confirm" must NOT approve
    asyncio.run(router._async_route({"text": "Yes, confirm", "source": "voice", "session_id": "sess-v2", "request_id": "r3", "_voice_provenance": _vp("sess-v2", "r3")}))
    assert called["count"] == 0

    # 4. Duplicate request_id suppressed
    asyncio.run(router._async_route({"text": "Yes, confirm", "source": "voice", "session_id": "sess-v1", "request_id": "r1", "_voice_provenance": _vp("sess-v1", "r1")}))
    assert called["count"] == 0

    # 5. Valid explicit "Yes, confirm" in owning session resumes the SAME task and never leaks token/secret
    asyncio.run(router._async_route({"text": "Yes, confirm", "source": "voice", "session_id": "sess-v1", "request_id": "r4", "_voice_provenance": _vp("sess-v1", "r4")}))
    assert called["count"] == 1
    evt, payload = emitted[-1]
    assert evt == "AGENT_RESPONSE_COMPLETE"
    assert payload["task_id"] == rec.task_id
    assert payload["task_status"] == "completed"
    assert secret not in str(payload)
    assert tok not in str(payload)


def test_phase12_voice_rejection_and_stop_cancel_active_task(tmp_path, monkeypatch):
    from core.intent_router import IntentRouter
    from core.permissions import PermissionManager, RiskLevel
    from core.tasks.engine import AutonomousTaskEngine
    from core.tasks.models import ToolSpec
    from core.tasks.registry import ToolRegistry
    from core.tasks.store import TaskStore

    reg = ToolRegistry()
    reg.register(ToolSpec(
        tool_id="voice.test_op",
        description="Test op",
        input_schema={},
        output_schema={},
        risk_level=RiskLevel.HIGH,
        requires_approval=True,
        reversible=False,
        idempotent=False,
        handler=lambda _p: {"ok": True},
    ))
    engine = AutonomousTaskEngine(
        registry=reg,
        store=TaskStore(db_path=tmp_path / "p12c.db"),
        perm_mgr=PermissionManager(confirmation_ttl_s=30.0),
    )
    monkeypatch.setattr("core.tasks.get_task_engine", lambda: engine)

    emitted = []
    bus = MagicMock()
    bus.emit = lambda event, payload: emitted.append((event, payload))
    router = IntentRouter(bus=bus)

    # 1. "No, cancel" rejects active awaiting_approval task
    from core.voice.session import issue_voice_provenance_marker

    r1 = engine.plan_request("do op", session_id="sess-c1", explicit_steps=[{"step_id": "s1", "tool_id": "voice.test_op", "params": {}}])
    r1 = engine.run_task(r1.task_id, session_id="sess-c1")
    assert r1.status.value == "awaiting_approval"
    asyncio.run(router._async_route({"text": "No, cancel", "source": "voice", "session_id": "sess-c1", "request_id": "rc1", "_voice_provenance": issue_voice_provenance_marker("sess-c1", "rc1")}))
    assert engine.get_task(r1.task_id, session_id="sess-c1").status.value == "cancelled"
    assert emitted[-1][1]["cancelled"] is True

    # 2. "stop" emits STOP_LISTENER + STOP_OUTPUT and cancels pending/awaiting task
    r2 = engine.plan_request("do op 2", session_id="sess-c1", explicit_steps=[{"step_id": "s1", "tool_id": "voice.test_op", "params": {}}])
    r2 = engine.run_task(r2.task_id, session_id="sess-c1")
    assert r2.status.value == "awaiting_approval"
    emitted.clear()
    asyncio.run(router._async_route({"text": "stop", "source": "voice", "session_id": "sess-c1", "request_id": "rc2"}))
    events = [e[0] for e in emitted]
    assert "STOP_LISTENER" in events
    assert "STOP_OUTPUT" in events
    assert engine.get_task(r2.task_id, session_id="sess-c1").status.value == "cancelled"
    assert emitted[-1][1]["task_id"] == r2.task_id


def test_phase12a_strict_allowlist_and_exact_correlation(tmp_path, monkeypatch):
    from core.intent_router import IntentRouter
    from core.permissions import PermissionManager, RiskLevel
    from core.tasks.engine import AutonomousTaskEngine
    from core.tasks.models import ToolSpec
    from core.tasks.registry import ToolRegistry
    from core.tasks.store import TaskStore
    from core.voice.session import is_trusted_voice_source, is_untrusted_voice_source, issue_voice_provenance_marker

    # 1. Strict allowlist: ONLY "voice" is trusted
    assert is_trusted_voice_source("voice") is True
    for bad in (None, "", "  ", "browser", "web", "webpage", "ocr", "document", "tool", "llm", "agent", "api", "unknown", 123):
        assert is_trusted_voice_source(bad) is False
        assert is_untrusted_voice_source(bad) is True

    executed = []

    def _op(params):
        executed.append(params.get("step"))
        return {"ok": True, "data": {"verified": True}}

    reg = ToolRegistry()
    reg.register(ToolSpec(
        tool_id="voice.seq_op",
        description="Sequential op",
        input_schema={"step": str},
        output_schema={"verified": "bool"},
        risk_level=RiskLevel.HIGH,
        requires_approval=True,
        reversible=False,
        idempotent=False,
        handler=_op,
    ))
    engine = AutonomousTaskEngine(
        registry=reg,
        store=TaskStore(db_path=tmp_path / "p12a.db"),
        perm_mgr=PermissionManager(confirmation_ttl_s=30.0),
    )
    monkeypatch.setattr("core.tasks.get_task_engine", lambda: engine)

    emitted = []
    bus = MagicMock()
    bus.emit = lambda event, payload: emitted.append((event, payload))
    router = IntentRouter(bus=bus)

    # 2. Multiple awaiting_approval tasks in ONE session -> refuse to guess!
    t_a = engine.plan_request("a", session_id="s-multi", explicit_steps=[{"step_id": "s1", "tool_id": "voice.seq_op", "params": {"step": "A"}}])
    t_a = engine.run_task(t_a.task_id, session_id="s-multi")
    t_b = engine.plan_request("b", session_id="s-multi", explicit_steps=[{"step_id": "s1", "tool_id": "voice.seq_op", "params": {"step": "B"}}])
    t_b = engine.run_task(t_b.task_id, session_id="s-multi")
    assert t_a.status.value == "awaiting_approval" and t_b.status.value == "awaiting_approval"

    asyncio.run(router._async_route({"text": "Yes, confirm", "source": "voice", "session_id": "s-multi", "request_id": "m1", "_voice_provenance": issue_voice_provenance_marker("s-multi", "m1")}))
    assert executed == []
    assert emitted[-1][1].get("needs_clarification") is True

    # Cancel B from s-multi does NOT affect another session
    t_other = engine.plan_request("o", session_id="s-other", explicit_steps=[{"step_id": "s1", "tool_id": "voice.seq_op", "params": {"step": "O"}}])
    t_other = engine.run_task(t_other.task_id, session_id="s-other")
    tok_b = engine.get_pending_approval_token(t_b.task_id, session_id="s-multi")
    engine.cancel_task(t_b.task_id, session_id="s-multi")
    # Repeated cancellation is safe
    engine.cancel_task(t_b.task_id, session_id="s-multi")
    assert engine.get_task(t_other.task_id, session_id="s-other").status.value == "awaiting_approval"
    # Cancelled task token is invalidated
    assert engine.get_pending_approval_token(t_b.task_id, session_id="s-multi") is None
    assert tok_b is not None

    # 3. Sequential multi-step approvals: step 1 token cannot approve step 2
    t_seq = engine.plan_request(
        "seq",
        session_id="s-seq",
        explicit_steps=[
            {"step_id": "s1", "tool_id": "voice.seq_op", "params": {"step": "1"}},
            {"step_id": "s2", "tool_id": "voice.seq_op", "params": {"step": "2"}, "depends_on": ["s1"]},
        ],
    )
    t_seq = engine.run_task(t_seq.task_id, session_id="s-seq")
    tok1 = engine.get_pending_approval_token(t_seq.task_id, session_id="s-seq")
    assert tok1

    asyncio.run(router._async_route({"text": "Yes, confirm", "source": "voice", "session_id": "s-seq", "request_id": "sq1", "_voice_provenance": issue_voice_provenance_marker("s-seq", "sq1")}))
    assert executed == ["1"]
    assert engine.get_task(t_seq.task_id, session_id="s-seq").status.value == "awaiting_approval"
    # Replaying step 1 token cannot advance step 2
    res_stale = engine.approve_step(t_seq.task_id, tok1, session_id="s-seq")
    assert res_stale.status.value == "awaiting_approval"
    assert executed == ["1"]

    # Fresh step 2 confirmation completes task
    asyncio.run(router._async_route({"text": "Yes, confirm", "source": "voice", "session_id": "s-seq", "request_id": "sq2", "_voice_provenance": issue_voice_provenance_marker("s-seq", "sq2")}))
    assert executed == ["1", "2"]
    assert engine.get_task(t_seq.task_id, session_id="s-seq").status.value == "completed"


def test_phase12b_forged_voice_source_and_tts_interrupt_safety(tmp_path, monkeypatch):
    from agents.tts_agent import TTSAgent
    from core.intent_router import IntentRouter
    from core.permissions import PermissionManager, RiskLevel
    from core.tasks.engine import AutonomousTaskEngine
    from core.tasks.models import ToolSpec
    from core.tasks.registry import ToolRegistry
    from core.tasks.store import TaskStore
    from core.voice.session import (
        VoiceSessionController,
        VoiceState,
        issue_voice_provenance_marker,
        verify_voice_provenance_marker,
    )

    executed = {"count": 0}
    reg = ToolRegistry()
    reg.register(ToolSpec(
        tool_id="voice.guard_op",
        description="Guarded op",
        input_schema={},
        output_schema={},
        risk_level=RiskLevel.HIGH,
        requires_approval=True,
        reversible=False,
        idempotent=False,
        handler=lambda _p: (executed.__setitem__("count", executed["count"] + 1) or {"ok": True}),
    ))
    engine = AutonomousTaskEngine(
        registry=reg,
        store=TaskStore(db_path=tmp_path / "p12b.db"),
        perm_mgr=PermissionManager(confirmation_ttl_s=30.0),
    )
    monkeypatch.setattr("core.tasks.get_task_engine", lambda: engine)

    emitted = []
    bus = MagicMock()
    bus.emit = lambda event, payload: emitted.append((event, payload))
    router = IntentRouter(bus=bus)

    rec = engine.plan_request("op", session_id="s-guard", explicit_steps=[{"step_id": "s1", "tool_id": "voice.guard_op", "params": {}}])
    rec = engine.run_task(rec.task_id, session_id="s-guard")
    assert rec.status.value == "awaiting_approval"

    # 1. Forged source="voice" WITHOUT provenance marker MUST be rejected
    asyncio.run(router._async_route({"text": "Yes, confirm", "source": "voice", "session_id": "s-guard", "request_id": "f1"}))
    assert executed["count"] == 0

    # 2. Forged source="voice" with BOGUS marker MUST be rejected
    asyncio.run(router._async_route({"text": "Yes, confirm", "source": "voice", "session_id": "s-guard", "request_id": "f2", "_voice_provenance": "forged_marker"}))
    assert executed["count"] == 0

    # 3. Valid marker bound to a DIFFERENT request_id or session_id MUST be rejected
    wrong_rid_marker = issue_voice_provenance_marker("s-guard", "other-req")
    assert verify_voice_provenance_marker(wrong_rid_marker, "s-guard", "f3") is False
    asyncio.run(router._async_route({"text": "Yes, confirm", "source": "voice", "session_id": "s-guard", "request_id": "f3", "_voice_provenance": wrong_rid_marker}))
    assert executed["count"] == 0

    # 4. Real VoiceSessionController.submit_transcript attaches a valid provenance marker
    v_events = []
    v_bus = MagicMock()
    v_bus.emit = lambda ev, pl: v_events.append((ev, pl))
    vsc = VoiceSessionController(bus=v_bus, session_id="s-guard")
    vsc.transition(VoiceState.ACTIVATED)
    vsc.transition(VoiceState.RECORDING)
    vsc.transition(VoiceState.TRANSCRIBING)
    assert vsc.submit_transcript("Yes, confirm", request_id="real_r1") is True
    ti_payload = next(pl for ev, pl in v_events if ev == "TEXT_INPUT")
    assert verify_voice_provenance_marker(ti_payload.get("_voice_provenance"), "s-guard", "real_r1") is True

    # 5. Repeated STOP_OUTPUT on TTSAgent is safe and advances generation guard
    t_bus = MagicMock()
    tts = TTSAgent(bus=t_bus)
    gen0 = tts._drain_gen
    tts.handle_interrupt({})
    tts.handle_interrupt({})
    assert tts._drain_gen == gen0 + 2
    assert tts.current_process is None
    assert len(tts._speech_queue) == 0


def test_phase12c_provenance_replay_and_concurrency():
    import threading
    from core.voice.session import (
        consume_voice_provenance_marker,
        issue_voice_provenance_marker,
    )

    m = issue_voice_provenance_marker("sess-replay", "req-replay-1")
    # Different request_id or session_id rejected without consuming valid marker
    assert consume_voice_provenance_marker(m, "sess-replay", "req-other") is False
    assert consume_voice_provenance_marker(m, "sess-other", "req-replay-1") is False

    # Concurrent duplicate delivery: EXACTLY ONE thread may consume the marker
    winners = []
    lock = threading.Lock()
    barrier = threading.Barrier(8)

    def _race():
        barrier.wait()
        ok = consume_voice_provenance_marker(m, "sess-replay", "req-replay-1")
        if ok:
            with lock:
                winners.append(True)

    threads = [threading.Thread(target=_race) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=2.0)

    assert len(winners) == 1
    # Any subsequent replay MUST fail
    assert consume_voice_provenance_marker(m, "sess-replay", "req-replay-1") is False


def test_phase12c_real_cancellation_and_stale_task_isolation(tmp_path, monkeypatch):
    from core.intent_router import IntentRouter
    from core.permissions import PermissionManager, RiskLevel
    from core.tasks.engine import AutonomousTaskEngine
    from core.tasks.models import ToolSpec
    from core.tasks.registry import ToolRegistry
    from core.tasks.store import TaskStore
    from core.voice.session import issue_voice_provenance_marker

    ran = []

    def _step_op(params):
        ran.append(params.get("name"))
        return {"ok": True, "data": {"verified": True}}

    reg = ToolRegistry()
    reg.register(ToolSpec(
        tool_id="voice.gated_step",
        description="Gated step",
        input_schema={"name": str},
        output_schema={"verified": "bool"},
        risk_level=RiskLevel.HIGH,
        requires_approval=True,
        reversible=False,
        idempotent=False,
        handler=_step_op,
    ))
    engine = AutonomousTaskEngine(
        registry=reg,
        store=TaskStore(db_path=tmp_path / "p12c_iso.db"),
        perm_mgr=PermissionManager(confirmation_ttl_s=30.0),
    )
    monkeypatch.setattr("core.tasks.get_task_engine", lambda: engine)

    emitted = []
    bus = MagicMock()
    bus.emit = lambda ev, pl: emitted.append((ev, pl))
    router = IntentRouter(bus=bus)

    # Task A (2 steps) in sess-A + unrelated Task X in sess-X
    t_x = engine.plan_request("x", session_id="sess-X", explicit_steps=[{"step_id": "x1", "tool_id": "voice.gated_step", "params": {"name": "X"}}])
    t_x = engine.run_task(t_x.task_id, session_id="sess-X")
    t_a = engine.plan_request(
        "a",
        session_id="sess-A",
        explicit_steps=[
            {"step_id": "a1", "tool_id": "voice.gated_step", "params": {"name": "A1"}},
            {"step_id": "a2", "tool_id": "voice.gated_step", "params": {"name": "A2"}, "depends_on": ["a1"]},
        ],
    )
    t_a = engine.run_task(t_a.task_id, session_id="sess-A")
    tok_a = engine.get_pending_approval_token(t_a.task_id, session_id="sess-A")
    assert tok_a is not None

    # Cancel Task A via voice "stop"
    asyncio.run(router._async_route({"text": "stop", "source": "voice", "session_id": "sess-A", "request_id": "c_req_1"}))
    assert engine.get_task(t_a.task_id, session_id="sess-A").status.value == "cancelled"
    assert engine.get_pending_approval_token(t_a.task_id, session_id="sess-A") is None
    assert engine.get_task(t_x.task_id, session_id="sess-X").status.value == "awaiting_approval"
    assert ran == []

    # Repeated cancellation is safe
    engine.cancel_task(t_a.task_id, session_id="sess-A")
    assert engine.get_task(t_a.task_id, session_id="sess-A").status.value == "cancelled"

    # Task B starts in sess-A and completes cleanly without Task A interfering
    t_b = engine.plan_request("b", session_id="sess-A", explicit_steps=[{"step_id": "b1", "tool_id": "voice.gated_step", "params": {"name": "B1"}}])
    t_b = engine.run_task(t_b.task_id, session_id="sess-A")
    assert t_b.status.value == "awaiting_approval"
    asyncio.run(router._async_route({
        "text": "Yes, confirm",
        "source": "voice",
        "session_id": "sess-A",
        "request_id": "b_conf_1",
        "_voice_provenance": issue_voice_provenance_marker("sess-A", "b_conf_1"),
    }))
    assert engine.get_task(t_b.task_id, session_id="sess-A").status.value == "completed"
    assert engine.get_task(t_a.task_id, session_id="sess-A").status.value == "cancelled"
    assert ran == ["B1"]


def test_phase12d_provenance_expiry_capacity_and_no_eviction():
    import time
    from core.voice import session as vs

    # 1. Expired marker rejected
    old_ms = int((time.monotonic() - 180.0) * 1000)
    expired_m = vs.issue_voice_provenance_marker("s-exp", "r-exp", _issued_ms=old_ms)
    assert vs.verify_voice_provenance_marker(expired_m, "s-exp", "r-exp") is False
    assert vs.consume_voice_provenance_marker(expired_m, "s-exp", "r-exp") is False

    # 2. Capacity exhaustion fails closed and NEVER evicts an unexpired consumed nonce
    first_m = vs.issue_voice_provenance_marker("s-cap", "r-first")
    assert vs.consume_voice_provenance_marker(first_m, "s-cap", "r-first") is True

    future_exp_ms = int((time.monotonic() + 60.0) * 1000)
    saved = dict(vs._consumed_provenance_markers)
    try:
        with vs._provenance_lock:
            vs._consumed_provenance_markers.clear()
            first_nonce = first_m.split(".")[0]
            vs._consumed_provenance_markers[first_nonce] = future_exp_ms
            for i in range(vs._MAX_CONSUMED_MARKERS - 1):
                vs._consumed_provenance_markers[f"synthetic_nonce_{i}"] = future_exp_ms

        extra_m = vs.issue_voice_provenance_marker("s-cap", "r-extra")
        # At capacity: MUST fail closed
        assert vs.consume_voice_provenance_marker(extra_m, "s-cap", "r-extra") is False
        # First consumed unexpired marker MUST STILL be rejected (never evicted)
        assert vs.consume_voice_provenance_marker(first_m, "s-cap", "r-first") is False
    finally:
        with vs._provenance_lock:
            vs._consumed_provenance_markers.clear()
            vs._consumed_provenance_markers.update(saved)


def test_phase12d_listener_agent_event_bus_cancellation_integration(tmp_path, monkeypatch):
    import subprocess
    import time
    from agents.listener_agent import ListenerAgent
    from core.agent_bus import AgentBus
    from core.intent_router import IntentRouter
    from core.permissions import PermissionManager, RiskLevel
    from core.tasks.engine import AutonomousTaskEngine
    from core.tasks.models import ToolSpec
    from core.tasks.registry import ToolRegistry
    from core.tasks.store import TaskStore

    reg = ToolRegistry()
    reg.register(ToolSpec(
        tool_id="voice.bus_op",
        description="Bus gated op",
        input_schema={},
        output_schema={},
        risk_level=RiskLevel.HIGH,
        requires_approval=True,
        reversible=False,
        idempotent=False,
        handler=lambda _p: {"ok": True},
    ))
    engine = AutonomousTaskEngine(
        registry=reg,
        store=TaskStore(db_path=tmp_path / "p12d_bus.db"),
        perm_mgr=PermissionManager(confirmation_ttl_s=30.0),
    )
    monkeypatch.setattr("core.tasks.get_task_engine", lambda: engine)

    t_target = engine.plan_request("t", session_id="sess-bus", explicit_steps=[{"step_id": "s1", "tool_id": "voice.bus_op", "params": {}}])
    t_target = engine.run_task(t_target.task_id, session_id="sess-bus")
    t_other = engine.plan_request("o", session_id="sess-other-bus", explicit_steps=[{"step_id": "s1", "tool_id": "voice.bus_op", "params": {}}])
    t_other = engine.run_task(t_other.task_id, session_id="sess-other-bus")
    assert t_target.status.value == "awaiting_approval"
    assert t_other.status.value == "awaiting_approval"

    audio_file = tmp_path / "fake.wav"
    audio_file.write_bytes(b"RIFF")

    bus = AgentBus()
    bus.start()
    try:
        assert bus.wait_for_loop(timeout=3.0)
        listener = ListenerAgent(bus=bus)
        router = IntentRouter(bus=bus)
        _ = router  # subscribed on bus
        monkeypatch.setattr(listener, "_get_duration", lambda _p: 1.0)
        monkeypatch.setattr(listener.stt, "transcribe", lambda _p: "stop")
        monkeypatch.setattr(subprocess, "run", lambda *a, **kw: None)

        bus.emit("AUDIO_INPUT", {
            "path": str(audio_file),
            "request_id": "bus_stop_1",
            "session_id": "sess-bus",
            "context": {"session_id": "sess-bus"},
            "cleanup_after": False,
        })

        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline:
            cur = engine.get_task(t_target.task_id, session_id="sess-bus")
            if cur is not None and cur.status.value == "cancelled":
                break
            time.sleep(0.05)

        assert engine.get_task(t_target.task_id, session_id="sess-bus").status.value == "cancelled"
        assert engine.get_pending_approval_token(t_target.task_id, session_id="sess-bus") is None
        assert engine.get_task(t_other.task_id, session_id="sess-other-bus").status.value == "awaiting_approval"
    finally:
        if bus.loop and bus.loop.is_running():
            bus.loop.call_soon_threadsafe(bus.loop.stop)


def test_phase12d_late_completion_race_isolation(tmp_path):
    import threading
    from core.permissions import PermissionManager, RiskLevel
    from core.tasks.engine import AutonomousTaskEngine
    from core.tasks.models import ToolSpec
    from core.tasks.registry import ToolRegistry
    from core.tasks.store import TaskStore

    entered_a = threading.Event()
    release_a = threading.Event()
    step2_ran = {"flag": False}

    def _slow_a(_params):
        entered_a.set()
        release_a.wait(timeout=5.0)
        return {"ok": True, "data": {"late": True}}

    def _fast_b(_params):
        return {"ok": True, "data": {"verified": True}}

    def _after_a(_params):
        step2_ran["flag"] = True
        return {"ok": True}

    reg = ToolRegistry()
    reg.register(ToolSpec(
        tool_id="race.slow_a", description="Slow A", input_schema={}, output_schema={},
        risk_level=RiskLevel.LOW, requires_approval=False, reversible=True, idempotent=False,
        timeout_s=5.0, handler=_slow_a,
    ))
    reg.register(ToolSpec(
        tool_id="race.after_a", description="After A", input_schema={}, output_schema={},
        risk_level=RiskLevel.LOW, requires_approval=False, reversible=True, idempotent=False,
        timeout_s=2.0, handler=_after_a,
    ))
    reg.register(ToolSpec(
        tool_id="race.fast_b", description="Fast B", input_schema={}, output_schema={},
        risk_level=RiskLevel.LOW, requires_approval=False, reversible=True, idempotent=True,
        timeout_s=2.0, handler=_fast_b,
    ))
    engine = AutonomousTaskEngine(
        registry=reg,
        store=TaskStore(db_path=tmp_path / "p12d_race.db"),
        perm_mgr=PermissionManager(),
    )

    t_a = engine.plan_request(
        "task a",
        session_id="sess-race",
        explicit_steps=[
            {"step_id": "a1", "tool_id": "race.slow_a", "params": {}},
            {"step_id": "a2", "tool_id": "race.after_a", "params": {}, "depends_on": ["a1"]},
        ],
    )
    a_thread = threading.Thread(target=lambda: engine.run_task(t_a.task_id, session_id="sess-race"), daemon=True)
    a_thread.start()
    assert entered_a.wait(timeout=3.0)

    # Cancel A while its worker is blocked inside _slow_a
    c_a = engine.cancel_task(t_a.task_id, session_id="sess-race")
    assert c_a.status.value == "cancelled"
    assert "still finishing" in (c_a.final_summary or "").lower()

    # Start and complete Task B in the exact same session while A is still finishing
    t_b = engine.plan_request("task b", session_id="sess-race", explicit_steps=[{"step_id": "b1", "tool_id": "race.fast_b", "params": {}}])
    t_b = engine.run_task(t_b.task_id, session_id="sess-race")
    assert t_b.status.value == "completed"

    # Now release A so its worker completes late
    release_a.set()
    a_thread.join(timeout=3.0)

    # Verify strict isolation: A stays cancelled, step A2 never ran, B stays completed
    assert engine.get_task(t_a.task_id, session_id="sess-race").status.value == "cancelled"
    assert engine.get_task(t_b.task_id, session_id="sess-race").status.value == "completed"
    assert step2_ran["flag"] is False


def test_phase12e_stale_publication_and_tts_dispatch_guard(tmp_path, monkeypatch):
    import subprocess
    from agents.tts_agent import TTSAgent
    from core.permissions import PermissionManager, RiskLevel
    from core.tasks.engine import AutonomousTaskEngine
    from core.tasks.models import ToolSpec
    from core.tasks.registry import ToolRegistry
    from core.tasks.store import TaskStore

    reg = ToolRegistry()
    reg.register(ToolSpec(
        tool_id="pub.ok", description="OK op", input_schema={}, output_schema={},
        risk_level=RiskLevel.LOW, requires_approval=False, reversible=True, idempotent=True,
        handler=lambda _p: {"ok": True, "data": {"verified": True}},
    ))
    engine = AutonomousTaskEngine(
        registry=reg,
        store=TaskStore(db_path=tmp_path / "p12e.db"),
        perm_mgr=PermissionManager(),
    )
    monkeypatch.setattr("core.tasks.get_task_engine", lambda: engine)

    # Task A owns sess-pub at gen_a
    t_a = engine.plan_request("a", session_id="sess-pub", explicit_steps=[{"step_id": "s1", "tool_id": "pub.ok", "params": {}}])
    t_a = engine.run_task(t_a.task_id, session_id="sess-pub")
    gen_a = engine.get_task_generation(t_a.task_id, session_id="sess-pub")
    assert gen_a is not None
    assert engine.can_publish_task_result(t_a.task_id, session_id="sess-pub", generation=gen_a) is True

    # Independent session sess-other is completely isolated
    t_other = engine.plan_request("o", session_id="sess-other", explicit_steps=[{"step_id": "s1", "tool_id": "pub.ok", "params": {}}])
    t_other = engine.run_task(t_other.task_id, session_id="sess-other")
    gen_other = engine.get_task_generation(t_other.task_id, session_id="sess-other")

    # Task B supersedes Task A in sess-pub
    t_b = engine.plan_request("b", session_id="sess-pub", explicit_steps=[{"step_id": "s1", "tool_id": "pub.ok", "params": {}}])
    t_b = engine.run_task(t_b.task_id, session_id="sess-pub")
    gen_b = engine.get_task_generation(t_b.task_id, session_id="sess-pub")
    assert gen_b > gen_a

    # A can no longer publish; B and sess-other still can
    assert engine.can_publish_task_result(t_a.task_id, session_id="sess-pub", generation=gen_a) is False
    assert engine.can_publish_task_result(t_b.task_id, session_id="sess-pub", generation=gen_b) is True
    assert engine.can_publish_task_result(t_b.task_id, session_id="sess-pub", generation=gen_a) is False
    assert engine.can_publish_task_result(t_other.task_id, session_id="sess-other", generation=gen_other) is True

    # Queued stale speech for Task A is dropped by TTSAgent._drain_queue; Task B and non-task speech play once
    spoken = []

    class _FakeProc:
        def wait(self, timeout=None):
            return 0
        def poll(self):
            return 0

    def _fake_popen(cmd, *a, **kw):
        spoken.append(cmd[-1])
        return _FakeProc()

    monkeypatch.setattr(subprocess, "Popen", _fake_popen)
    tts = TTSAgent(bus=MagicMock())
    tts._speech_queue.append(("STALE A SUCCESS", {"task_id": t_a.task_id, "session_id": "sess-pub", "task_generation": gen_a}))
    tts._speech_queue.append(("Task B done.", {"task_id": t_b.task_id, "session_id": "sess-pub", "task_generation": gen_b}))
    tts._speech_queue.append(("General reply.", {"request_id": "chat_1"}))
    tts._draining = True
    tts._drain_queue(tts._drain_gen)

    assert spoken == ["Task B done.", "General reply."]

    # Cancelling Task B immediately revokes publication permission
    engine.cancel_task(t_b.task_id, session_id="sess-pub")
    assert engine.can_publish_task_result(t_b.task_id, session_id="sess-pub", generation=gen_b) is False


def test_phase12f_tts_engine_injection_metadata_fail_closed_and_orchestrator_guard(tmp_path, monkeypatch):
    import subprocess
    from agents.tts_agent import TTSAgent
    from core.orchestrator import Orchestrator
    from core.permissions import PermissionManager, RiskLevel
    from core.tasks.engine import AutonomousTaskEngine
    from core.tasks.models import ToolSpec
    from core.tasks.registry import ToolRegistry
    from core.tasks.store import TaskStore

    reg = ToolRegistry()
    reg.register(ToolSpec(
        tool_id="f12.op", description="F12 op", input_schema={}, output_schema={},
        risk_level=RiskLevel.LOW, requires_approval=False, reversible=True, idempotent=True,
        handler=lambda _p: {"ok": True, "data": {"verified": True}},
    ))
    engine = AutonomousTaskEngine(
        registry=reg,
        store=TaskStore(db_path=tmp_path / "p12f.db"),
        perm_mgr=PermissionManager(),
    )
    monkeypatch.setattr("core.tasks.get_task_engine", lambda: engine)

    t1 = engine.plan_request("t1", session_id="s-12f", explicit_steps=[{"step_id": "s1", "tool_id": "f12.op", "params": {}}])
    t1 = engine.run_task(t1.task_id, session_id="s-12f")
    g1 = engine.get_task_generation(t1.task_id, session_id="s-12f")
    t2 = engine.plan_request("t2", session_id="s-12f", explicit_steps=[{"step_id": "s1", "tool_id": "f12.op", "params": {}}])
    t2 = engine.run_task(t2.task_id, session_id="s-12f")
    g2 = engine.get_task_generation(t2.task_id, session_id="s-12f")

    spoken = []

    class _FakeProc:
        def wait(self, timeout=None):
            return 0
        def poll(self):
            return 0

    monkeypatch.setattr(subprocess, "Popen", lambda cmd, *a, **kw: (spoken.append(cmd[-1]) or _FakeProc()))

    # 1. Explicit engine injection on TTSAgent (no global lookup needed)
    t_bus = MagicMock()
    t_bus.executor = MagicMock(submit=lambda fn, *a, **kw: None)
    tts = TTSAgent(bus=t_bus, task_engine=engine)
    assert tts._task_engine is engine

    # 2. Missing / non-int task_generation fails closed for task-associated speech
    assert tts._can_speak_task_payload({"task_id": t2.task_id, "session_id": "s-12f"}) is False
    assert tts._can_speak_task_payload({"task_id": t2.task_id, "session_id": "s-12f", "task_generation": True}) is False
    assert tts._can_speak_task_payload({"task_id": t2.task_id, "session_id": "s-12f", "task_generation": "2"}) is False

    # 3. Stale task t1 rejected; current task t2 and non-task speech accepted (including nested INTERACTION_FINAL payload)
    tts.handle_speak({"text": "stale t1", "payload": {"task_id": t1.task_id, "task_session_id": "s-12f", "task_generation": g1}})
    assert spoken == []
    tts.handle_speak({"text": "current t2", "payload": {"task_id": t2.task_id, "task_session_id": "s-12f", "task_generation": g2}})
    tts.handle_speak({"text": "plain chat", "request_id": "chat_ok"})
    assert spoken == ["current t2", "plain chat"]

    # 4. Orchestrator._on_interaction_ready drops stale task completions (no STM_UPDATE / INTERACTION_FINAL)
    o_events = []
    orch = object.__new__(Orchestrator)
    orch.bus = MagicMock(emit=lambda ev, pl, **kw: o_events.append((ev, pl)))
    orch._on_interaction_ready({
        "text": "stale done",
        "request_id": "req_stale",
        "task_id": t1.task_id,
        "task_session_id": "s-12f",
        "task_generation": g1,
    })
    assert o_events == []

    orch._on_interaction_ready({
        "text": "fresh done",
        "request_id": "req_fresh",
        "task_id": t2.task_id,
        "task_session_id": "s-12f",
        "task_generation": g2,
    })
    assert [ev for ev, _ in o_events] == ["STM_UPDATE", "INTERACTION_FINAL"]


def test_phase12g_atomic_publish_if_current_no_interleave(tmp_path):
    import threading
    from core.permissions import PermissionManager, RiskLevel
    from core.tasks.engine import AutonomousTaskEngine
    from core.tasks.models import ToolSpec
    from core.tasks.registry import ToolRegistry
    from core.tasks.store import TaskStore

    reg = ToolRegistry()
    reg.register(ToolSpec(
        tool_id="g12.op", description="G12 op", input_schema={}, output_schema={},
        risk_level=RiskLevel.LOW, requires_approval=False, reversible=True, idempotent=True,
        handler=lambda _p: {"ok": True, "data": {"verified": True}},
    ))
    engine = AutonomousTaskEngine(
        registry=reg,
        store=TaskStore(db_path=tmp_path / "p12g.db"),
        perm_mgr=PermissionManager(),
    )

    t1 = engine.plan_request("t1", session_id="s-12g", explicit_steps=[{"step_id": "s1", "tool_id": "g12.op", "params": {}}])
    t1 = engine.run_task(t1.task_id, session_id="s-12g")
    g1 = engine.get_task_generation(t1.task_id, session_id="s-12g")

    # 1. Reentrant read inside atomic publish succeeds without deadlock
    published_events = []
    cancel_entered = threading.Event()
    publish_done = threading.Event()
    cancel_completed_before_publish = {"flag": False}

    def _cancel_concurrent():
        cancel_entered.set()
        engine.cancel_task(t1.task_id, session_id="s-12g")
        if not publish_done.is_set():
            cancel_completed_before_publish["flag"] = True

    canceller = threading.Thread(target=_cancel_concurrent, daemon=True)

    def _publish():
        # Reentrant ownership read must NOT deadlock under RLock
        assert engine.get_task_generation(t1.task_id, session_id="s-12g") == g1
        canceller.start()
        cancel_entered.wait(timeout=2.0)
        # While we hold the engine RLock, cancel_task MUST block and cannot flip ownership mid-publish
        assert cancel_completed_before_publish["flag"] is False
        published_events.append("t1_done")
        publish_done.set()

    ok = engine.publish_if_current(t1.task_id, session_id="s-12g", generation=g1, publish=_publish)
    canceller.join(timeout=2.0)
    assert ok is True
    assert published_events == ["t1_done"]
    assert cancel_completed_before_publish["flag"] is False

    # 2. After cancellation completes, publish_if_current returns False and never calls publish
    re_called = []
    assert engine.publish_if_current(t1.task_id, session_id="s-12g", generation=g1, publish=lambda: re_called.append(True)) is False
    assert re_called == []

    # 3. Verify main.py wires shared get_task_engine() into TTSAgent
    main_src = (BACKEND_DIR / "main.py").read_text(encoding="utf-8")
    assert "TTSAgent(bus, task_engine=get_task_engine())" in main_src


def test_phase12h_sync_publish_contract_and_tts_reservations(tmp_path):
    import pytest
    from core.permissions import PermissionManager, RiskLevel
    from core.tasks.engine import AutonomousTaskEngine
    from core.tasks.models import ToolSpec
    from core.tasks.registry import ToolRegistry
    from core.tasks.store import TaskStore

    reg = ToolRegistry()
    reg.register(ToolSpec(
        tool_id="h12.op", description="H12 op", input_schema={}, output_schema={},
        risk_level=RiskLevel.LOW, requires_approval=False, reversible=True, idempotent=True,
        handler=lambda _p: {"ok": True, "data": {"verified": True}},
    ))
    engine = AutonomousTaskEngine(
        registry=reg,
        store=TaskStore(db_path=tmp_path / "p12h.db"),
        perm_mgr=PermissionManager(),
    )

    t1 = engine.plan_request("t1", session_id="s-12h", explicit_steps=[{"step_id": "s1", "tool_id": "h12.op", "params": {}}])
    t1 = engine.run_task(t1.task_id, session_id="s-12h")
    g1 = engine.get_task_generation(t1.task_id, session_id="s-12h")

    # 1. Awaitable callback MUST be explicitly rejected (no escaping the RLock)
    async def _async_pub():
        return "escaped"

    with pytest.raises(TypeError, match="non-awaitable"):
        engine.publish_if_current(t1.task_id, session_id="s-12h", generation=g1, publish=_async_pub)

    # 2. Valid reservation consumed EXACTLY ONCE
    assert engine.reserve_tts_dispatch(t1.task_id, "s-12h", g1, "disp_1") is True
    assert engine.consume_tts_dispatch("disp_1", t1.task_id, "s-12h", g1) is True
    assert engine.consume_tts_dispatch("disp_1", t1.task_id, "s-12h", g1) is False

    # 3. Cancellation invalidates a pending reservation before dispatch
    assert engine.reserve_tts_dispatch(t1.task_id, "s-12h", g1, "disp_cancel") is True
    engine.cancel_task(t1.task_id, session_id="s-12h")
    assert engine.consume_tts_dispatch("disp_cancel", t1.task_id, "s-12h", g1) is False

    # 4. Supersession invalidates a pending reservation for the previous task
    t2 = engine.plan_request("t2", session_id="s-12h", explicit_steps=[{"step_id": "s1", "tool_id": "h12.op", "params": {}}])
    t2 = engine.run_task(t2.task_id, session_id="s-12h")
    g2 = engine.get_task_generation(t2.task_id, session_id="s-12h")
    assert engine.reserve_tts_dispatch(t2.task_id, "s-12h", g2, "disp_sup") is True

    t3 = engine.plan_request("t3", session_id="s-12h", explicit_steps=[{"step_id": "s1", "tool_id": "h12.op", "params": {}}])
    t3 = engine.run_task(t3.task_id, session_id="s-12h")
    assert engine.consume_tts_dispatch("disp_sup", t2.task_id, "s-12h", g2) is False

    # 5. Stale / invalid metadata cannot reserve
    assert engine.reserve_tts_dispatch(t2.task_id, "s-12h", g2, "disp_stale") is False
    assert engine.reserve_tts_dispatch(t3.task_id, "s-12h", True, "disp_bool") is False


def test_phase12i_atomic_tts_launch_gate(tmp_path):
    import threading
    import pytest
    from core.permissions import PermissionManager, RiskLevel
    from core.tasks.engine import AutonomousTaskEngine
    from core.tasks.models import ToolSpec
    from core.tasks.registry import ToolRegistry
    from core.tasks.store import TaskStore

    reg = ToolRegistry()
    reg.register(ToolSpec(
        tool_id="i12.op", description="I12 op", input_schema={}, output_schema={},
        risk_level=RiskLevel.LOW, requires_approval=False, reversible=True, idempotent=True,
        handler=lambda _p: {"ok": True, "data": {"verified": True}},
    ))
    engine = AutonomousTaskEngine(
        registry=reg,
        store=TaskStore(db_path=tmp_path / "p12i.db"),
        perm_mgr=PermissionManager(),
    )

    t1 = engine.plan_request("t1", session_id="s-12i", explicit_steps=[{"step_id": "s1", "tool_id": "i12.op", "params": {}}])
    t1 = engine.run_task(t1.task_id, session_id="s-12i")
    g1 = engine.get_task_generation(t1.task_id, session_id="s-12i")

    # 1. Cancellation wins before launch -> launch callback MUST NOT run
    launched = []
    assert engine.reserve_tts_dispatch(t1.task_id, "s-12i", g1, "d_cancel") is True
    engine.cancel_task(t1.task_id, session_id="s-12i")
    ok, proc = engine.launch_tts_if_current("d_cancel", t1.task_id, "s-12i", g1, launch=lambda: launched.append("proc") or object())
    assert ok is False and proc is None and launched == []

    # 2. Launch wins first -> cancel_task blocks until launch finishes, and replay fails
    t2 = engine.plan_request("t2", session_id="s-12i", explicit_steps=[{"step_id": "s1", "tool_id": "i12.op", "params": {}}])
    t2 = engine.run_task(t2.task_id, session_id="s-12i")
    g2 = engine.get_task_generation(t2.task_id, session_id="s-12i")
    assert engine.reserve_tts_dispatch(t2.task_id, "s-12i", g2, "d_win") is True

    cancel_started = threading.Event()
    launch_done = threading.Event()
    cancel_beat_launch = {"flag": False}

    def _canceller():
        cancel_started.set()
        engine.cancel_task(t2.task_id, session_id="s-12i")
        if not launch_done.is_set():
            cancel_beat_launch["flag"] = True

    c_thread = threading.Thread(target=_canceller, daemon=True)

    def _atomic_launch():
        c_thread.start()
        cancel_started.wait(timeout=2.0)
        assert cancel_beat_launch["flag"] is False
        launched.append("t2_proc")
        launch_done.set()
        return "FAKE_PROC"

    ok2, proc2 = engine.launch_tts_if_current("d_win", t2.task_id, "s-12i", g2, launch=_atomic_launch)
    c_thread.join(timeout=2.0)
    assert ok2 is True and proc2 == "FAKE_PROC" and cancel_beat_launch["flag"] is False

    # Replay of consumed reservation MUST fail
    ok_replay, proc_replay = engine.launch_tts_if_current("d_win", t2.task_id, "s-12i", g2, launch=lambda: launched.append("replay"))
    assert ok_replay is False and proc_replay is None and launched == ["t2_proc"]

    # 3. Awaitable launch callback explicitly rejected
    t3 = engine.plan_request("t3", session_id="s-12i", explicit_steps=[{"step_id": "s1", "tool_id": "i12.op", "params": {}}])
    t3 = engine.run_task(t3.task_id, session_id="s-12i")
    g3 = engine.get_task_generation(t3.task_id, session_id="s-12i")
    assert engine.reserve_tts_dispatch(t3.task_id, "s-12i", g3, "d_async") is True

    async def _async_launch():
        return "BAD"

    with pytest.raises(TypeError, match="non-awaitable"):
        engine.launch_tts_if_current("d_async", t3.task_id, "s-12i", g3, launch=_async_launch)


def test_phase12j_tts_process_ownership_isolation_and_shutdown(tmp_path, monkeypatch):
    import subprocess
    from agents.tts_agent import TTSAgent
    from core.permissions import PermissionManager, RiskLevel
    from core.tasks.engine import AutonomousTaskEngine
    from core.tasks.models import ToolSpec
    from core.tasks.registry import ToolRegistry
    from core.tasks.store import TaskStore

    reg = ToolRegistry()
    reg.register(ToolSpec(
        tool_id="j12.op", description="J12 op", input_schema={}, output_schema={},
        risk_level=RiskLevel.LOW, requires_approval=False, reversible=True, idempotent=True,
        handler=lambda _p: {"ok": True, "data": {"verified": True}},
    ))
    engine = AutonomousTaskEngine(
        registry=reg,
        store=TaskStore(db_path=tmp_path / "p12j.db"),
        perm_mgr=PermissionManager(),
    )

    t_a = engine.plan_request("a", session_id="s-12j", explicit_steps=[{"step_id": "s1", "tool_id": "j12.op", "params": {}}])
    t_a = engine.run_task(t_a.task_id, session_id="s-12j")
    g_a = engine.get_task_generation(t_a.task_id, session_id="s-12j")

    procs = []

    class _ControlledProc:
        def __init__(self, label):
            self.label = label
            self.terminated = False
            self.reaped = False
        def poll(self):
            return 0 if self.reaped else None
        def terminate(self):
            self.terminated = True
        def wait(self, timeout=None):
            self.reaped = True
            return 0
        def kill(self):
            self.terminated = True

    def _fake_popen(cmd, *a, **kw):
        p = _ControlledProc(cmd[-1])
        procs.append(p)
        return p

    monkeypatch.setattr(subprocess, "Popen", _fake_popen)
    t_bus = MagicMock()
    t_bus.executor = MagicMock(submit=lambda fn, *a, **kw: None)
    tts = TTSAgent(bus=t_bus, task_engine=engine)

    # 1. Launch speech for Task A -> verify process ownership record established
    tts.handle_speak({"text": "Task A speaking", "task_id": t_a.task_id, "task_session_id": "s-12j", "task_generation": g_a})
    proc_a = procs[0]
    assert tts.current_process is proc_a
    assert tts._current_owner[:3] == (t_a.task_id, "s-12j", g_a)

    # 2. Supersede Task A with Task B and launch Task B speech -> Task A terminated & reaped
    t_b = engine.plan_request("b", session_id="s-12j", explicit_steps=[{"step_id": "s1", "tool_id": "j12.op", "params": {}}])
    t_b = engine.run_task(t_b.task_id, session_id="s-12j")
    g_b = engine.get_task_generation(t_b.task_id, session_id="s-12j")
    tts.handle_speak({"text": "Task B speaking", "task_id": t_b.task_id, "task_session_id": "s-12j", "task_generation": g_b})
    proc_b = procs[1]
    assert proc_a.terminated is True and proc_a.reaped is True
    assert tts.current_process is proc_b
    assert tts._current_owner[:3] == (t_b.task_id, "s-12j", g_b)

    # 3. Delayed cancellation for OLD Task A MUST NOT terminate Task B's live process
    tts.handle_interrupt({"task_id": t_a.task_id})
    assert proc_b.terminated is False and proc_b.reaped is False
    assert tts.current_process is proc_b

    # 4. Shutdown terminates and reaps Task B's process and clears ownership; repeated calls safe
    tts.shutdown()
    tts.shutdown()
    assert proc_b.terminated is True and proc_b.reaped is True
    assert tts.current_process is None
    assert tts._current_owner is None


def test_phase12k_ordinary_speech_protected_and_atomic_registration(tmp_path, monkeypatch):
    import subprocess
    from agents.tts_agent import TTSAgent
    from core.permissions import PermissionManager, RiskLevel
    from core.tasks.engine import AutonomousTaskEngine
    from core.tasks.models import ToolSpec
    from core.tasks.registry import ToolRegistry
    from core.tasks.store import TaskStore

    reg = ToolRegistry()
    reg.register(ToolSpec(
        tool_id="k12.op", description="K12 op", input_schema={}, output_schema={},
        risk_level=RiskLevel.LOW, requires_approval=False, reversible=True, idempotent=True,
        handler=lambda _p: {"ok": True, "data": {"verified": True}},
    ))
    engine = AutonomousTaskEngine(
        registry=reg,
        store=TaskStore(db_path=tmp_path / "p12k.db"),
        perm_mgr=PermissionManager(),
    )

    class _ControlledProc:
        def __init__(self):
            self.terminated = False
            self.reaped = False
        def poll(self):
            return 0 if self.reaped else None
        def terminate(self):
            self.terminated = True
        def wait(self, timeout=None):
            self.reaped = True
            return 0
        def kill(self):
            self.terminated = True

    proc_box = []
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, *a, **kw: (proc_box.append(_ControlledProc()) or proc_box[-1]))

    t_bus = MagicMock()
    t_bus.executor = MagicMock(submit=lambda fn, *a, **kw: None)
    tts = TTSAgent(bus=t_bus, task_engine=engine)

    # 1. Ordinary non-task speech MUST NOT be terminated by a task-specific cancellation
    tts.handle_speak({"text": "Ordinary reply", "request_id": "chat_12k"})
    ordinary_proc = proc_box[0]
    assert tts.current_process is ordinary_proc
    assert tts._current_owner is None
    tts.handle_interrupt({"task_id": "some_old_task"})
    assert ordinary_proc.terminated is False and ordinary_proc.reaped is False
    assert tts.current_process is ordinary_proc

    # General barge-in (no task_id) still stops ordinary speech cleanly
    tts.handle_interrupt({})
    assert ordinary_proc.terminated is True and ordinary_proc.reaped is True
    assert tts.current_process is None

    # 2. _drain_queue() also registers full (task_id, session_id, gen, dispatch_id) inside atomic launch callback
    t1 = engine.plan_request("t1", session_id="s-12k", explicit_steps=[{"step_id": "s1", "tool_id": "k12.op", "params": {}}])
    t1 = engine.run_task(t1.task_id, session_id="s-12k")
    g1 = engine.get_task_generation(t1.task_id, session_id="s-12k")

    observed_during_start = {}
    orig_emit = t_bus.emit
    def _spy_emit(ev, pl, **kw):
        if ev == "TTS_START":
            observed_during_start["owner"] = tts._current_owner
            observed_during_start["proc"] = tts.current_process
        return orig_emit(ev, pl, **kw)
    t_bus.emit = _spy_emit

    tts._speech_queue.append(("Task 1 queued", {"task_id": t1.task_id, "task_session_id": "s-12k", "task_generation": g1}))
    tts._draining = True
    tts._drain_queue(tts._drain_gen)
    assert observed_during_start["proc"] is proc_box[1]
    assert observed_during_start["owner"] is not None
    assert observed_during_start["owner"][:3] == (t1.task_id, "s-12k", g1)
    assert tts.current_process is None and tts._current_owner is None
