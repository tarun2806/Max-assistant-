"""Milestone 0 security and architecture stabilization regression tests."""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def test_command_agent_send_message_requires_confirmation():
    from agents.command_agent import CommandAgent

    bus = MagicMock()
    agent = CommandAgent(bus)

    with patch("agents.command_agent.subprocess.run") as mock_run, \
         patch("core.platform.macos.MacOSAdapter.open_application") as mock_open:
        agent.handle_send_message({
            "contact": "Alice",
            "app_name": "WhatsApp",
            "message": "hello there",
            "auto_send": True,
            "request_id": "m0-send-1",
        })
        mock_run.assert_not_called()
        mock_open.assert_not_called()

    emitted = [c for c in bus.emit.call_args_list if c[0][0] == "AGENT_RESPONSE_COMPLETE"]
    assert emitted, "Expected AGENT_RESPONSE_COMPLETE response"
    payload = emitted[-1][0][1]
    assert payload.get("error") == "confirmation_required"
    assert payload.get("confirmation_token")


def test_command_agent_send_message_type_only_requires_confirmation():
    from agents.command_agent import CommandAgent

    bus = MagicMock()
    agent = CommandAgent(bus)

    with patch("agents.command_agent.subprocess.run") as mock_run:
        agent.handle_send_message({
            "contact": "Bob",
            "app_name": "WhatsApp",
            "message": "follow up text",
            "type_only": True,
            "auto_send": True,
            "request_id": "m0-send-2",
        })
        mock_run.assert_not_called()

    payload = bus.emit.call_args_list[-1][0][1]
    assert payload.get("error") == "confirmation_required"
    assert payload.get("confirmation_token")


def test_command_agent_screenshot_checks_permission_manager():
    from agents.command_agent import CommandAgent
    from core.permissions import PermissionCheckResult, PermissionDecision

    bus = MagicMock()
    agent = CommandAgent(bus)
    denied = PermissionCheckResult(
        decision=PermissionDecision.DENY,
        reason="denied by test",
        audit_id="audit001",
    )
    with patch("core.permissions.permission_manager.check", return_value=denied) as mock_check, \
         patch.object(agent, "_take_screenshot") as mock_snap:
        agent.handle_screenshot({"request_id": "m0-shot-1"})
        mock_check.assert_called_once()
        mock_snap.assert_not_called()

    payload = bus.emit.call_args_list[-1][0][1]
    assert payload.get("error") == "permission_denied"


def test_gui_orchestrator_smart_search_and_save_note_require_confirmation():
    import agents.gui_orchestrator as gui_mod

    fake_pyautogui = MagicMock()
    with patch.object(gui_mod, "pyautogui", fake_pyautogui):
        bus = MagicMock()
        orch = gui_mod.GUIOrchestrator(bus)

        orch.handle_smart_search({"query": "secrets", "app": "Finder", "request_id": "m0-gui-1"})
        assert bus.emit.call_args_list[-1][0][1].get("error") == "confirmation_required"
        assert bus.emit.call_args_list[-1][0][1].get("confirmation_token")
        fake_pyautogui.click.assert_not_called()
        fake_pyautogui.write.assert_not_called()

        orch.handle_save_note({"content": "private note", "request_id": "m0-gui-2"})
        assert bus.emit.call_args_list[-1][0][1].get("error") == "confirmation_required"
        assert bus.emit.call_args_list[-1][0][1].get("confirmation_token")
        fake_pyautogui.hotkey.assert_not_called()
        fake_pyautogui.write.assert_not_called()


def test_tasks_list_omitting_session_id_does_not_leak_other_sessions(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import api.http_server as http_server
    from core.tasks.engine import AutonomousTaskEngine
    from core.tasks.models import ToolSpec
    from core.tasks.registry import ToolRegistry
    from core.tasks.store import TaskStore
    from core.permissions import PermissionManager, RiskLevel

    reg = ToolRegistry()
    reg.register(
        ToolSpec(
            tool_id="demo.ok",
            description="ok",
            input_schema={},
            output_schema={},
            risk_level=RiskLevel.READ_ONLY,
            handler=lambda params: {"ok": True, "data": {}},
        )
    )
    engine = AutonomousTaskEngine(registry=reg, store=TaskStore(db_path=tmp_path / "tasks.db"), perm_mgr=PermissionManager())
    engine.plan_request("private task", session_id="sess-private", explicit_steps=[{"step_id": "s1", "tool_id": "demo.ok", "params": {}}])
    engine.plan_request("default task", session_id="", explicit_steps=[{"step_id": "s1", "tool_id": "demo.ok", "params": {}}])

    token = "m0-tasks-test-token"
    monkeypatch.setenv("MAX_ACCESS_TOKEN", token)
    monkeypatch.setattr(http_server, "settings", MagicMock(access_token=token))
    monkeypatch.setattr("core.tasks.get_task_engine", lambda: engine)
    client = TestClient(http_server.app)
    headers = {"Authorization": f"Bearer {token}"}

    resp = client.get("/tasks", headers=headers)
    assert resp.status_code == 200
    sessions = {t["session_id"] for t in resp.json()["tasks"]}
    assert "sess-private" not in sessions


def test_vision_server_never_auto_downloads_missing_weights(monkeypatch):
    from mcp_servers.vision.vision_server import VisionServer

    server = VisionServer()
    with patch("mcp_servers.vision.vision_server.requests.get") as mock_get, \
         patch("mcp_servers.vision.vision_server.os.path.exists", return_value=False):
        server._initialize_neural_engine()
        mock_get.assert_not_called()
        assert server.net is None


def test_location_utils_never_makes_outbound_http_request():
    from adapters.api import location_utils

    with patch("adapters.api.location_utils.requests.get") as mock_get:
        result = location_utils.get_current_location()
        mock_get.assert_not_called()
        assert result["display"] == "Location Offline"


def test_intent_router_deduplicates_request_id_and_never_uses_shared_default():
    import asyncio
    from core.intent_router import IntentRouter

    bus = MagicMock()
    router = IntentRouter(bus)

    # Duplicate request_id dropped
    asyncio.run(router._async_route({"text": "what time is it", "request_id": "dup-1", "session_id": "sess_1"}))
    first_count = bus.emit.call_count
    assert first_count >= 1
    asyncio.run(router._async_route({"text": "what time is it", "request_id": "dup-1", "session_id": "sess_1"}))
    assert bus.emit.call_count == first_count

    # Missing/invalid session_id never populates shared "__default__" messaging state
    bus.emit.reset_mock()
    asyncio.run(router._async_route({"text": "send message to Alice on WhatsApp", "request_id": "msg-no-sid"}))
    assert "__default__" not in router._pending_message_target
    assert "__default__" not in router._active_chat


def test_cognition_agent_deduplicates_request_id():
    from agents.cognition_agent import CognitionAgent

    bus = MagicMock()
    bus.loop = None
    agent = CognitionAgent(bus, llm_client=MagicMock())

    def _close_coro(coro, loop):
        coro.close()
        return MagicMock()

    with patch("agents.cognition_agent.asyncio.run_coroutine_threadsafe", side_effect=_close_coro) as mock_sched:
        fake_loop = MagicMock()
        fake_loop.is_running.return_value = True
        bus.loop = fake_loop
        agent._start_thinking_task({"text": "hello", "request_id": "cog-dup-1"}, is_background=True)
        agent._start_thinking_task({"text": "hello", "request_id": "cog-dup-1"}, is_background=True)
        assert mock_sched.call_count == 1



def test_file_skill_create_and_print_require_confirmation(tmp_path):
    from skills.file_skill import FileSkill

    bus = MagicMock()
    skill = FileSkill(bus)
    target = tmp_path / "note.txt"

    with patch("skills.file_skill.SecurityManager.validate_path", return_value=True), \
         patch("skills.file_skill.SecurityManager.execute_safe") as mock_exec:
        skill.handle_create({"path": str(target), "content": "hi", "request_id": "fs-1"})
        assert not target.exists()
        assert bus.emit.call_args_list[-1][0][1].get("error") == "confirmation_required"
        assert bus.emit.call_args_list[-1][0][1].get("confirmation_token")

        target.write_text("existing")
        skill.handle_print({"path": str(target), "request_id": "fs-2"})
        mock_exec.assert_not_called()
        assert bus.emit.call_args_list[-1][0][1].get("error") == "confirmation_required"
        assert bus.emit.call_args_list[-1][0][1].get("confirmation_token")


def test_browser_skill_checks_permission_manager():
    from skills.browser_skill import BrowserSkill
    from core.permissions import PermissionCheckResult, PermissionDecision

    bus = MagicMock()
    skill = BrowserSkill(bus)
    denied = PermissionCheckResult(
        decision=PermissionDecision.DENY,
        reason="blocked",
        audit_id="br001",
    )
    with patch("skills.browser_skill.permission_manager.check", return_value=denied), \
         patch("skills.browser_skill.webbrowser.open") as mock_open:
        skill.handle_open_url({"url": "https://example.com", "request_id": "br-1"})
        assert bus.emit.call_args_list[-1][0][1].get("error") == "permission_denied"
        skill.handle_search({"query": "python", "request_id": "br-2"})
        assert bus.emit.call_args_list[-1][0][1].get("error") == "permission_denied"
        mock_open.assert_not_called()


def test_knowledge_skill_blocks_outbound_lookup_in_local_only_mode():
    from types import SimpleNamespace
    from core.config import LLMMode
    from skills.knowledge_skill import KnowledgeSkill

    bus = MagicMock()
    skill = KnowledgeSkill(bus)

    with patch("skills.knowledge_skill.load_settings", return_value=SimpleNamespace(llm_mode=LLMMode.LOCAL_ONLY)), \
         patch("skills.knowledge_skill.wikipedia.summary") as mock_wiki:
        skill.handle({"query": "Python programming", "request_id": "kw-1"})
        mock_wiki.assert_not_called()
        payload = bus.emit.call_args_list[-1][0][1]
        assert payload.get("error") == "local_only_mode"
