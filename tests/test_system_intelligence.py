import asyncio
import os
import sys
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from core.system_intel import (
    AppAwarenessService,
    EventBasis,
    EventSeverity,
    HardwareMonitor,
    NotificationPreferences,
    NotificationService,
    RunningApp,
    SystemEventDetector,
    SystemIntelPreferences,
    SystemIntelligenceService,
    is_in_quiet_hours,
    parse_battery_health,
    parse_memory_pressure_level,
    parse_pmset_batt,
    parse_pmset_therm,
)


def test_hardware_parsers_and_missing_values():
    # Charging battery
    batt = parse_pmset_batt(
        "Now drawing from 'AC Power'\n -InternalBattery-0 (id=12345)\t78%; charging; 0:45 remaining present: true\n"
    )
    assert batt["available"] is True
    assert batt["percent"] == 78
    assert batt["charging"] is True
    assert batt["power_source"] == "AC"

    # Discharging battery
    dis = parse_pmset_batt(
        "Now drawing from 'Battery Power'\n -InternalBattery-0\t19%; discharging; 1:10 remaining\n"
    )
    assert dis["available"] is True
    assert dis["percent"] == 19
    assert dis["charging"] is False
    assert dis["power_source"] == "Battery"

    # Desktop Mac without battery must NOT report 0%
    no_batt = parse_pmset_batt("Now drawing from 'AC Power'\n")
    assert no_batt["available"] is False
    assert no_batt["percent"] is None
    assert no_batt["state"] == "no_battery"

    # Thermal normal vs unavailable
    therm_ok = parse_pmset_therm("Note: No thermal warning level has been recorded\nCPU_Speed_Limit = 100\n")
    assert therm_ok["available"] is True
    assert therm_ok["warning_level"] == "normal"
    assert therm_ok["cpu_speed_limit"] == 100

    therm_none = parse_pmset_therm("")
    assert therm_none["available"] is False
    assert therm_none["warning_level"] is None

    # Battery health
    health = parse_battery_health("      Cycle Count: 142\n      Condition: Normal\n")
    assert health == {"available": True, "cycle_count": 142, "condition": "Normal"}
    assert parse_battery_health(None)["available"] is False

    # Memory pressure
    assert parse_memory_pressure_level("1") == "normal"
    assert parse_memory_pressure_level("2") == "warning"
    assert parse_memory_pressure_level("4") == "critical"
    assert parse_memory_pressure_level(None) is None


def test_hardware_monitor_caching_and_concurrency():
    calls = {"count": 0}

    def fake_cmd(args, timeout=3.0):
        calls["count"] += 1
        return ""

    mon = HardwareMonitor(cache_ttl_s=10.0, cmd_runner=fake_cmd)
    s1 = mon.snapshot(force=True)
    first_calls = calls["count"]
    s2 = mon.snapshot(force=False)
    assert s2["timestamp"] == s1["timestamp"]
    assert calls["count"] == first_calls  # served from cache

    results = []
    threads = [threading.Thread(target=lambda: results.append(mon.snapshot(force=False))) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)
    assert len(results) == 5


def test_app_awareness_privacy_default_and_permission_denied():
    window_called = {"count": 0}

    def fake_apps():
        return (
            True,
            [
                RunningApp(name="Safari", bundle_id="com.apple.Safari", pid=101, is_active=True),
                RunningApp(name="Notes", bundle_id="com.apple.Notes", pid=202, is_active=False),
            ],
            RunningApp(name="Safari", bundle_id="com.apple.Safari", pid=101, is_active=True),
            None,
        )

    def fake_titles():
        window_called["count"] += 1
        return False, {}, "macOS Screen Recording permission is required to read window titles."

    svc = AppAwarenessService(list_apps_fn=fake_apps, window_titles_fn=fake_titles)

    # Default: window titles disabled -> must NOT query titles
    snap = svc.snapshot(window_titles_enabled=False)
    assert snap.available is True
    assert snap.frontmost.name == "Safari"
    assert snap.frontmost.window_title is None
    assert window_called["count"] == 0

    # Opt-in without permission -> graceful degradation
    snap2 = svc.snapshot(window_titles_enabled=True)
    assert window_called["count"] == 1
    assert snap2.window_titles_permitted is False
    assert "Screen Recording" in (snap2.permission_note or "")


def test_event_detector_thresholds_dedupe_and_app_events():
    detector = SystemEventDetector(event_cooldown_s=60.0)
    prefs = SystemIntelPreferences(cpu_high_threshold_percent=80.0, cpu_sustained_samples=2)

    hw_high = {
        "cpu": {"available": True, "percent": 92.0},
        "memory": {"available": True, "percent": 95.0, "pressure": "warning"},
        "storage": {"available": True, "free_percent": 4.0, "free_bytes": 1000},
        "battery": {"available": True, "percent": 15.0, "charging": False},
        "network": {"available": True, "connected": True, "active_interfaces": ["en0"]},
    }

    e1 = detector.evaluate_hardware(hw_high, prefs, now=100.0)
    types_1 = {e.event_type for e in e1}
    assert "high_cpu_sustained" not in types_1  # needs 2 sustained samples
    assert "high_memory_pressure" in types_1
    assert "low_storage" in types_1
    assert "battery_low" in types_1

    e2 = detector.evaluate_hardware(hw_high, prefs, now=110.0)
    by_type = {e.event_type: e for e in e2}
    assert "high_cpu_sustained" in by_type
    assert by_type["high_cpu_sustained"].basis == EventBasis.INFERRED
    assert "high_memory_pressure" not in by_type  # deduped by cooldown

    # Network & charging change
    hw_changed = {
        **hw_high,
        "battery": {"available": True, "percent": 16.0, "charging": True},
        "network": {"available": True, "connected": False, "active_interfaces": []},
    }
    e3 = detector.evaluate_hardware(hw_changed, prefs, now=120.0)
    types_3 = {e.event_type for e in e3}
    assert "battery_charging_changed" in types_3
    assert "network_changed" in types_3

    # App launch, termination, active switch
    apps_a = AppAwarenessService(
        list_apps_fn=lambda: (
            True,
            [RunningApp("Finder", "com.apple.finder", 1, is_active=True)],
            RunningApp("Finder", "com.apple.finder", 1, is_active=True),
            None,
        )
    ).snapshot()
    assert detector.evaluate_apps(apps_a, now=200.0) == []  # baseline only

    apps_b = AppAwarenessService(
        list_apps_fn=lambda: (
            True,
            [RunningApp("Notes", "com.apple.Notes", 2, is_active=True)],
            RunningApp("Notes", "com.apple.Notes", 2, is_active=True),
            None,
        )
    ).snapshot()
    ae = detector.evaluate_apps(apps_b, now=205.0)
    ae_types = {e.event_type for e in ae}
    assert {"app_launched", "app_terminated", "active_app_changed"} <= ae_types


def test_notification_cooldown_quiet_hours_and_retry_on_failure():
    sent = []

    def fake_send(title, msg):
        sent.append((title, msg))
        return len(sent) != 1  # fail first call, succeed after

    svc = NotificationService(
        prefs=NotificationPreferences(enabled=True, cooldown_s=300.0),
        sender=fake_send,
    )

    # First delivery fails -> should NOT poison cooldown
    r1 = svc.notify("Alert", "Low battery", category="battery", severity=EventSeverity.WARNING, now=1000.0)
    assert r1.delivered is False
    assert r1.reason == "delivery_failed"

    # Immediate retry succeeds
    r2 = svc.notify("Alert", "Low battery", category="battery", severity=EventSeverity.WARNING, now=1001.0)
    assert r2.delivered is True

    # Duplicate inside cooldown is suppressed
    r3 = svc.notify("Alert", "Low battery", category="battery", severity=EventSeverity.WARNING, now=1050.0)
    assert r3.delivered is False
    assert r3.suppressed is True
    assert r3.reason == "cooldown_active"

    # Category disabled suppresses notification
    svc.update_preferences({"categories": {"cpu": False}})
    r4 = svc.notify("CPU", "High", category="cpu", severity=EventSeverity.WARNING, now=1100.0)
    assert r4.suppressed is True
    assert r4.reason == "category_disabled:cpu"

    # Quiet hours check (22:00 -> 07:00)
    qh = NotificationPreferences(quiet_hours_enabled=True, quiet_start_hour=22, quiet_end_hour=7)
    assert isinstance(is_in_quiet_hours(qh, time.time()), bool)


def test_service_lifecycle_and_cognition_context():
    hw = HardwareMonitor(cache_ttl_s=1.0, cmd_runner=lambda _a, _t=2.0: "")
    apps = AppAwarenessService(
        list_apps_fn=lambda: (
            True,
            [RunningApp("Terminal", "com.apple.Terminal", 99, is_active=True)],
            RunningApp("Terminal", "com.apple.Terminal", 99, is_active=True),
            None,
        )
    )
    svc = SystemIntelligenceService(
        hardware=hw,
        apps=apps,
        preferences=SystemIntelPreferences(sample_interval_s=5.0),
    )

    assert svc.is_running() is False
    assert svc.start() is True
    assert svc.start() is True  # idempotent
    assert svc.is_running() is True
    assert svc.stop(timeout=3.0) is True
    assert svc.is_running() is False

    # Query routing
    assert svc.is_system_query("How much memory is available?") is True
    assert svc.is_system_query("Which application is currently active?") is True
    assert svc.is_system_query("Tell me a joke about cats.") is False

    ctx = svc.format_context_for_query("Which application is currently active?")
    assert "HOST SYSTEM SNAPSHOT" in ctx
    assert "Terminal" in ctx
    assert "Battery: unavailable" in ctx  # never fabricates missing battery


def test_cognition_agent_injects_system_context_only_for_system_queries():
    from agents.cognition_agent import CognitionAgent

    captured = {}

    class FakeLLM:
        async def generate_stream(self, prompt, context, extra_context="", memory_store=None, session_id=None):
            captured[prompt] = extra_context
            yield "ok"

    class FakeBus:
        loop = None
        def subscribe(self, *a, **kw): pass
        def emit(self, *a, **kw): pass
        async def request(self, *a, **kw): return None

    agent = CognitionAgent(FakeBus(), FakeLLM())
    asyncio.run(agent._think({"text": "How much memory is available?", "request_id": "r1"}))
    asyncio.run(agent._think({"text": "Explain photosynthesis.", "request_id": "r2"}))

    assert "HOST SYSTEM SNAPSHOT" in captured["How much memory is available?"]
    assert "HOST SYSTEM SNAPSHOT" not in captured["Explain photosynthesis."]


def test_system_intel_http_endpoints_and_tool_registry():
    os.environ["MAX_ACCESS_TOKEN"] = "test-phase9-token"
    from api.http_server import app
    from core.tasks.registry import build_default_tool_registry

    client = TestClient(app)
    # Unauthenticated request rejected
    assert client.get("/system/overview").status_code in (401, 403)

    headers = {"Authorization": "Bearer test-phase9-token"}
    assert client.get("/system/status", headers=headers).status_code == 200
    ov = client.get("/system/overview", headers=headers)
    assert ov.status_code == 200
    body = ov.json()
    assert "timestamp" in body and "hardware" in body and "applications" in body

    assert client.get("/system/hardware", headers=headers).status_code == 200
    assert client.get("/system/apps", headers=headers).status_code == 200
    assert client.get("/system/active-app", headers=headers).status_code == 200
    assert client.get("/system/events", headers=headers).status_code == 200
    assert client.get("/system/notifications", headers=headers).status_code == 200
    assert client.get("/system/notifications/preferences", headers=headers).status_code == 200

    # Validation rejects out-of-range sample interval
    bad = client.put("/system/preferences", headers=headers, json={"sample_interval_s": 0.1})
    assert bad.status_code == 422

    # Valid notification pref update
    np_upd = client.put("/system/notifications/preferences", headers=headers, json={"quiet_hours_enabled": False})
    assert np_upd.status_code == 200

    # Tool registry exposes read-only system tools
    reg = build_default_tool_registry(controller=MagicMock())
    tool_ids = {t["tool_id"] for t in reg.list_tools()}
    assert "system.overview" in tool_ids
    assert "system.active_app" in tool_ids
