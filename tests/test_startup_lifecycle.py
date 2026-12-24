import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import requests

import main as max_main
from agents.telemetry_agent import TelemetryAgent
from core.kernel_state import KernelStateManager, SystemState
from skills.scraper_skill import ScraperSkill, UnsafeURLError, fetch_public_url, validate_public_url


def _make_state_mgr(initial: SystemState = SystemState.CONNECTING) -> KernelStateManager:
    mgr = KernelStateManager()
    mgr.current_state = initial
    mgr._last_state_change = 0.0
    return mgr


# --- Test A: Required agent failure ---

def test_a_required_agent_failure_cleans_up_and_sets_error():
    mgr = _make_state_mgr()
    orig_state, orig_ts = mgr.current_state, mgr._last_state_change
    try:
        mock_bus = MagicMock()
        cleaned = []
        reg = max_main.ResourceRegistry()
        reg.register("telemetry", object(), cleanup=lambda: cleaned.append("telemetry"))
        reg.register("vision", object(), cleanup=lambda: cleaned.append("vision"))

        result = max_main.finalize_boot_state(
            failed_required=[("memory", "init failed")],
            failed_optional=[],
            instances={},
            bus=mock_bus,
            state_mgr=mgr,
            registry=reg,
        )
        assert result == SystemState.ERROR
        assert mgr.get_state() == SystemState.ERROR
        assert cleaned == ["vision", "telemetry"]  # LIFO
        event_name, payload = mock_bus.emit.call_args[0]
        assert event_name == "SYSTEM_ERROR"
        assert payload["fatal"] is True
    finally:
        mgr.current_state, mgr._last_state_change = orig_state, orig_ts


# --- Test B: Optional agent failure ---

def test_b_optional_agent_failure_sets_degraded_and_keeps_resources():
    mgr = _make_state_mgr()
    orig_state, orig_ts = mgr.current_state, mgr._last_state_change
    try:
        mock_bus = MagicMock()
        cleaned = []
        reg = max_main.ResourceRegistry()
        reg.register("cognition", object(), cleanup=lambda: cleaned.append("cognition"))

        result = max_main.finalize_boot_state(
            failed_required=[],
            failed_optional=[("vision", "no camera")],
            instances={},
            bus=mock_bus,
            state_mgr=mgr,
            registry=reg,
        )
        assert result == SystemState.DEGRADED
        assert mgr.get_state() == SystemState.DEGRADED
        assert cleaned == []
        assert reg.has("cognition")
        event_name, payload = mock_bus.emit.call_args[0]
        assert event_name == "SYSTEM_BOOT"
        assert payload["status"] == "degraded"
    finally:
        mgr.current_state, mgr._last_state_change = orig_state, orig_ts


# --- Test C: Successful initialization & single registration ---

def test_c_successful_init_sets_ready_and_registers_once():
    mgr = _make_state_mgr()
    orig_state, orig_ts = mgr.current_state, mgr._last_state_change
    try:
        mock_bus = MagicMock()
        reg = max_main.ResourceRegistry()
        assert reg.register("cognition", object()) is True
        assert reg.register("cognition", object()) is False
        assert reg.names() == ["cognition"]

        result = max_main.finalize_boot_state(
            failed_required=[],
            failed_optional=[],
            instances={},
            bus=mock_bus,
            state_mgr=mgr,
            registry=reg,
        )
        assert result == SystemState.READY
        assert mgr.get_state() == SystemState.READY
        event_name, payload = mock_bus.emit.call_args[0]
        assert event_name == "SYSTEM_BOOT"
        assert payload["status"] == "online"
    finally:
        mgr.current_state, mgr._last_state_change = orig_state, orig_ts


# --- Test D: Partial skill bundle failure ---

def test_d_partial_skill_bundle_failure_cleans_up_previous_skills():
    stopped = []

    class GoodSkill:
        def __init__(self, name):
            self.name = name

        def stop(self):
            stopped.append(self.name)

    def failing_factory():
        raise RuntimeError("skill 3 boom")

    with pytest.raises(RuntimeError, match="skill 3 boom"):
        max_main.init_skill_bundle([
            ("s1", lambda: GoodSkill("s1")),
            ("s2", lambda: GoodSkill("s2")),
            ("s3", failing_factory),
        ])

    assert stopped == ["s2", "s1"]  # Reverse order cleanup


# --- Test E: Telemetry lifecycle ---

def test_e_telemetry_lifecycle_no_duplicates_joins_and_restarts(monkeypatch):
    mock_bus = MagicMock()
    agent = TelemetryAgent(mock_bus)

    # Start twice -> exact same thread (no duplicate worker)
    agent.start()
    t1 = agent._thread
    assert t1 is not None and t1.is_alive()
    agent.start()
    assert agent._thread is t1

    # Stop wakes interruptible wait and joins cleanly
    assert agent.stop(timeout=2.0) is True
    assert not t1.is_alive()
    assert agent.is_alive() is False

    # Repeated stop is idempotent
    assert agent.stop(timeout=2.0) is True

    # Stopped agent must not emit telemetry or heartbeat
    mock_bus.emit.reset_mock()
    agent.poll()
    agent.heartbeat()
    mock_bus.emit.assert_not_called()

    # Clean restart creates a fresh worker and stops cleanly
    agent.start()
    t2 = agent._thread
    assert t2 is not None and t2.is_alive() and t2 is not t1
    assert agent.stop(timeout=2.0) is True
    assert not t2.is_alive()


# --- Test F: SwarmBoot lifecycle ---

def test_f_swarm_boot_no_duplicate_threads_and_shutdown_waits():
    lc = max_main.LifecycleController()
    started = threading.Event()
    finished = threading.Event()

    def slow_boot():
        started.set()
        lc.shutdown_event.wait(timeout=2.0)
        finished.set()

    t1 = lc.start_boot(slow_boot)
    assert t1 is not None
    assert started.wait(timeout=2.0)

    # Duplicate start returns existing thread
    t2 = lc.start_boot(slow_boot)
    assert t2 is t1

    fake_app = SimpleNamespace(state=SimpleNamespace(telemetry=None))
    fake_orch = MagicMock()
    fake_state = _make_state_mgr(SystemState.READY)
    orig, orig_ts = fake_state.current_state, fake_state._last_state_change
    try:
        errors = lc.shutdown_sync(fake_app, fake_orch, state_mgr=fake_state, thread_timeout=2.0)
        assert finished.is_set()
        assert not t1.is_alive()
        assert errors == []
        # Cannot start boot after shutdown
        assert lc.start_boot(slow_boot) is None
    finally:
        fake_state.current_state, fake_state._last_state_change = orig, orig_ts


# --- Test G: LazyLoader lifecycle ---

def test_g_lazy_loader_blocked_after_shutdown_and_joined():
    lc = max_main.LifecycleController()
    started = threading.Event()
    exited = threading.Event()

    def slow_lazy():
        started.set()
        lc.shutdown_event.wait(timeout=2.0)
        exited.set()

    t = lc.start_lazy_loader(slow_lazy)
    assert t is not None
    assert started.wait(timeout=2.0)

    fake_app = SimpleNamespace(state=SimpleNamespace(telemetry=None))
    fake_orch = MagicMock()
    fake_state = _make_state_mgr(SystemState.READY)
    orig, orig_ts = fake_state.current_state, fake_state._last_state_change
    try:
        lc.shutdown_sync(fake_app, fake_orch, state_mgr=fake_state, thread_timeout=2.0)
        assert exited.is_set()
        assert not t.is_alive()
        assert lc.start_lazy_loader(slow_lazy) is None
    finally:
        fake_state.current_state, fake_state._last_state_change = orig, orig_ts


# --- Test H: Full shutdown order, isolation, and idempotency ---

def test_h_full_shutdown_order_error_isolation_and_idempotency():
    lc = max_main.LifecycleController()
    order = []

    def fail_cleanup():
        order.append("res_fail")
        raise RuntimeError("cleanup boom")

    def ok_cleanup():
        order.append("res_ok")

    lc.registry.register("r1", object(), cleanup=ok_cleanup)
    lc.registry.register("r2", object(), cleanup=fail_cleanup)

    fake_app = SimpleNamespace(state=SimpleNamespace(telemetry="active"))
    fake_orch = MagicMock()
    fake_orch.bus.emit.side_effect = lambda name, *a, **kw: order.append(f"emit:{name}")
    fake_orch.stop.side_effect = lambda: order.append("orch_stop")
    fake_orch.bus.stop.side_effect = lambda: order.append("bus_stop")

    fake_state = _make_state_mgr(SystemState.READY)
    orig, orig_ts = fake_state.current_state, fake_state._last_state_change
    try:
        errors = lc.shutdown_sync(fake_app, fake_orch, state_mgr=fake_state, thread_timeout=2.0)
        # Failing resource recorded but did NOT block remaining cleanup
        assert any(name == "r2" for name, _ in errors)
        assert order == ["res_fail", "res_ok", "emit:STOP_VISION", "orch_stop", "bus_stop"]
        assert fake_app.state.telemetry is None

        # Repeated shutdown is strictly a no-op
        order.clear()
        assert lc.shutdown_sync(fake_app, fake_orch, state_mgr=fake_state, thread_timeout=2.0) == []
        assert order == []
    finally:
        fake_state.current_state, fake_state._last_state_change = orig, orig_ts


# --- Scraper SSRF regression spy verification ---

@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8000/health",
    "http://localhost:8000/status",
    "http://169.254.169.254/latest/meta-data/",
    "http://metadata.google.internal/",
    "http://10.0.0.1/",
])
def test_scraper_all_entry_points_never_invoke_network(url, monkeypatch):
    import socket

    # Even if DNS were tricked, forbidden literals/hostnames are blocked before any network call
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))],
    )

    net_calls = []
    monkeypatch.setattr(requests, "get", lambda *a, **kw: net_calls.append(("get", a)))
    monkeypatch.setattr(requests.Session, "get", lambda *a, **kw: net_calls.append(("session.get", a)))
    monkeypatch.setattr(requests.Session, "request", lambda *a, **kw: net_calls.append(("session.request", a)))

    with pytest.raises(UnsafeURLError):
        fetch_public_url(url, headers={})
    assert net_calls == []

    mock_bus = MagicMock()
    skill = ScraperSkill(mock_bus)
    skill.handle_scrape({"url": url, "request_id": "spy_1"})
    assert net_calls == []
    _, payload = mock_bus.emit.call_args[0]
    assert payload.get("error") == "ssrf_blocked"


@pytest.mark.asyncio
async def test_phase5_lifespan_registers_llm_and_recorder_cleanup(monkeypatch):
    import sys
    import types

    events = []

    fake_llm_mgr = types.SimpleNamespace(unload=lambda: events.append("llm_unload"))
    fake_recorder = types.SimpleNamespace(cleanup=lambda: events.append("recorder_cleanup"))

    monkeypatch.setitem(
        sys.modules,
        "core.llm_engine.model_manager",
        types.SimpleNamespace(get_local_model_manager=lambda: fake_llm_mgr),
    )
    monkeypatch.setitem(
        sys.modules,
        "core.vision.engine",
        types.SimpleNamespace(
            get_screen_recorder=lambda: fake_recorder,
            clear_all_ocr_caches=lambda: events.append("ocr_cache_clear"),
        ),
    )
    monkeypatch.setattr(max_main.lifecycle, "start_boot", lambda fn: None)
    monkeypatch.setattr(max_main.lifecycle, "shutdown_sync", lambda *a, **kw: max_main.lifecycle.registry.cleanup_all())

    async with max_main.lifespan(max_main.app):
        assert max_main.lifecycle.registry.has("local_model_manager")
        assert max_main.lifecycle.registry.has("screen_recorder")
        assert max_main.lifecycle.registry.has("vision_ocr_cache")

    assert "llm_unload" in events
    assert "recorder_cleanup" in events
    assert "ocr_cache_clear" in events

