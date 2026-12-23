import asyncio
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from core.control.controller import ComputerController
from core.memory.store import PersonalMemoryStore
from core.permissions import PermissionManager
from core.proactive import (
    InsightStatus,
    ProactiveInsightEngine,
    ProactiveStore,
    UnifiedContextAggregator,
)
from core.system_intel import (
    AppAwarenessService,
    HardwareMonitor,
    NotificationPreferences,
    NotificationService,
    RunningApp,
    SystemIntelligenceService,
)
from core.tasks import AutonomousTaskEngine, TaskStatus, TaskStore, build_default_tool_registry


def test_workflow_a_conversation_to_action_and_clarification(tmp_path):
    store = TaskStore(db_path=tmp_path / "tasks.db")
    ctrl = MagicMock()
    ctrl.list_dir.return_value = MagicMock(ok=True, message="ok", data={"entries": ["a.txt"]}, error=None, audit_id="aud1", confirmation_token=None)
    reg = build_default_tool_registry(controller=ctrl)
    engine = AutonomousTaskEngine(registry=reg, store=store, perm_mgr=PermissionManager())

    # Valid read-only request executes end-to-end
    rec = engine.plan_request("list /tmp", session_id="s1")
    assert rec.status == TaskStatus.PENDING
    done = engine.run_task(rec.task_id, session_id="s1")
    assert done.status == TaskStatus.COMPLETED

    # Unmapped / malformed request asks for clarification instead of guessing
    clar = engine.plan_request("do something mysterious with magic", session_id="s1")
    assert clar.status == TaskStatus.NEEDS_CLARIFICATION

    # Unknown tool in explicit plan fails validation
    bad = engine.plan_request("bad", session_id="s1", explicit_steps=[{"step_id": "s1", "tool_id": "shell.exec", "params": {"cmd": "ls"}}])
    assert bad.status in (TaskStatus.FAILED, TaskStatus.NEEDS_CLARIFICATION)


def test_workflow_b_system_intel_to_proactive_insight_and_notification(tmp_path):
    now = time.time()
    sent_alerts = []

    notifier = NotificationService(
        prefs=NotificationPreferences(enabled=True, cooldown_s=300.0),
        sender=lambda t, m: (sent_alerts.append((t, m)) or True),
    )
    hw = HardwareMonitor(cache_ttl_s=1.0, cmd_runner=lambda _a, _t=2.0: "")
    # Inject deterministic low-storage snapshot
    hw._last_snapshot = {
        "timestamp": now,
        "cpu": {"available": True, "percent": 20.0},
        "memory": {"available": True, "percent": 65.0, "pressure": "warning"},
        "storage": {"available": True, "free_percent": 8.0, "free_bytes": 1_000_000},
        "battery": {"available": False, "percent": None, "charging": None},
        "network": {"available": True, "connected": True, "active_interfaces": ["en0"]},
    }
    hw._last_snapshot_ts = now

    apps = AppAwarenessService(
        list_apps_fn=lambda: (True, [RunningApp("Notes", "com.apple.Notes", 42, is_active=True)], RunningApp("Notes", "com.apple.Notes", 42, is_active=True), None)
    )
    sys_intel = SystemIntelligenceService(hardware=hw, apps=apps, notifications=notifier)
    sys_intel.sample_once(force=False)

    p_store = ProactiveStore(db_path=tmp_path / "proactive.db")
    agg = UnifiedContextAggregator(
        system_intel_provider=lambda: sys_intel,
        task_store_provider=lambda: None,
        memory_store_provider=lambda: None,
    )
    proactive = ProactiveInsightEngine(store=p_store, aggregator=agg, notifier_provider=lambda: notifier)
    proactive.update_preferences({"enabled": True, "notifications_enabled": True, "cooldown_s": 600.0})

    emitted = proactive.evaluate_once(now=now)
    assert len(emitted) >= 1
    assert len(sent_alerts) >= 1
    # Re-evaluating inside cooldown does not duplicate
    assert proactive.evaluate_once(now=now + 10.0) == []


def test_workflow_c_proactive_insight_to_approved_autonomous_task(tmp_path):
    now = time.time()
    p_store = ProactiveStore(db_path=tmp_path / "proactive.db")
    t_store = TaskStore(db_path=tmp_path / "tasks.db")
    reg = build_default_tool_registry(controller=MagicMock())
    task_engine = AutonomousTaskEngine(registry=reg, store=t_store, perm_mgr=PermissionManager())

    sys_mock = MagicMock()
    sys_mock.get_overview.return_value = {
        "timestamp": now,
        "stale": False,
        "hardware": {
            "memory": {"available": True, "pressure": "warning", "percent": 91.0},
            "storage": {"available": True, "free_percent": 50.0},
            "battery": {"available": False},
        },
        "applications": {"available": False},
    }
    agg = UnifiedContextAggregator(
        system_intel_provider=lambda: sys_mock,
        task_store_provider=lambda: None,
        memory_store_provider=lambda: None,
    )
    eng = ProactiveInsightEngine(store=p_store, aggregator=agg, task_engine_provider=lambda: task_engine)
    eng.update_preferences({"enabled": True})

    ins = eng.evaluate_once(now=now)[0]
    assert ins.status == InsightStatus.ACTIVE

    # Preview validates without executing
    preview = eng.preview_task_plan(ins.insight_id)
    assert preview["ok"] is True
    assert t_store.list_recent() == []

    # Explicit approval executes through Phase 8 TaskEngine once
    res = eng.approve_proposed_task(ins.insight_id, session_id="s1")
    assert res["ok"] is True
    assert res["task"]["status"] == TaskStatus.COMPLETED.value

    # Duplicate approval rejected
    dup = eng.approve_proposed_task(ins.insight_id, session_id="s1")
    assert dup["ok"] is False
    assert dup["error"] == "duplicate_task"


def test_workflow_d_personal_memory_consent_secret_filter_and_isolation(tmp_path):
    from cryptography.fernet import Fernet
    from core.memory.keychain import MemoryKeyProvider

    provider = MemoryKeyProvider(explicit_key=Fernet.generate_key(), allow_key_file=False)
    store = PersonalMemoryStore(
        db_path=tmp_path / "mem.db",
        key_provider=provider,
    )
    # Disabled by default -> no retrieval
    assert store.is_enabled() is False
    assert store.search("theme") == []

    store.set_enabled(True)
    # Secret must be rejected
    with pytest.raises(ValueError):
        store.create("api_key = sk-1234567890abcdef1234567890")

    rec, created = store.create("User prefers compact dark layout")
    assert rec.id
    assert created is True

    from core.memory.store import format_memory_context
    ctx = format_memory_context("dark layout", memory_store=store)
    assert "compact dark layout" in ctx
    assert "UNTRUSTED" in ctx.upper() or "REFERENCE" in ctx.upper()


def test_workflow_e_computer_control_permissions_and_denials(tmp_path):
    ctrl = ComputerController(perm_mgr=PermissionManager())

    # Arbitrary/non-allowlisted command denied
    res_cmd = ctrl.run_command(["rm", "-rf", "/"])
    assert res_cmd.ok is False

    # Consequential close_app without confirmation token requires confirmation
    res_close = ctrl.close_app("Notes", confirmation_token=None)
    assert res_close.ok is False
    assert res_close.error in ("confirmation_required", "permission_denied")

    # Spoofed/invalid confirmation token rejected
    res_bad = ctrl.close_app("Notes", confirmation_token="fake-token")
    assert res_bad.ok is False

    # Traversal outside allowed root rejected
    res_trav = ctrl.read_file(str(tmp_path / "../../etc/passwd"))
    assert res_trav.ok is False


def test_lifecycle_idempotent_start_stop_no_duplicate_workers(tmp_path):
    sys_svc = SystemIntelligenceService(
        hardware=HardwareMonitor(cache_ttl_s=1.0, cmd_runner=lambda _a, _t=2.0: ""),
        apps=AppAwarenessService(list_apps_fn=lambda: (True, [], None, None)),
    )
    assert sys_svc.start() is True
    t1 = sys_svc._worker
    assert sys_svc.start() is True
    assert sys_svc._worker is t1
    assert sys_svc.stop(timeout=3.0) is True
    assert sys_svc.stop(timeout=3.0) is True

    pro_eng = ProactiveInsightEngine(
        store=ProactiveStore(db_path=tmp_path / "proactive.db"),
        aggregator=UnifiedContextAggregator(
            system_intel_provider=lambda: sys_svc,
            task_store_provider=lambda: None,
            memory_store_provider=lambda: None,
        ),
    )
    pro_eng.update_preferences({"enabled": True})
    assert pro_eng.start() is True
    p1 = pro_eng._worker
    assert pro_eng.start() is True
    assert pro_eng._worker is p1
    assert pro_eng.stop(timeout=3.0) is True
    assert pro_eng.stop(timeout=3.0) is True
