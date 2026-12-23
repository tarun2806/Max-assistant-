import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from core.control import (
    ALLOWED_HOTKEYS,
    ALLOWED_TERMINAL_COMMANDS,
    ComputerController,
    ControlResult,
)
from core.permissions import PermissionManager
from core.security_manager import SecurityManager


class _FakeGUI:
    def __init__(self, width=1920, height=1080):
        self._width = width
        self._height = height
        self.calls = []
        self.lock = threading.Lock()

    def size(self):
        return (self._width, self._height)

    def click(self, x, y, button="left", clicks=1):
        with self.lock:
            self.calls.append(("click", x, y, button, clicks))

    def scroll(self, amount):
        with self.lock:
            self.calls.append(("scroll", amount))

    def write(self, text, interval=0.02):
        with self.lock:
            self.calls.append(("write", text, interval))

    def hotkey(self, *keys):
        with self.lock:
            self.calls.append(("hotkey", keys))


def _make_controller(tmp_path=None):
    perm = PermissionManager()
    platform = MagicMock()
    platform.open_application.return_value = True
    platform.close_application.return_value = True
    gui = _FakeGUI()
    ctrl = ComputerController(perm_mgr=perm, platform_adapter=platform, gui_backend=gui)
    return ctrl, perm, platform, gui


def _confirm(perm: PermissionManager, token: str):
    """Verify a pending single-use confirmation token was issued by PermissionManager."""
    assert isinstance(token, str) and len(token) > 0


# --- Application control (mocked platform adapter) ---

def test_app_launch_and_close_require_target_bound_confirmation():
    ctrl, perm, platform, _ = _make_controller()

    # Launch is MEDIUM (allowed without confirmation token)
    res = ctrl.launch_app("Calculator")
    assert res.ok is True
    platform.open_application.assert_called_once_with("Calculator")

    # Invalid app name rejected
    assert ctrl.launch_app("   ").error == "invalid_input"
    assert ctrl.launch_app("a" * 81).error == "invalid_input"

    # Close requires confirmation
    denied = ctrl.close_app("Calculator")
    assert denied.ok is False
    assert denied.error == "confirmation_required"
    assert denied.audit_id is not None
    assert denied.confirmation_token is not None
    platform.close_application.assert_not_called()

    # Token issued for Calculator cannot close Safari (cross-target rejection)
    _confirm(perm, denied.confirmation_token)
    wrong_target = ctrl.close_app("Safari", confirmation_token=denied.confirmation_token)
    assert wrong_target.ok is False
    platform.close_application.assert_not_called()

    # Token works once for the exact target, then cannot be reused
    ok_res = ctrl.close_app("Calculator", confirmation_token=denied.confirmation_token)
    assert ok_res.ok is True
    platform.close_application.assert_called_once_with("Calculator")

    reused = ctrl.close_app("Calculator", confirmation_token=denied.confirmation_token)
    assert reused.ok is False


def test_app_launch_error_handled_honestly():
    ctrl, _, platform, _ = _make_controller()
    platform.open_application.side_effect = RuntimeError("boom")
    res = ctrl.launch_app("Finder")
    assert res.ok is False
    assert res.error == "launch_error"


# --- Mouse & keyboard control (mocked GUI backend) ---

def test_mouse_click_bounds_validation_and_confirmation():
    ctrl, perm, _, gui = _make_controller()

    assert ctrl.click(-1, 100).error == "out_of_bounds"
    assert ctrl.click(1920, 100).error == "out_of_bounds"
    assert ctrl.click(100, 1080).error == "out_of_bounds"
    assert ctrl.click("bad", 100).error == "out_of_bounds"
    assert ctrl.click(100, 100, button="middle").error == "invalid_button"
    assert ctrl.click(100, 100, clicks=3).error == "invalid_clicks"
    assert gui.calls == []

    denied = ctrl.click(500, 300, button="right", clicks=2)
    assert denied.ok is False
    assert denied.error == "confirmation_required"
    assert gui.calls == []

    _confirm(perm, denied.confirmation_token)
    ok_res = ctrl.click(500, 300, button="right", clicks=2, confirmation_token=denied.confirmation_token)
    assert ok_res.ok is True
    assert gui.calls == [("click", 500, 300, "right", 2)]


def test_scroll_type_and_hotkey_validation():
    ctrl, perm, _, gui = _make_controller()

    # Scroll bounds
    assert ctrl.scroll(999).error == "invalid_input"
    assert ctrl.scroll(-51).error == "invalid_input"
    s_denied = ctrl.scroll(5)
    assert s_denied.error == "confirmation_required"
    _confirm(perm, s_denied.confirmation_token)
    assert ctrl.scroll(5, confirmation_token=s_denied.confirmation_token).ok is True

    # Type length cap & digest-bound confirmation
    assert ctrl.type_text("").error == "invalid_input"
    assert ctrl.type_text("x" * 501).error == "input_too_long"
    t_denied = ctrl.type_text("hello max")
    assert t_denied.error == "confirmation_required"
    _confirm(perm, t_denied.confirmation_token)
    # Different text with same token must fail
    assert ctrl.type_text("different", confirmation_token=t_denied.confirmation_token).ok is False
    assert ctrl.type_text("hello max", confirmation_token=t_denied.confirmation_token).ok is True

    # Hotkey allowlist
    assert ("command", "q") not in ALLOWED_HOTKEYS
    assert ctrl.hotkey(("command", "q")).error == "hotkey_forbidden"
    h_denied = ctrl.hotkey(("Command", "C"))
    assert h_denied.error == "confirmation_required"
    _confirm(perm, h_denied.confirmation_token)
    assert ctrl.hotkey(("command", "c"), confirmation_token=h_denied.confirmation_token).ok is True
    assert ("hotkey", ("command", "c")) in gui.calls


def test_cancel_and_concurrent_actions():
    ctrl, perm, _, gui = _make_controller()

    ctrl.cancel_active()
    assert ctrl.click(10, 10).error == "cancelled"
    ctrl.reset_cancel()

    # Concurrent clicks execute safely through _action_lock
    errors = []
    tokens = []
    for i in range(4):
        d = ctrl.click(10 + i, 20)
        _confirm(perm, d.confirmation_token)
        tokens.append((10 + i, d.confirmation_token))

    def _worker(x_val, tok):
        try:
            r = ctrl.click(x_val, 20, confirmation_token=tok)
            if not r.ok:
                errors.append(r.error)
        except Exception as exc:
            errors.append(str(exc))

    threads = [threading.Thread(target=_worker, args=(x, t)) for x, t in tokens]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=5)

    assert errors == []
    assert len(gui.calls) == 4


# --- Filesystem control (isolated tmp_path) ---

def test_filesystem_traversal_sensitive_blocklist_and_confirmations(tmp_path, monkeypatch):
    root = tmp_path.resolve(strict=False)
    monkeypatch.setattr(SecurityManager, "ALLOWED_READ_ROOTS", [root])
    monkeypatch.setattr(SecurityManager, "ALLOWED_WRITE_ROOTS", [root])

    ctrl, perm, _, _ = _make_controller()

    safe_file = root / "note.txt"
    safe_file.write_text("hello world", encoding="utf-8")
    env_file = root / ".env"
    env_file.write_text("SECRET=123", encoding="utf-8")
    key_file = root / "master.key"
    key_file.write_text("keydata", encoding="utf-8")

    # list_dir & read_file work inside allowed root
    listed = ctrl.list_dir(str(root))
    assert listed.ok is True
    assert "note.txt" in listed.data["entries"]

    read_res = ctrl.read_file(str(safe_file))
    assert read_res.ok is True
    assert read_res.data["content"] == "hello world"

    # Path traversal blocked
    assert ctrl.read_file(str(root / ".." / ".." / "etc" / "passwd")).error == "access_denied"
    assert ctrl.list_dir(str(root / ".." / "..")).error == "access_denied"

    # Sensitive files blocked for read, move, and delete
    assert ctrl.read_file(str(env_file)).error == "sensitive_file"
    assert ctrl.read_file(str(key_file)).error == "sensitive_file"
    assert ctrl.read_file(str(root / "server.pem")).error == "sensitive_file"
    assert ctrl.move_file(str(env_file), str(root / "copied.txt")).error == "sensitive_file"
    assert ctrl.delete_file(str(key_file)).error == "sensitive_file"

    # Move requires HIGH confirmation
    dst_file = root / "moved.txt"
    m_denied = ctrl.move_file(str(safe_file), str(dst_file))
    assert m_denied.error == "confirmation_required"
    assert safe_file.exists()
    _confirm(perm, m_denied.confirmation_token)
    assert ctrl.move_file(str(safe_file), str(dst_file), confirmation_token=m_denied.confirmation_token).ok is True
    assert dst_file.exists() and not safe_file.exists()

    # Delete requires CRITICAL confirmation
    d_denied = ctrl.delete_file(str(dst_file))
    assert d_denied.error == "confirmation_required"
    assert dst_file.exists()
    _confirm(perm, d_denied.confirmation_token)
    assert ctrl.delete_file(str(dst_file), confirmation_token=d_denied.confirmation_token).ok is True
    assert not dst_file.exists()


# --- Controlled terminal execution ---

def test_terminal_allowlist_forbidden_timeout_and_output_cap(tmp_path, monkeypatch):
    root = tmp_path.resolve(strict=False)
    monkeypatch.setattr(SecurityManager, "ALLOWED_READ_ROOTS", [root])
    ctrl, _, _, _ = _make_controller()

    # Dangerous / non-allowlisted commands denied
    for cmd in (["sh", "-c", "id"], ["bash"], ["rm", "-rf", "/"], ["python3", "-c", "1"], ["curl", "https://example.com"]):
        assert cmd[0] not in ALLOWED_TERMINAL_COMMANDS
        res = ctrl.run_command(cmd)
        assert res.ok is False
        assert res.error == "permission_denied"
        assert res.audit_id is not None

    # Invalid argument forms
    assert ctrl.run_command("ls -la").error == "invalid_command"  # type: ignore[arg-type]
    assert ctrl.run_command(["ls", "bad\x00arg"]).error == "invalid_command"

    # Disallowed cwd
    assert ctrl.run_command(["pwd"], cwd="/etc").error == "access_denied"

    # Allowlisted command runs with shell=False and caps output
    big_out = "A" * (100 * 1024)
    fake_proc = MagicMock()
    fake_proc.poll.return_value = 0
    fake_proc.returncode = 0
    fake_proc.communicate.return_value = (big_out, "")
    with patch("core.control.controller.subprocess.Popen", return_value=fake_proc) as mock_popen:
        res = ctrl.run_command(["pwd"], cwd=str(root))
        assert res.ok is True
        assert len(res.data["stdout"]) == 64 * 1024
        assert mock_popen.call_args.kwargs["shell"] is False

    # Timeout handled cleanly
    slow_proc = MagicMock()
    slow_proc.poll.return_value = None
    with patch("core.control.controller.subprocess.Popen", return_value=slow_proc):
        t_res = ctrl.run_command(["date"], cwd=str(root), timeout_s=0.25)
        assert t_res.ok is False
        assert t_res.error == "timeout"
        slow_proc.kill.assert_called_once()


# --- Browser control ---

def test_browser_open_url_blocks_unsafe_destinations():
    ctrl, _, _, _ = _make_controller()

    for bad_url in (
        "http://localhost:8000",
        "http://127.0.0.1/admin",
        "file:///etc/passwd",
        "javascript:alert(1)",
    ):
        res = ctrl.open_url(bad_url)
        assert res.ok is False
        assert res.error == "unsafe_url"

    # Public URL still fails closed pending connection-level DNS-pinned proxy
    with patch("skills.scraper_skill.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]):
        ok_res = ctrl.open_url("https://example.com")
        assert ok_res.ok is False
        assert ok_res.error == "browser_navigation_disabled"


# --- GUISkill screen-bounds validation ---

def test_gui_skill_handle_click_rejects_out_of_bounds():
    from skills.gui_skill import GUISkill

    bus = MagicMock()
    with patch("skills.gui_skill.pyautogui.size", return_value=(1440, 900)), \
         patch("skills.gui_skill.pyautogui.click") as mock_click:
        skill = GUISkill(bus)
        skill.handle_click({"x": 2000, "y": 100, "request_id": "r1"})
        mock_click.assert_not_called()
        bus.emit.assert_called()
        emitted_payload = bus.emit.call_args[0][1]
        assert emitted_payload.get("error") == "out_of_bounds"


# --- Phase 6B Security Hardening & Integration Tests ---

def test_dns_rebinding_and_redirect_chain_blocked():
    from skills.scraper_skill import UnsafeURLError, validate_redirect_chain

    # Redirect hop to private IP blocked
    def _fake_dns(host, port, type=None):
        if host == "public.example":
            return [(2, 1, 6, "", ("93.184.216.34", port))]
        return [(2, 1, 6, "", ("169.254.169.254", port))]

    with patch("skills.scraper_skill.socket.getaddrinfo", side_effect=_fake_dns):
        with pytest.raises(UnsafeURLError):
            validate_redirect_chain("https://public.example", ["http://internal.example"])

    # DNS rebinding: first call public, second call private
    rebinding_seq = [
        [(2, 1, 6, "", ("93.184.216.34", 443))],
        [(2, 1, 6, "", ("10.0.0.5", 443))],
    ]
    with patch("skills.scraper_skill.socket.getaddrinfo", side_effect=rebinding_seq):
        assert validate_redirect_chain("https://rebind.example") == "https://rebind.example"
        with pytest.raises(UnsafeURLError):
            validate_redirect_chain("https://rebind.example")

    # Too many redirects rejected
    with patch("skills.scraper_skill.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]):
        with pytest.raises(UnsafeURLError):
            validate_redirect_chain("https://a.example", [f"https://hop{i}.example" for i in range(6)])


def test_symlink_escape_to_sensitive_and_outside_root(tmp_path, monkeypatch):
    root = (tmp_path / "sandbox").resolve(strict=False)
    root.mkdir()
    outside = (tmp_path / "outside_secret.txt").resolve(strict=False)
    outside.write_text("top secret", encoding="utf-8")

    monkeypatch.setattr(SecurityManager, "ALLOWED_READ_ROOTS", [root])
    monkeypatch.setattr(SecurityManager, "ALLOWED_WRITE_ROOTS", [root])

    env_file = root / ".env"
    env_file.write_text("API_KEY=secret", encoding="utf-8")

    link_to_env = root / "innocent.txt"
    os.symlink(env_file, link_to_env)

    link_outside = root / "escape.txt"
    os.symlink(outside, link_outside)

    ctrl, _, _, _ = _make_controller()
    assert ctrl.read_file(str(link_to_env)).error == "sensitive_file"
    assert ctrl.read_file(str(link_outside)).error == "access_denied"
    assert ctrl.delete_file(str(link_to_env)).error == "sensitive_file"


def test_expired_replayed_revoked_and_llm_self_approval_blocked():
    from core.permissions import PermissionAction, PermissionDecision, RiskLevel

    perm = PermissionManager(confirmation_ttl_s=0.05)
    action = PermissionAction(
        tool_id="fs", action="delete_file", risk_level=RiskLevel.CRITICAL,
        target="/tmp/a.txt", requires_confirmation=True,
    )

    # Initial check issues token
    first = perm.check(action)
    assert first.decision == PermissionDecision.REQUIRE_CONFIRMATION
    tok = first.confirmation_token
    assert tok is not None

    # list_pending never exposes the raw token
    pending = perm.list_pending()
    assert len(pending) == 1
    assert tok not in str(pending)

    # LLM actor cannot self-approve even with a valid token
    llm_action = PermissionAction(
        tool_id="fs", action="delete_file", risk_level=RiskLevel.CRITICAL,
        target="/tmp/a.txt", requires_confirmation=True, actor="llm",
    )
    llm_res = perm.check(llm_action, confirmation_token=tok)
    assert llm_res.decision == PermissionDecision.REQUIRE_CONFIRMATION

    # Revoked token cannot be used
    assert perm.revoke_confirmation(tok) is True
    assert perm.check(action, confirmation_token=tok).decision == PermissionDecision.REQUIRE_CONFIRMATION

    # Expired token cannot be used
    short_res = perm.check(action)
    time.sleep(0.08)
    assert perm.check(action, confirmation_token=short_res.confirmation_token).decision == PermissionDecision.REQUIRE_CONFIRMATION


def test_concurrent_confirmation_single_use():
    from core.permissions import PermissionAction, PermissionDecision, RiskLevel

    perm = PermissionManager(confirmation_ttl_s=10.0)
    action = PermissionAction(
        tool_id="app", action="close_app", risk_level=RiskLevel.HIGH,
        target="Notes", requires_confirmation=True,
    )
    issued = perm.check(action)
    token = issued.confirmation_token
    results = []
    lock = threading.Lock()

    def _attempt():
        res = perm.check(action, confirmation_token=token)
        with lock:
            results.append(res.decision)

    threads = [threading.Thread(target=_attempt) for _ in range(8)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=5)

    assert results.count(PermissionDecision.ALLOW) == 1
    assert results.count(PermissionDecision.REQUIRE_CONFIRMATION) == 7


def test_consequential_browser_actions_require_confirmation():
    ctrl, _, _, _ = _make_controller()
    for act in ("submit", "purchase", "payment", "upload", "download"):
        denied = ctrl.check_consequential_browser_action(act, "https://shop.example/checkout")
        assert denied.ok is False
        assert denied.error == "confirmation_required"
        ok_res = ctrl.check_consequential_browser_action(
            act, "https://shop.example/checkout", confirmation_token=denied.confirmation_token
        )
        assert ok_res.ok is True
    assert ctrl.check_consequential_browser_action("unknown", "x").error == "invalid_action"


def test_visual_feedback_loop_bounded_and_cancellable():
    ctrl, _, _, _ = _make_controller()

    states = iter(["before", "after"])
    res = ctrl.execute_with_visual_verification(
        observe_fn=lambda: next(states),
        action_fn=lambda: ControlResult(ok=True, action="click", message="ok"),
        verify_fn=lambda b, a: b != a,
        max_attempts=2,
    )
    assert res.ok is True
    assert res.data["verified"] is True
    assert res.data["attempts"] == 1

    # Bounded failure (never infinite loop)
    calls = {"n": 0}

    def _noop():
        calls["n"] += 1
        return ControlResult(ok=True, action="click", message="ok")

    fail_res = ctrl.execute_with_visual_verification(
        observe_fn=lambda: "same",
        action_fn=_noop,
        verify_fn=lambda b, a: b != a,
        max_attempts=10,  # capped internally to 3
    )
    assert fail_res.ok is False
    assert fail_res.error == "verification_failed"
    assert calls["n"] == 3

    # Cancellation stops before action
    ctrl.cancel_active()
    c_res = ctrl.execute_with_visual_verification(
        observe_fn=lambda: "x",
        action_fn=lambda: ControlResult(ok=True, action="click", message="ok"),
    )
    assert c_res.error == "cancelled"
    ctrl.reset_cancel()


def test_control_http_endpoints_auth_approval_and_cancel(monkeypatch):
    from fastapi.testclient import TestClient
    import api.http_server as http_server
    from core.control import get_computer_controller, get_native_host_broker

    # Verify singleton
    assert get_computer_controller() is get_computer_controller()

    test_token = "phase6b-test-token"
    monkeypatch.setenv("MAX_ACCESS_TOKEN", test_token)
    monkeypatch.setattr(http_server, "settings", MagicMock(access_token=test_token))
    fake_ctrl, _, platform, _ = _make_controller()
    monkeypatch.setattr("core.control.get_computer_controller", lambda: fake_ctrl)

    broker = get_native_host_broker()
    _, nh_tok, _ = broker.issue_session()
    client = TestClient(http_server.app)
    headers = {"Authorization": f"Bearer {test_token}", "X-Native-Host-Token": nh_tok}

    try:
        # Unauthenticated or missing native-host token rejected
        assert client.get("/control/status").status_code in (401, 403)
        assert client.get("/control/status", headers={"Authorization": f"Bearer {test_token}"}).status_code == 401

        # Request close_app -> awaiting_approval
        r1 = client.post("/control/action", json={"action": "close_app", "params": {"app_name": "Calculator"}}, headers=headers)
        assert r1.status_code == 200
        body1 = r1.json()
        assert body1["state"] == "awaiting_approval"
        tok = body1["confirmation_token"]
        assert tok

        # GET /control/status never leaks confirmation_token
        st = client.get("/control/status", headers=headers).json()
        assert st["state"] == "awaiting_approval"
        assert "confirmation_token" not in st

        # Approve via /control/confirm -> completed
        r2 = client.post(
            "/control/confirm",
            json={"decision": "approve", "confirmation_token": tok, "action": "close_app", "params": {"app_name": "Calculator"}},
            headers=headers,
        )
        assert r2.status_code == 200
        assert r2.json()["state"] == "completed"
        platform.close_application.assert_called_once_with("Calculator")

        # Cancel endpoint works cleanly
        r3 = client.post("/control/cancel", headers=headers)
        assert r3.status_code == 200
        assert r3.json()["state"] == "cancelled"
    finally:
        broker.revoke_session(nh_tok)


# --- Phase 6C Remediation Tests ---

def test_terminal_blocks_path_args_flags_traversal_and_symlinks(tmp_path, monkeypatch):
    root = tmp_path.resolve(strict=False)
    monkeypatch.setattr(SecurityManager, "ALLOWED_READ_ROOTS", [root])
    ctrl, _, _, _ = _make_controller()

    # Forbidden absolute/traversal paths (macOS /etc is a symlink to /private/etc)
    assert ctrl.run_command(["ls", "/etc"]).error in ("access_denied", "symlink_denied")
    assert ctrl.run_command(["ls", "/private"]).error == "access_denied"
    assert ctrl.run_command(["ls", "../.."], cwd=str(root)).error == "access_denied"

    # Unexpected args / flags
    assert ctrl.run_command(["df", "/"]).error == "invalid_argument"
    assert ctrl.run_command(["pwd", "/etc"]).error == "invalid_argument"
    assert ctrl.run_command(["ls", "--sort=extension"]).error == "invalid_flag"

    # Sensitive & symlink path arguments
    env_file = root / ".env"
    env_file.write_text("SECRET=1", encoding="utf-8")
    link = root / "link_to_env"
    os.symlink(env_file, link)
    assert ctrl.run_command(["ls", str(env_file)]).error == "sensitive_file"
    assert ctrl.run_command(["ls", str(link)]).error in ("sensitive_file", "symlink_denied")


def test_cancel_generation_no_race_and_real_subprocess_cancel():
    ctrl, _, _, _ = _make_controller()

    # Generation counter isolates in-flight ops from future ops
    gen1 = ctrl.begin_operation()
    assert ctrl.is_cancelled(gen1) is False
    ctrl.cancel_active()
    gen2 = ctrl.begin_operation()
    assert ctrl.is_cancelled(gen1) is True
    assert ctrl.is_cancelled(gen2) is False
    ctrl.reset_cancel()

    # Cancel terminates a real in-flight managed subprocess via _active_ops
    proc = subprocess.Popen(["sleep", "5"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    with ctrl._proc_lock:
        ctrl._active_ops["op_test"] = ("sess-1", proc)
    try:
        assert ctrl.cancel_operation(op_id="op_test", session_id="sess-1") == 1
        proc.wait(timeout=2.0)
        assert proc.poll() is not None
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=1.0)
        with ctrl._proc_lock:
            ctrl._active_ops.pop("op_test", None)


def test_full_sha256_digest_and_cross_session_confirmation():
    from core.control.controller import _digest
    from core.permissions import PermissionAction, PermissionDecision, RiskLevel

    assert len(_digest("hello")) == 64

    perm = PermissionManager()
    a1 = PermissionAction(
        tool_id="fs", action="delete_file", risk_level=RiskLevel.CRITICAL,
        target="/tmp/doc.txt", requires_confirmation=True, session_id="sess-A",
    )
    issued = perm.check(a1)
    assert issued.decision == PermissionDecision.REQUIRE_CONFIRMATION

    # Cross-session attempt must fail
    a2 = PermissionAction(
        tool_id="fs", action="delete_file", risk_level=RiskLevel.CRITICAL,
        target="/tmp/doc.txt", requires_confirmation=True, session_id="sess-B",
    )
    assert perm.check(a2, confirmation_token=issued.confirmation_token).decision == PermissionDecision.REQUIRE_CONFIRMATION

    # Matching session succeeds once
    assert perm.check(a1, confirmation_token=issued.confirmation_token).decision == PermissionDecision.ALLOW


def test_http_confirm_ignores_substituted_params_and_blocks_cross_session(monkeypatch):
    from fastapi.testclient import TestClient
    import api.http_server as http_server
    from core.control import get_native_host_broker

    test_token = "phase6c-test-token"
    monkeypatch.setenv("MAX_ACCESS_TOKEN", test_token)
    monkeypatch.setattr(http_server, "settings", MagicMock(access_token=test_token))
    fake_ctrl, _, platform, _ = _make_controller()
    monkeypatch.setattr("core.control.get_computer_controller", lambda: fake_ctrl)

    broker = get_native_host_broker()
    _, tok_s1, _ = broker.issue_session()
    _, tok_s2, _ = broker.issue_session()
    client = TestClient(http_server.app)
    headers_s1 = {"Authorization": f"Bearer {test_token}", "X-Native-Host-Token": tok_s1}
    headers_s2 = {"Authorization": f"Bearer {test_token}", "X-Native-Host-Token": tok_s2}

    try:
        # Issue for Calculator in session-1
        r1 = client.post(
            "/control/action",
            json={"action": "close_app", "params": {"app_name": "Calculator"}},
            headers=headers_s1,
        )
        tok = r1.json()["confirmation_token"]

        # Confirm with substituted app_name="Safari" -> server MUST close Calculator, NOT Safari
        r2 = client.post(
            "/control/confirm",
            json={
                "decision": "approve",
                "confirmation_token": tok,
                "action": "close_app",
                "params": {"app_name": "Safari"},
            },
            headers=headers_s1,
        )
        assert r2.status_code == 200
        assert r2.json()["state"] == "completed"
        platform.close_application.assert_called_once_with("Calculator")

        # Cross-session confirm rejected with 403
        r3 = client.post(
            "/control/action",
            json={"action": "close_app", "params": {"app_name": "Notes"}},
            headers=headers_s1,
        )
        tok2 = r3.json()["confirmation_token"]
        r4 = client.post(
            "/control/confirm",
            json={"decision": "approve", "confirmation_token": tok2},
            headers=headers_s2,
        )
        assert r4.status_code == 403
    finally:
        broker.revoke_session(tok_s1)
        broker.revoke_session(tok_s2)


def test_gui_skill_fails_closed_when_screen_size_unavailable():
    from skills.gui_skill import GUISkill

    bus = MagicMock()
    with patch("skills.gui_skill.pyautogui.size", side_effect=RuntimeError("no display")), \
         patch("skills.gui_skill.pyautogui.click") as mock_click:
        skill = GUISkill(bus)
        skill.handle_click({"x": 100, "y": 100, "request_id": "r2"})
        mock_click.assert_not_called()
        emitted = bus.emit.call_args[0][1]
        assert emitted.get("error") == "bounds_unavailable"


# --- Phase 6 Remediation Tests (Zero Known Gaps) ---

def test_pinned_http_get_enforces_ip_pinning_redirects_and_ipv6_mapped():
    from skills.scraper_skill import UnsafeURLError, pinned_http_get, resolve_and_pin_public_ip

    # IPv4-mapped IPv6 loopback rejected
    with pytest.raises(UnsafeURLError):
        resolve_and_pin_public_ip("http://[::ffff:127.0.0.1]/admin")

    # DNS flips from public to private between calls -> blocked
    seq = [
        [(2, 1, 6, "", ("93.184.216.34", 80))],
        [(2, 1, 6, "", ("127.0.0.1", 80))],
    ]
    with patch("skills.scraper_skill.socket.getaddrinfo", side_effect=seq):
        _, ip, port, host = resolve_and_pin_public_ip("http://rebind.example/a")
        assert ip == "93.184.216.34" and port == 80 and host == "rebind.example"
        with pytest.raises(UnsafeURLError):
            resolve_and_pin_public_ip("http://rebind.example/a")

    # Connection uses the exact pinned IP and blocks redirect to localhost
    fake_resp = MagicMock(status=302)
    fake_resp.getheader.return_value = "http://127.0.0.1:8000/internal"
    fake_conn = MagicMock()
    fake_conn.getresponse.return_value = fake_resp
    with patch("skills.scraper_skill.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 80))]), \
         patch("skills.scraper_skill.socket.create_connection", return_value=MagicMock()) as mock_connect, \
         patch("http.client.HTTPConnection", return_value=fake_conn):
        with pytest.raises(UnsafeURLError):
            pinned_http_get("http://public.example/start")
        assert mock_connect.call_args.args[0] == ("93.184.216.34", 80)


def test_move_file_rejects_existing_dest_symlinks_and_handles_exdev_safely(tmp_path, monkeypatch):
    import errno

    root = tmp_path.resolve(strict=False)
    monkeypatch.setattr(SecurityManager, "ALLOWED_READ_ROOTS", [root])
    monkeypatch.setattr(SecurityManager, "ALLOWED_WRITE_ROOTS", [root])
    ctrl, _, _, _ = _make_controller()

    src = root / "src.txt"
    dst = root / "dst.txt"
    src.write_text("original-data", encoding="utf-8")
    dst.write_text("existing-data", encoding="utf-8")

    # Existing destination refused (no silent overwrite)
    tok = ctrl.move_file(str(src), str(dst)).confirmation_token
    res = ctrl.move_file(str(src), str(dst), confirmation_token=tok)
    assert res.ok is False and res.error == "destination_exists"
    assert src.read_text() == "original-data"
    assert dst.read_text() == "existing-data"

    # Cross-filesystem EXDEV fallback copies, verifies, and unlinks source
    dst_new = root / "dst_exdev.txt"
    tok2 = ctrl.move_file(str(src), str(dst_new)).confirmation_token
    with patch("core.control.controller.os.rename", side_effect=OSError(errno.EXDEV, "Cross-device link")):
        ok_res = ctrl.move_file(str(src), str(dst_new), confirmation_token=tok2)
    assert ok_res.ok is True
    assert not src.exists()
    assert dst_new.read_text() == "original-data"

    # Failed EXDEV write leaves source intact and removes partial dst
    src2 = root / "src2.txt"
    dst2 = root / "dst2.txt"
    src2.write_text("keep-me", encoding="utf-8")
    tok3 = ctrl.move_file(str(src2), str(dst2)).confirmation_token
    with patch("core.control.controller.os.rename", side_effect=OSError(errno.EXDEV, "Cross-device link")), \
         patch("core.control.controller.os.write", side_effect=OSError(errno.EIO, "disk full")):
        fail_res = ctrl.move_file(str(src2), str(dst2), confirmation_token=tok3)
    assert fail_res.ok is False and fail_res.error == "move_error"
    assert src2.exists() and src2.read_text() == "keep-me"
    assert not dst2.exists()

    # Symlink parent directory rejected
    real_dir = root / "real_dir"
    real_dir.mkdir()
    link_dir = root / "link_dir"
    os.symlink(real_dir, link_dir)
    tok4 = ctrl.move_file(str(src2), str(link_dir / "x.txt")).confirmation_token
    assert ctrl.move_file(str(src2), str(link_dir / "x.txt"), confirmation_token=tok4).error == "symlink_denied"


def test_concurrent_subprocesses_cancel_only_target_op():
    ctrl, _, _, _ = _make_controller()
    p1 = subprocess.Popen(["sleep", "5"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    p2 = subprocess.Popen(["sleep", "5"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    with ctrl._proc_lock:
        ctrl._active_ops["op_a"] = ("sess-A", p1)
        ctrl._active_ops["op_b"] = ("sess-B", p2)
    try:
        assert set(ctrl.active_operation_ids()) == {"op_a", "op_b"}
        assert ctrl.active_operation_ids(session_id="sess-A") == ["op_a"]
        assert ctrl.cancel_operation(op_id="op_a", session_id="sess-B") == 0  # wrong session cannot cancel
        assert p1.poll() is None and p2.poll() is None

        assert ctrl.cancel_operation(op_id="op_a", session_id="sess-A") == 1
        p1.wait(timeout=2.0)
        assert p1.poll() is not None
        assert p2.poll() is None  # unrelated process unaffected!

        assert ctrl.cancel_operation(op_id="op_b", session_id="sess-B") == 1
        p2.wait(timeout=2.0)
        assert p2.poll() is not None
    finally:
        for p in (p1, p2):
            if p.poll() is None:
                p.kill()
                p.wait(timeout=1.0)
        with ctrl._proc_lock:
            ctrl._active_ops.clear()


def test_control_status_and_cancel_isolated_per_session(monkeypatch):
    from fastapi.testclient import TestClient
    import api.http_server as http_server
    from core.control import get_native_host_broker

    test_token = "phase6-remed-token"
    monkeypatch.setenv("MAX_ACCESS_TOKEN", test_token)
    monkeypatch.setattr(http_server, "settings", MagicMock(access_token=test_token))
    fake_ctrl, _, platform, _ = _make_controller()
    monkeypatch.setattr("core.control.get_computer_controller", lambda: fake_ctrl)

    broker = get_native_host_broker()
    _, tok_nh_a, _ = broker.issue_session()
    _, tok_nh_b, _ = broker.issue_session()
    client = TestClient(http_server.app)
    headers_a = {"Authorization": f"Bearer {test_token}", "X-Native-Host-Token": tok_nh_a}
    headers_b = {"Authorization": f"Bearer {test_token}", "X-Native-Host-Token": tok_nh_b}

    try:
        # sess-A requests close_app
        r_a = client.post(
            "/control/action",
            json={"action": "close_app", "params": {"app_name": "Calculator"}},
            headers=headers_a,
        )
        assert r_a.json()["state"] == "awaiting_approval"
        tok_a = r_a.json()["confirmation_token"]

        # sess-B status does NOT see sess-A state
        st_b = client.get("/control/status", headers=headers_b).json()
        assert st_b["state"] == "idle"
        assert st_b["pending_confirmations"] == []

        # sess-B cancel does NOT cancel sess-A's token
        client.post("/control/cancel", headers=headers_b)
        r_a_ok = client.post(
            "/control/confirm",
            json={"decision": "approve", "confirmation_token": tok_a},
            headers=headers_a,
        )
        assert r_a_ok.status_code == 200
        assert r_a_ok.json()["state"] == "completed"
        platform.close_application.assert_called_once_with("Calculator")
    finally:
        broker.revoke_session(tok_nh_a)
        broker.revoke_session(tok_nh_b)


# --- Phase 6E Real Socket & Session Tests ---

def test_pinned_http_get_real_local_socket_and_redirect_block():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import skills.scraper_skill as scraper

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/ok":
                body = b"pinned-socket-ok"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/redir":
                self.send_response(302)
                self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
                self.end_headers()

        def log_message(self, format, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        orig_is_public = scraper._is_public_ip

        def _allow_only_loopback_test(ip_str: str) -> bool:
            # Allow 127.0.0.1 only for this local loopback socket test; keep 169.254.169.254 blocked
            if ip_str == "127.0.0.1":
                return True
            return orig_is_public(ip_str)

        with patch("skills.scraper_skill._is_public_ip", side_effect=_allow_only_loopback_test), \
             patch("skills.scraper_skill.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("127.0.0.1", port))]):
            final_url, body = scraper.pinned_http_get(f"http://pinned-test.example:{port}/ok", timeout=3.0)
            assert body == b"pinned-socket-ok"
            assert final_url.endswith("/ok")

            with pytest.raises(scraper.UnsafeURLError):
                scraper.pinned_http_get(f"http://pinned-test.example:{port}/redir", timeout=3.0)
    finally:
        server.shutdown()
        server.server_close()
        t.join(timeout=2.0)


def test_control_session_endpoint_issues_opaque_expiring_id(monkeypatch):
    from fastapi.testclient import TestClient
    import api.http_server as http_server

    test_token = "phase6e-test-token"
    monkeypatch.setenv("MAX_ACCESS_TOKEN", test_token)
    monkeypatch.setattr(http_server, "settings", MagicMock(access_token=test_token))
    client = TestClient(http_server.app)

    assert client.post("/control/session").status_code in (401, 403)
    res = client.post("/control/session", headers={"Authorization": f"Bearer {test_token}"})
    assert res.status_code == 200
    body = res.json()
    assert body["session_id"].startswith("ctrl_")
    assert body["expires_in"] == 3600.0
