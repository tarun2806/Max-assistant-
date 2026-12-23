import os
import stat
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from core.proactive import (
    InsightStatus,
    ProactiveInsightEngine,
    ProactivePreferences,
    ProactiveStore,
    UnifiedContextAggregator,
)
from core.tasks import AutonomousTaskEngine, TaskStore, build_default_tool_registry


def _make_fake_sys(ts: float, mem_pressure: str = "warning", free_pct: float = 10.0, batt_pct: int = 15, charging: bool = False):
    svc = MagicMock()
    svc.get_overview.return_value = {
        "timestamp": ts,
        "stale": False,
        "hardware": {
            "memory": {"available": True, "pressure": mem_pressure, "percent": 92.0},
            "storage": {"available": True, "free_percent": free_pct},
            "battery": {"available": True, "percent": batt_pct, "charging": charging},
        },
        "applications": {
            "available": True,
            "timestamp": ts,
            "running_count": 3,
            "frontmost": {"name": "Notes", "bundle_id": "com.apple.Notes", "window_title": "SECRET_TITLE"},
        },
    }
    return svc


def _make_fake_task_store(ts: float):
    st = MagicMock()
    st.list_recent.return_value = [
        {"task_id": "t_fail", "goal": "Read logs", "status": "failed", "error": "access_denied", "updated_at": ts},
        {"task_id": "t_wait", "goal": "Close app", "status": "awaiting_approval", "updated_at": ts},
    ]
    return st


def _make_fake_mem_store(enabled: bool = True):
    ms = MagicMock()
    ms.is_enabled.return_value = enabled
    entry = MagicMock()
    entry.to_dict.return_value = {"id": "m1", "content": "I prefer dark mode", "updated_at": time.time()}
    ms.search.return_value = [entry]
    return ms


def test_context_provenance_freshness_and_untrusted_handling():
    now = 10000.0
    # Stale system overview (600s old vs 300s max) must be rejected
    agg = UnifiedContextAggregator(
        system_intel_provider=lambda: _make_fake_sys(now - 600.0),
        task_store_provider=lambda: _make_fake_task_store(now - 10.0),
        memory_store_provider=lambda: _make_fake_mem_store(enabled=True),
    )
    res = agg.collect(max_age_s=300.0, now=now)
    assert res["rejected_stale"] >= 1
    sources = {i.source for i in res["items"]}
    assert "system_intel.hardware" not in sources
    mem_items = [i for i in res["items"] if i.source == "personal_memory"]
    assert len(mem_items) == 1
    assert mem_items[0].untrusted is True

    # Fresh app item strips window_title and marks untrusted
    agg2 = UnifiedContextAggregator(
        system_intel_provider=lambda: _make_fake_sys(now - 5.0),
        task_store_provider=lambda: None,
        memory_store_provider=lambda: _make_fake_mem_store(enabled=False),
    )
    res2 = agg2.collect(max_age_s=300.0, now=now)
    app_items = [i for i in res2["items"] if i.source == "system_intel.apps"]
    assert len(app_items) == 1
    assert app_items[0].untrusted is True
    assert "window_title" not in (app_items[0].data["frontmost"] or {})
    assert not any(i.source == "personal_memory" for i in res2["items"])


def test_disabled_by_default_and_worker_lifecycle(tmp_path):
    store = ProactiveStore(db_path=tmp_path / "proactive.db")
    agg = UnifiedContextAggregator(
        system_intel_provider=lambda: _make_fake_sys(time.time()),
        task_store_provider=lambda: None,
        memory_store_provider=lambda: None,
    )
    eng = ProactiveInsightEngine(store=store, aggregator=agg)

    assert eng.get_preferences()["enabled"] is False
    assert eng.get_preferences()["auto_execute"] is False
    assert eng.evaluate_once() == []
    assert eng.start() is False  # refuses to start while disabled

    eng.update_preferences({"enabled": True})
    assert eng.start() is True
    assert eng.start() is True  # idempotent
    assert eng.is_running() is True
    assert eng.stop(timeout=3.0) is True
    assert eng.is_running() is False

    # DB permissions are restrictive
    mode = stat.S_IMODE((tmp_path / "proactive.db").stat().st_mode)
    assert mode == 0o600


def test_insight_generation_dedupe_cooldown_frequency_and_feedback(tmp_path):
    now = time.time()
    store = ProactiveStore(db_path=tmp_path / "proactive.db")
    agg = UnifiedContextAggregator(
        system_intel_provider=lambda: _make_fake_sys(now),
        task_store_provider=lambda: _make_fake_task_store(now),
        memory_store_provider=lambda: _make_fake_mem_store(enabled=True),
    )
    eng = ProactiveInsightEngine(store=store, aggregator=agg)
    eng.update_preferences({"enabled": True, "max_suggestions_per_window": 3, "cooldown_s": 1800.0})

    emitted = eng.evaluate_once(now=now)
    assert len(emitted) == 3  # capped by max_suggestions_per_window

    # Immediate re-eval produces no duplicates (cooldown + cap)
    assert eng.evaluate_once(now=now + 5.0) == []

    first_id = emitted[0].insight_id
    assert eng.mark_useful(first_id)["status"] == InsightStatus.USEFUL.value
    assert eng.snooze(first_id, duration_s=120.0)["status"] == InsightStatus.SNOOZED.value
    assert eng.dismiss(first_id)["status"] == InsightStatus.DISMISSED.value

    # Retention pruning works without error
    assert isinstance(store.prune(now=now + 10 * 86400.0), int)


def test_preview_and_explicit_approval_prevents_duplicates(tmp_path):
    now = time.time()
    p_store = ProactiveStore(db_path=tmp_path / "proactive.db")
    t_store = TaskStore(db_path=tmp_path / "tasks.db")
    reg = build_default_tool_registry(controller=MagicMock())
    task_engine = AutonomousTaskEngine(registry=reg, store=t_store)

    agg = UnifiedContextAggregator(
        system_intel_provider=lambda: _make_fake_sys(now, mem_pressure="warning", free_pct=50.0, batt_pct=80, charging=True),
        task_store_provider=lambda: None,
        memory_store_provider=lambda: None,
    )
    eng = ProactiveInsightEngine(store=p_store, aggregator=agg, task_engine_provider=lambda: task_engine)
    eng.update_preferences({"enabled": True})

    emitted = eng.evaluate_once(now=now)
    assert len(emitted) == 1
    ins_id = emitted[0].insight_id

    # Preview does NOT create a task
    preview = eng.preview_task_plan(ins_id)
    assert preview["ok"] is True
    assert preview["steps"][0]["tool_id"] == "system.overview"
    assert preview["steps"][0]["requires_approval"] is False
    assert t_store.list_recent() == []

    # Explicit approval creates the task once
    approved = eng.approve_proposed_task(ins_id)
    assert approved["ok"] is True
    task_id = approved["task"]["task_id"]
    assert task_id.startswith("task_")

    # Second approval is blocked as duplicate
    dup = eng.approve_proposed_task(ins_id)
    assert dup["ok"] is False
    assert dup["error"] == "duplicate_task"


def test_proactive_http_endpoints_auth_and_validation():
    os.environ["MAX_ACCESS_TOKEN"] = "test-phase10-token"
    from api.http_server import app

    client = TestClient(app)
    assert client.get("/proactive/status").status_code in (401, 403)

    headers = {"Authorization": "Bearer test-phase10-token"}
    assert client.get("/proactive/status", headers=headers).status_code == 200
    assert client.get("/proactive/insights", headers=headers).status_code == 200
    assert client.get("/proactive/preferences", headers=headers).status_code == 200
    assert client.get("/proactive/insights/nonexistent", headers=headers).status_code == 404

    # Validation rejects out-of-range fields
    assert client.put("/proactive/preferences", headers=headers, json={"min_confidence": 5.0}).status_code == 422
    assert client.post("/proactive/insights/foo/snooze", headers=headers, json={"duration_s": 1}).status_code == 422
