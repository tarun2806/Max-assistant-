import asyncio
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def test_approval_token_parameter_binding():
    from core.permissions import (
        PermissionAction,
        PermissionDecision,
        PermissionManager,
        RiskLevel,
        canonical_param_digest,
    )

    pm = PermissionManager(confirmation_ttl_s=0.2)

    # Equivalent normalized parameters produce identical digests
    d1 = canonical_param_digest("fs.write", "write", "a.txt", {"b": " hello ", "a": 1})
    d2 = canonical_param_digest("fs.write", "write", "a.txt", {"a": 1, "b": "hello"})
    assert d1 == d2

    # Issue token bound to exact params & session
    base = PermissionAction(
        tool_id="msg.send",
        action="send_message",
        risk_level=RiskLevel.CRITICAL,
        target="WhatsApp:Alice",
        session_id="sess-1",
        requires_confirmation=True,
        params={"recipient": "Alice", "body": "Hi"},
    )
    res = pm.check(base)
    assert res.decision == PermissionDecision.REQUIRE_CONFIRMATION
    assert res.confirmation_token and res.param_digest

    # Changed message content rejected (token remains valid only for exact params)
    changed_body = PermissionAction(**{**base.__dict__, "params": {"recipient": "Alice", "body": "Transfer money"}})
    assert pm.check(changed_body, confirmation_token=res.confirmation_token).decision == PermissionDecision.REQUIRE_CONFIRMATION

    # Changed recipient rejected
    changed_rcpt = PermissionAction(**{**base.__dict__, "params": {"recipient": "Bob", "body": "Hi"}})
    assert pm.check(changed_rcpt, confirmation_token=res.confirmation_token).decision == PermissionDecision.REQUIRE_CONFIRMATION

    # Changed session rejected
    changed_sess = PermissionAction(**{**base.__dict__, "session_id": "sess-2"})
    assert pm.check(changed_sess, confirmation_token=res.confirmation_token).decision == PermissionDecision.REQUIRE_CONFIRMATION

    # Changed tool rejected
    changed_tool = PermissionAction(**{**base.__dict__, "tool_id": "other.tool"})
    assert pm.check(changed_tool, confirmation_token=res.confirmation_token).decision == PermissionDecision.REQUIRE_CONFIRMATION

    # Exact match with normalized whitespace succeeds once
    normalized = PermissionAction(**{**base.__dict__, "params": {"body": " Hi ", "recipient": "Alice"}})
    assert pm.check(normalized, confirmation_token=res.confirmation_token).decision == PermissionDecision.ALLOW

    # Replay rejected
    assert pm.check(base, confirmation_token=res.confirmation_token).decision == PermissionDecision.REQUIRE_CONFIRMATION

    # Malformed digest rejected
    bad_digest = PermissionAction(**{**base.__dict__, "param_digest": "not-a-sha256"})
    assert pm.check(bad_digest).decision == PermissionDecision.DENY

    # Expired token rejected
    exp_res = pm.check(base)
    time.sleep(0.25)
    assert pm.check(base, confirmation_token=exp_res.confirmation_token).decision == PermissionDecision.REQUIRE_CONFIRMATION


def test_camera_session_ownership():
    from fastapi.testclient import TestClient
    import api.http_server as http_server
    from core.vision.engine import visual_session_memory

    visual_session_memory.clear_all()
    os.environ["MAX_ACCESS_TOKEN"] = "phase1-test-token"
    try:
        visual_session_memory.record(
            "cam-sess-1",
            {"summary": "desk with laptop"},
            owner_id="principal-a",
        )

        # Unsigned spoofed principal header is rejected (403)
        client = TestClient(http_server.app)
        spoofed = client.delete(
            "/vision/camera/session?session_id=cam-sess-1",
            headers={
                "Authorization": "Bearer phase1-test-token",
                "X-Max-Principal": "principal-a",
            },
        )
        assert spoofed.status_code == 403

        tok_a = http_server.issue_principal_token("principal-a")
        tok_b = http_server.issue_principal_token("principal-b")

        # Different authenticated principal cannot delete
        denied = client.delete(
            "/vision/camera/session?session_id=cam-sess-1",
            headers={
                "Authorization": "Bearer phase1-test-token",
                "X-Max-Principal": tok_b,
            },
        )
        assert denied.status_code == 403

        # Token rotation does NOT break ownership for the same signed principal
        os.environ["MAX_ACCESS_TOKEN"] = "phase1-rotated-token"
        resp = client.delete(
            "/vision/camera/session?session_id=cam-sess-1",
            headers={
                "Authorization": "Bearer phase1-rotated-token",
                "X-Max-Principal": tok_a,
            },
        )
        assert resp.status_code == 200
        assert resp.json()["cleared"] == 1

        # Missing session is safe
        resp2 = client.delete(
            "/vision/camera/session?session_id=does-not-exist",
            headers={
                "Authorization": "Bearer phase1-rotated-token",
                "X-Max-Principal": tok_a,
            },
        )
        assert resp2.status_code == 200
        assert resp2.json()["cleared"] == 0

        # Invalid auth rejected
        resp3 = client.delete(
            "/vision/camera/session?session_id=cam-sess-1",
            headers={"Authorization": "Bearer wrong-token"},
        )
        assert resp3.status_code == 403
    finally:
        visual_session_memory.clear_all()


def test_open_app_delegates_to_task_engine_and_deduplicates(monkeypatch):
    from agents.command_agent import CommandAgent
    from unittest.mock import patch

    bus = MagicMock()
    agent = CommandAgent(bus)

    calls = []

    class FakeRec:
        task_id = "task-open-1"
        final_summary = "Opened Safari"
        status = type("S", (), {"value": "completed"})()

    class FakeEngine:
        def plan_request(self, req, session_id="", explicit_steps=None):
            calls.append(("plan", req, session_id, explicit_steps[0].tool_id))
            return type("P", (), {"task_id": "task-open-1", "status": type("S", (), {"value": "pending"})()})()

        def run_task(self, task_id, session_id=""):
            calls.append(("run", task_id, session_id))
            return FakeRec()

    with patch("core.tasks.get_task_engine", return_value=FakeEngine()), \
         patch("core.platform.macos.MacOSAdapter.open_application") as direct_open:
        msg1 = agent.handle_open({"app": "Safari", "session_id": "sess-open-1", "request_id": "open-dup-1"})
        msg2 = agent.handle_open({"app": "Safari", "session_id": "sess-open-1", "request_id": "open-dup-1"})
        assert "Successfully opened Safari" in msg1
        assert "Duplicate" in msg2
        direct_open.assert_not_called()
        assert len(calls) == 2
        assert calls[0][3] == "app.launch"


def test_send_message_blocks_blind_keystrokes_even_after_confirmation():
    from agents.command_agent import CommandAgent
    from unittest.mock import patch

    bus = MagicMock()
    agent = CommandAgent(bus)

    # First call requires confirmation token
    with patch("agents.command_agent.subprocess.run") as mock_run:
        agent.handle_send_message({
            "contact": "Alice",
            "app_name": "WhatsApp",
            "message": "Hello",
            "auto_send": True,
            "session_id": "sess-msg-1",
            "request_id": "msg-1",
        })
        mock_run.assert_not_called()

    token = bus.emit.call_args_list[-1][0][1]["confirmation_token"]
    assert token

    # Even WITH a valid confirmation token, blind keystroke automation is disabled
    with patch("agents.command_agent.subprocess.run") as mock_run:
        agent.handle_send_message({
            "contact": "Alice",
            "app_name": "WhatsApp",
            "message": "Hello",
            "auto_send": True,
            "session_id": "sess-msg-1",
            "confirmation_token": token,
            "request_id": "msg-2",
        })
        mock_run.assert_not_called()

    payload = bus.emit.call_args_list[-1][0][1]
    assert payload.get("ok") is False
    assert payload.get("error") == "target_not_verified"


def test_llm_vlm_mutual_exclusion_and_idle_unload(tmp_path):
    from core.vision.engine import LocalVisionProvider

    fake_mgr = MagicMock()
    fake_mgr.resource_policy.return_value = {"allow_inference": True, "n_threads": 2, "max_tokens": 128}
    fake_mgr.is_in_flight.return_value = True

    vlm = LocalVisionProvider(models_dir=tmp_path, manager=fake_mgr, idle_unload_s=15.0)
    with pytest.raises(RuntimeError, match="still running"):
        vlm.prepare_exclusive_load()
    fake_mgr.unload.assert_called_once()

    # Idle unload releases resident weights
    fake_llm = MagicMock()
    vlm._llm = fake_llm
    vlm._loaded_name = "test-vlm.gguf"
    vlm._last_used_ts = 100.0
    assert vlm.unload_if_idle(now=110.0) is False
    assert vlm.unload_if_idle(now=120.0) is True
    assert vlm._llm is None
    fake_llm.close.assert_called_once()

    # Thermal restriction blocks prepare_exclusive_load
    fake_mgr.is_in_flight.return_value = False
    fake_mgr.resource_policy.return_value = {"allow_inference": False, "reason": "Thermal critical"}
    with pytest.raises(RuntimeError, match="Thermal critical"):
        vlm.prepare_exclusive_load()


def test_voice_temp_cleanup_preserves_legacy_pattern(tmp_path, monkeypatch):
    import api.http_server as http_server
    from agents.listener_agent import ListenerAgent

    monkeypatch.setattr(http_server, "LOGS_DIR", tmp_path)
    legacy = tmp_path / "temp_voice_legacy123.webm"
    legacy.write_bytes(b"legacy")
    new_tmp = tmp_path / f"{http_server.VOICE_TEMP_PREFIX}abc.webm"
    new_tmp.write_bytes(b"new")

    removed = http_server.cleanup_stale_voice_temp_files()
    assert removed == 1
    assert not new_tmp.exists()
    assert legacy.exists()

    # ListenerAgent deletes owned temp + normalized wav even on transcription failure
    owned = tmp_path / f"{http_server.VOICE_TEMP_PREFIX}fail.webm"
    owned_wav = tmp_path / f"{http_server.VOICE_TEMP_PREFIX}fail.webm.normalized.wav"
    owned.write_bytes(b"audio")
    owned_wav.write_bytes(b"wav")

    fake_bus = MagicMock()
    listener = object.__new__(ListenerAgent)
    listener.bus = fake_bus
    listener.stt = MagicMock()
    listener.stt.transcribe.side_effect = RuntimeError("stt boom")
    listener.is_processing = False
    listener.current_request_id = None
    listener.last_audio_time = 0.0

    listener.handle_audio({
        "path": str(owned),
        "request_id": "r1",
        "context": {"purpose": "archival"},
        "cleanup_after": True,
    })
    assert not owned.exists()
    assert not owned_wav.exists()


def test_no_groq_runtime_instantiation_and_health_local_only():
    from fastapi.testclient import TestClient
    import api.http_server as http_server
    from core.llm_orchestrator import LLMOrchestrator

    orch = LLMOrchestrator()
    assert not hasattr(orch, "groq")
    assert all(p["name"] != "groq" for p in orch.list_providers())

    os.environ["MAX_ACCESS_TOKEN"] = "phase1-health-token"
    client = TestClient(http_server.app)
    resp = client.get("/health", headers={"Authorization": "Bearer phase1-health-token"})
    assert resp.status_code == 200
    models = resp.json()["models"]
    assert "groq" not in models
    assert models.get("local_only") is True


def test_camera_qa_uses_shared_orchestrator_generate(monkeypatch):
    from fastapi.testclient import TestClient
    import api.http_server as http_server
    import core.vision.engine as vision_engine

    called = {"count": 0, "prompt": None}

    class FakeOrch:
        async def generate(self, prompt: str, timeout_s: float = 15.0, session_id=None):
            called["count"] += 1
            called["prompt"] = prompt
            assert isinstance(prompt, str)
            return "It appears to be a wooden desk with a laptop."

    monkeypatch.setattr(http_server, "_get_shared_llm_orchestrator", lambda: FakeOrch())
    monkeypatch.setattr(vision_engine, "analyze_camera_frame", lambda _b: {
        "ok": True,
        "summary": "Detected laptop.",
        "labels": [{"label": "laptop", "confidence": 0.9}],
        "top_labels": ["laptop"],
        "face_count": 0,
        "person_count": 0,
        "hand_count": 0,
        "barcodes": [],
        "ocr_text": "",
        "engine": "apple_vision_local",
    })
    monkeypatch.setattr(vision_engine.local_vision_provider, "status", lambda: {"available": False, "loaded": False})

    import core.vision.engine as vision_engine
    os.environ["MAX_ACCESS_TOKEN"] = "phase1-cam-token"
    client = TestClient(http_server.app)
    try:
        resp = client.post(
            "/vision/camera/analyze",
            headers={"Authorization": "Bearer phase1-cam-token"},
            files={"image": ("frame.jpg", b"\xff\xd8\xff\xe0" + b"0" * 32, "image/jpeg")},
            data={"question": "What kind of desk is the laptop on?", "session_id": "s-qa-1"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        assert body["engine"] == "apple_vision+local_llm"
        assert "wooden desk" in body["answer"]
        assert called["count"] == 1
        assert body["request_id"].startswith("cam_")
    finally:
        vision_engine.visual_session_memory.clear_all()
        vision_engine.camera_ownership.force_release()


def test_safe_eval_arithmetic_and_productivity_permission_gate():
    from modules.system_skill import safe_eval_arithmetic
    from modules.productivity_skill import ProductivitySkill

    assert safe_eval_arithmetic("2 + 3 * (4 - 1)") == 11
    assert safe_eval_arithmetic("-5 + 10 / 2") == 0.0

    for bad in (
        "__import__('os').system('id')",
        "open('/etc/passwd')",
        "(1).__class__",
        "2 ** 10000",
        "x + 1",
    ):
        with pytest.raises(ValueError):
            safe_eval_arithmetic(bad)

    skill = ProductivitySkill()
    res_trash = asyncio.run(skill.handle("system_action", {"action": "empty trash"}, {}))
    assert "confirmation" in res_trash.lower()
    res_lock = asyncio.run(skill.handle("system_action", {"action": "lock screen"}, {}))
    assert "confirmation" in res_lock.lower()
