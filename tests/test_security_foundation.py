import os
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from core.config import (
    ConfigError,
    DEFAULT_CORS_ORIGINS,
    LLMMode,
    MEMORY_DIR,
    SECURE_DIR,
    load_settings,
)
from core.security_manager import EncryptionManager, SecurityManager
from core.security_vault import SecureMemoryVault
from core.capabilities import capability_manager
from skills.code_lab_skill import CodeLabSkill
import api.http_server as http_server


TEST_TOKEN = "unit_test_secret_token_987654321"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("MAX_ACCESS_TOKEN", TEST_TOKEN)
    return TestClient(http_server.app)


@pytest.fixture
def auth_headers():
    return {"Authorization": f"Bearer {TEST_TOKEN}"}


# --- Configuration ---

def test_default_bind_host_is_loopback(monkeypatch):
    monkeypatch.delenv("MAX_HOST", raising=False)
    monkeypatch.setenv("MAX_ACCESS_TOKEN", TEST_TOKEN)
    settings = load_settings(load_dotenv_file=False)
    assert settings.host == "127.0.0.1"


def test_missing_access_token_raises_config_error(monkeypatch):
    monkeypatch.delenv("MAX_ACCESS_TOKEN", raising=False)
    settings = load_settings(load_dotenv_file=False)
    with pytest.raises(ConfigError):
        settings.validate(require_auth=True)


def test_wildcard_cors_rejected(monkeypatch):
    monkeypatch.setenv("MAX_CORS_ORIGINS", "*")
    monkeypatch.setenv("MAX_ACCESS_TOKEN", TEST_TOKEN)
    with pytest.raises(ConfigError):
        load_settings(load_dotenv_file=False)


def test_invalid_port_and_llm_mode_rejected(monkeypatch):
    monkeypatch.setenv("MAX_ACCESS_TOKEN", TEST_TOKEN)
    monkeypatch.setenv("PORT", "99999")
    with pytest.raises(ConfigError):
        load_settings(load_dotenv_file=False).validate(require_auth=True)

    monkeypatch.setenv("PORT", "8000")
    monkeypatch.setenv("MAX_LLM_MODE", "unsupported_mode")
    with pytest.raises(ConfigError):
        load_settings(load_dotenv_file=False)


def test_secret_values_excluded_from_safe_summary(monkeypatch):
    monkeypatch.setenv("MAX_ACCESS_TOKEN", TEST_TOKEN)
    monkeypatch.setenv("GROQ_API_KEY", "gsk_fake_test_key_value")
    monkeypatch.setenv("MAX_MEMORY_KEY", "fake_memory_key")
    settings = load_settings(load_dotenv_file=False)
    summary = str(settings.safe_summary())
    assert TEST_TOKEN not in summary
    assert "gsk_fake_test_key_value" not in summary
    assert "fake_memory_key" not in summary


# --- Authentication & Network Security ---

def test_status_endpoint_is_public_and_minimal(client):
    res = client.get("/status")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


@pytest.mark.parametrize("method,path", [
    ("GET", "/health"),
    ("GET", "/audit"),
    ("GET", "/introspection"),
    ("GET", "/debug/snapshot"),
    ("GET", "/system/stats"),
    ("POST", "/ws/ticket"),
    ("POST", "/input"),
    ("POST", "/vision"),
    ("POST", "/voice-input"),
])
def test_protected_routes_reject_missing_and_invalid_tokens(client, method, path):
    fn = client.get if method == "GET" else client.post
    missing = fn(path)
    assert missing.status_code in (401, 403)

    invalid = fn(path, headers={"Authorization": "Bearer wrong_token_value"})
    assert invalid.status_code == 403


def test_auth_fails_closed_when_token_unconfigured(monkeypatch):
    monkeypatch.delenv("MAX_ACCESS_TOKEN", raising=False)
    tc = TestClient(http_server.app)
    res = tc.get("/health", headers={"Authorization": "Bearer max_secure_v4_2026"})
    assert res.status_code == 503


def test_valid_token_allows_protected_routes_and_never_logs_secret(client, auth_headers, caplog):
    with caplog.at_level("DEBUG"):
        bad = client.get("/health", headers={"Authorization": "Bearer totally_wrong_secret"})
        assert bad.status_code == 403
        ok = client.get("/health", headers=auth_headers)
        assert ok.status_code == 200
    assert TEST_TOKEN not in caplog.text
    assert "totally_wrong_secret" not in caplog.text


def test_cors_allows_configured_local_origin_and_blocks_external(client):
    allowed = DEFAULT_CORS_ORIGINS[0]
    res_ok = client.options(
        "/status",
        headers={
            "Origin": allowed,
            "Access-Control-Request-Method": "GET",
        },
    )
    assert res_ok.headers.get("access-control-allow-origin") == allowed

    res_bad = client.options(
        "/status",
        headers={
            "Origin": "https://evil.example.com",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert res_bad.headers.get("access-control-allow-origin") is None
    assert res_bad.headers.get("access-control-allow-origin") != "*"


def test_ws_ticket_valid_single_use_and_expired(client, auth_headers, caplog):
    # Issue valid ticket
    res = client.post("/ws/ticket", headers=auth_headers)
    assert res.status_code == 200
    ticket = res.json()["ticket"]
    assert ticket

    with caplog.at_level("DEBUG"):
        # First connection with valid ticket succeeds
        with client.websocket_connect(f"/ws?ticket={ticket}") as ws:
            msg = ws.receive_json()
            assert msg["type"] == "SYSTEM_STATE"

        # Reuse of same ticket is rejected
        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect(f"/ws?ticket={ticket}") as ws:
                ws.receive_text()
        assert exc.value.code == 4003

        # Missing ticket rejected
        with pytest.raises(WebSocketDisconnect) as exc2:
            with client.websocket_connect("/ws") as ws:
                ws.receive_text()
        assert exc2.value.code == 4003

    assert ticket not in caplog.text

    # Expired ticket rejected
    store = http_server.WebSocketTicketStore(ttl_s=0.05)
    exp_ticket, _ = store.issue()
    time.sleep(0.08)
    assert store.consume(exp_ticket) is False


def test_ws_reusable_bearer_token_in_query_rejected(client):
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(f"/ws?token={TEST_TOKEN}") as ws:
            ws.receive_text()
    assert exc.value.code == 4003


def test_voice_upload_rejects_oversized_file(client, auth_headers):
    oversized = b"x" * (http_server.MAX_VOICE_UPLOAD_BYTES + 1)
    res = client.post(
        "/voice-input",
        headers=auth_headers,
        files={"file": ("big.webm", oversized, "audio/webm")},
    )
    assert res.status_code == 413


# --- Filesystem Security ---

def test_path_validation_roots_traversal_prefix_and_symlinks(tmp_path, monkeypatch):
    allowed_dir = tmp_path / "allowed"
    sibling_dir = tmp_path / "allowed_evil"
    outside_dir = tmp_path / "outside"
    allowed_dir.mkdir()
    sibling_dir.mkdir()
    outside_dir.mkdir()

    secret_file = outside_dir / "secret.txt"
    secret_file.write_text("top-secret")

    escape_link = allowed_dir / "link_to_secret.txt"
    escape_link.symlink_to(secret_file)

    monkeypatch.setattr(SecurityManager, "ALLOWED_WRITE_ROOTS", [allowed_dir.resolve()])
    monkeypatch.setattr(SecurityManager, "ALLOWED_READ_ROOTS", [allowed_dir.resolve()])

    # Normal permitted existing and nonexistent destination
    assert SecurityManager.validate_path(str(allowed_dir / "notes.txt"), "write") is True
    assert SecurityManager.validate_path(str(allowed_dir / "nested" / "new.txt"), "write") is True

    # Traversal outside root
    assert SecurityManager.validate_path(str(allowed_dir / ".." / "outside" / "secret.txt"), "read") is False

    # Absolute path outside root
    assert SecurityManager.validate_path(str(secret_file), "read") is False

    # Prefix-confusion sibling directory
    assert SecurityManager.validate_path(str(sibling_dir / "evil.txt"), "write") is False

    # Symlink escape
    assert SecurityManager.validate_path(str(escape_link), "read") is False
    assert SecurityManager.validate_path(str(escape_link), "write") is False

    # Null-byte path
    assert SecurityManager.validate_path(str(allowed_dir / "a\x00b.txt"), "write") is False

    # Pair validation
    assert SecurityManager.validate_path_pair(str(allowed_dir / "a.txt"), str(allowed_dir / "b.txt")) is True
    assert SecurityManager.validate_path_pair(str(escape_link), str(allowed_dir / "b.txt")) is False
    assert SecurityManager.validate_path_pair(str(allowed_dir / "a.txt"), str(sibling_dir / "b.txt")) is False


# --- Dangerous Execution Containment ---

def test_codelab_disabled_by_default_and_direct_call_rejected(monkeypatch):
    monkeypatch.delenv("MAX_ENABLE_CODE_LAB", raising=False)
    capability_manager.registry.pop("execute_python_script", None)

    mock_bus = MagicMock()
    skill = CodeLabSkill(mock_bus)

    assert skill.enabled is False
    mock_bus.subscribe.assert_not_called()
    assert capability_manager.get("execute_python_script") is None

    skill.handle_execution({
        "script_content": "raise AssertionError('should never execute')",
        "script_name": "../escape.py",
        "request_id": "req_1",
    })
    mock_bus.emit.assert_called_once()
    event_name, payload = mock_bus.emit.call_args[0]
    assert event_name == "AGENT_RESPONSE_COMPLETE"
    assert payload.get("error") == "code_lab_disabled"


@pytest.mark.parametrize("bad_cmd", [
    "ls -la",
    ["sh", "-c", "echo pwned"],
    ["bash", "-c", "id"],
    ["python3", "-c", "print(1)"],
    ["osascript", "-e", "return 1"],
    ["curl", "http://example.com"],
    ["rm", "-rf", "/"],
    ["/usr/bin/env", "id"],
    [],
])
def test_validate_command_rejects_strings_and_forbidden_binaries(bad_cmd):
    assert SecurityManager.validate_command(bad_cmd) is False
    with pytest.raises(PermissionError):
        SecurityManager.execute_safe(bad_cmd)


# --- Anchored Project Paths ---

def test_anchored_security_paths_independent_of_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert Path(EncryptionManager.KEY_DIR).resolve() == SECURE_DIR.resolve()
    vault = SecureMemoryVault()
    assert Path(vault.key_path).resolve() == (MEMORY_DIR / ".vault_key").resolve()


# --- Phase 1C Verification Tests ---

def test_permission_token_bound_to_exact_action_and_target():
    from core.permissions import PermissionAction, PermissionDecision, PermissionManager, RiskLevel

    pm = PermissionManager(confirmation_ttl_s=30.0)
    action_safari = PermissionAction(
        tool_id="command", action="close_app", risk_level=RiskLevel.HIGH, target="Safari"
    )
    action_finder = PermissionAction(
        tool_id="command", action="close_app", risk_level=RiskLevel.HIGH, target="Finder"
    )
    action_other = PermissionAction(
        tool_id="command", action="restart_app", risk_level=RiskLevel.HIGH, target="Safari"
    )

    prompt = pm.check(action_safari)
    assert prompt.decision == PermissionDecision.REQUIRE_CONFIRMATION
    token = prompt.confirmation_token

    # Wrong target rejected
    assert pm.check(action_finder, confirmation_token=token).decision == PermissionDecision.REQUIRE_CONFIRMATION
    # Wrong action rejected
    assert pm.check(action_other, confirmation_token=token).decision == PermissionDecision.REQUIRE_CONFIRMATION
    # Manipulated token rejected
    assert pm.check(action_safari, confirmation_token=token + "x").decision == PermissionDecision.REQUIRE_CONFIRMATION
    # Exact match allowed once
    assert pm.check(action_safari, confirmation_token=token).decision == PermissionDecision.ALLOW
    # Reused token rejected
    assert pm.check(action_safari, confirmation_token=token).decision == PermissionDecision.REQUIRE_CONFIRMATION


def test_permission_token_expiry():
    from core.permissions import PermissionAction, PermissionDecision, PermissionManager, RiskLevel

    pm = PermissionManager(confirmation_ttl_s=0.05)
    action = PermissionAction(tool_id="command", action="close_app", risk_level=RiskLevel.HIGH, target="Safari")
    token = pm.check(action).confirmation_token
    time.sleep(0.08)
    assert pm.check(action, confirmation_token=token).decision == PermissionDecision.REQUIRE_CONFIRMATION


def test_ws_ticket_concurrent_consumption_allows_exactly_one():
    import concurrent.futures

    store = http_server.WebSocketTicketStore(ttl_s=30.0)
    ticket, _ = store.issue()

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(lambda _: store.consume(ticket), range(10)))

    assert results.count(True) == 1
    assert results.count(False) == 9


def test_codelab_even_when_enabled_stays_disabled():
    capability_manager.registry.pop("execute_python_script", None)
    mock_bus = MagicMock()
    skill = CodeLabSkill(mock_bus, enabled=True)
    assert skill.enabled is False
    mock_bus.subscribe.assert_not_called()
    assert capability_manager.get("execute_python_script") is None
    skill.handle_execution({
        "script_content": "raise AssertionError('must not run')",
        "script_name": "test_confirm.py",
        "request_id": "req_confirm",
    })
    event_name, payload = mock_bus.emit.call_args[0]
    assert event_name == "AGENT_RESPONSE_COMPLETE"
    assert payload.get("error") == "code_lab_disabled"


def test_command_close_reflex_requires_target_bound_confirmation(monkeypatch):
    from agents.command_agent import CommandAgent

    mock_bus = MagicMock()
    agent = CommandAgent(mock_bus)
    called = []
    monkeypatch.setattr(SecurityManager, "execute_safe", lambda args, **kw: called.append(args))

    # Without confirmation -> blocked
    agent.handle_close_reflex({"match_groups": ["close Safari", "Safari"], "request_id": "r1"})
    assert called == []
    _, first_payload = mock_bus.emit.call_args[0]
    assert first_payload["error"] == "confirmation_required"
    token = first_payload["confirmation_token"]

    # Cross-target token (Safari token used for Finder) -> blocked
    agent.handle_close_reflex({
        "match_groups": ["close Finder", "Finder"],
        "request_id": "r2",
        "confirmation_token": token,
    })
    assert called == []

    # Matching target token -> allowed
    agent.handle_close_reflex({
        "match_groups": ["close Safari", "Safari"],
        "request_id": "r3",
        "confirmation_token": token,
    })
    assert called == [["pkill", "-i", "Safari"]]


@pytest.mark.parametrize("bad_url", [
    "file:///etc/passwd",
    "javascript:alert(1)",
    "data:text/html,hi",
    "ftp://example.com/file",
])
def test_browser_skill_rejects_unsafe_url_schemes(bad_url, monkeypatch):
    import webbrowser
    from skills.browser_skill import BrowserSkill

    opened = []
    monkeypatch.setattr(webbrowser, "open", lambda u: opened.append(u))
    mock_bus = MagicMock()
    skill = BrowserSkill(mock_bus)
    skill.handle_open_url({"url": bad_url, "request_id": "u1"})
    assert opened == []
    _, payload = mock_bus.emit.call_args[0]
    assert payload.get("error") == "invalid_url_scheme"


# --- Phase 1D GUI Permission, SSRF, and TTS Lifecycle Tests ---

def test_gui_skill_click_and_type_require_bound_confirmation(monkeypatch):
    import pyautogui
    from skills.gui_skill import GUISkill

    clicked = []
    typed = []
    monkeypatch.setattr(pyautogui, "click", lambda **kw: clicked.append(kw))
    monkeypatch.setattr(pyautogui, "write", lambda text, **kw: typed.append(text))

    mock_bus = MagicMock()
    skill = GUISkill(mock_bus)

    # Unconfirmed click rejected
    skill.handle_click({"x": 100, "y": 200, "clicks": 1, "request_id": "c1"})
    assert clicked == []
    token = mock_bus.emit.call_args[0][1]["confirmation_token"]

    # Wrong coordinates rejected
    skill.handle_click({"x": 101, "y": 200, "clicks": 1, "request_id": "c2", "confirmation_token": token})
    assert clicked == []

    # Exact coordinates allowed once
    skill.handle_click({"x": 100, "y": 200, "clicks": 1, "request_id": "c3", "confirmation_token": token})
    assert len(clicked) == 1

    # Unconfirmed type rejected
    skill.handle_type({"text": "hello", "request_id": "t1"})
    assert typed == []
    t_token = mock_bus.emit.call_args[0][1]["confirmation_token"]

    # Different text rejected
    skill.handle_type({"text": "hello!", "request_id": "t2", "confirmation_token": t_token})
    assert typed == []

    # Exact text allowed once
    skill.handle_type({"text": "hello", "request_id": "t3", "confirmation_token": t_token})
    assert typed == ["hello"]


def test_gui_orchestrator_send_message_and_click_require_confirmation(monkeypatch):
    import pyautogui
    from agents.gui_orchestrator import GUIOrchestrator

    monkeypatch.setattr(pyautogui, "click", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should not click")))
    monkeypatch.setattr(pyautogui, "write", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should not type")))

    mock_bus = MagicMock()
    orch = GUIOrchestrator(mock_bus)

    orch.handle_find_and_click({"text": "Delete", "request_id": "fc1"})
    assert mock_bus.emit.call_args[0][1].get("error") == "confirmation_required"

    orch.handle_send_message({
        "app": "Messages",
        "recipient": "Alice",
        "message": "secret",
        "request_id": "sm1",
    })
    assert mock_bus.emit.call_args[0][1].get("error") == "confirmation_required"


@pytest.mark.parametrize("bad_url", [
    "http://localhost:8000/health",
    "http://127.0.0.1:8000/status",
    "http://[::1]:8000/",
    "http://[::ffff:127.0.0.1]/",
    "http://10.0.0.1/admin",
    "http://192.168.1.1/",
    "http://169.254.169.254/latest/meta-data/",
    "http://metadata.google.internal/",
    "http://sub.localhost/test",
    "file:///etc/passwd",
    "ftp://example.com/",
])
def test_scraper_ssrf_blocks_forbidden_urls(bad_url):
    from skills.scraper_skill import UnsafeURLError, validate_public_url

    with pytest.raises(UnsafeURLError):
        validate_public_url(bad_url)


def test_scraper_ssrf_blocks_dns_to_private_and_disables_outbound_fetch(monkeypatch):
    import socket
    import requests
    from skills.scraper_skill import ScraperSkill, UnsafeURLError, fetch_public_url, validate_public_url

    # DNS resolves to private IP
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.1.2.3", port))],
    )
    with pytest.raises(UnsafeURLError):
        validate_public_url("https://rebind.example.com")

    # Public URLs go strictly through pinned_http_get, never unpinned requests.get
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))],
    )
    called = []
    pinned_calls = []
    monkeypatch.setattr(requests, "get", lambda *a, **kw: called.append(a))
    monkeypatch.setattr(
        "skills.scraper_skill.pinned_http_get",
        lambda url, **kw: (pinned_calls.append(url) or (url, b"<html><body>Pinned OK</body></html>")),
    )

    final_url, html = fetch_public_url("https://example.com/page", headers={})
    assert final_url == "https://example.com/page"
    assert "Pinned OK" in html
    assert called == []
    assert pinned_calls == ["https://example.com/page"]

    # ScraperSkill event path also uses pinned_http_get exclusively
    mock_bus = MagicMock()
    skill = ScraperSkill(mock_bus)
    skill.handle_scrape({"url": "https://example.com/page", "request_id": "s1"})
    assert called == []
    _, payload = mock_bus.emit.call_args[0]
    assert "Pinned OK" in payload.get("text", "")


def test_tts_agent_stops_only_owned_process_without_killall(monkeypatch):
    import subprocess
    from agents.tts_agent import TTSAgent

    events = []
    calls = []

    class FakeProc:
        def __init__(self, timeout_on_wait=False):
            self.terminated = False
            self.killed = False
            self.timeout_on_wait = timeout_on_wait
            self._done = False

        def poll(self):
            return 0 if self._done else None

        def terminate(self):
            self.terminated = True

        def kill(self):
            self.killed = True
            self._done = True

        def wait(self, timeout=None):
            if self.timeout_on_wait and not self.killed:
                raise subprocess.TimeoutExpired(cmd="say", timeout=timeout or 1.0)
            self._done = True
            return 0

    proc = FakeProc(timeout_on_wait=True)

    def fake_popen(cmd):
        calls.append(("popen", cmd))
        return proc

    def fake_run(cmd, **kw):
        calls.append(("run", cmd))
        raise AssertionError("killall must never be called")

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    monkeypatch.setattr(subprocess, "run", fake_run)

    mock_bus = MagicMock()
    mock_bus.emit.side_effect = lambda name, payload=None: events.append((name, payload))
    mock_bus.executor.submit = lambda fn, *a: None  # Prevent background thread race in unit test

    agent = TTSAgent(mock_bus, terminate_timeout_s=0.05)
    agent.handle_speak({"text": "-v malicious", "request_id": "tts_1"})
    assert calls == [("popen", ["say", "-v", "Samantha", "--", "-v malicious"])]

    agent.handle_interrupt({})
    assert proc.terminated is True
    assert proc.killed is True
    assert agent.current_process is None

    # Interrupt with no active process is a no-op (no TTS_END spam)
    events.clear()
    agent.handle_interrupt({})
    assert events == []


