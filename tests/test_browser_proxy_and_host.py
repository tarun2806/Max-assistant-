import base64
import json
import socket
import stat
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from core.control import NativeHostSessionBroker, PinnedBrowserProxy
import skills.scraper_skill as scraper


def _raw_proxy_request(host: str, port: int, payload: bytes) -> bytes:
    with socket.create_connection((host, port), timeout=3.0) as s:
        s.sendall(payload)
        chunks = []
        while True:
            data = s.recv(4096)
            if not data:
                break
            chunks.append(data)
            if b"\r\n\r\n" in b"".join(chunks) and b"200 Connection Established" in b"".join(chunks):
                break
        return b"".join(chunks)


def test_pinned_browser_proxy_auth_ssrf_and_real_forwarding():
    class _OriginHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = b"hello-from-pinned-origin"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            return

    origin = ThreadingHTTPServer(("127.0.0.1", 0), _OriginHandler)
    origin_port = origin.server_address[1]
    origin_thread = threading.Thread(target=origin.serve_forever, daemon=True)
    origin_thread.start()

    proxy = PinnedBrowserProxy()
    host, port = proxy.start()
    auth_b64 = base64.b64encode(f"max:{proxy.auth_token}".encode()).decode("ascii")
    try:
        # 1. Unauthenticated request rejected with 407
        resp_unauth = _raw_proxy_request(
            host, port,
            b"CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n",
        )
        assert resp_unauth.startswith(b"HTTP/1.1 407 ")

        # 2. Prohibited CONNECT destinations rejected with 403
        for target in ("127.0.0.1:8000", "169.254.169.254:80", "[::ffff:127.0.0.1]:80"):
            resp_blocked = _raw_proxy_request(
                host, port,
                (
                    f"CONNECT {target} HTTP/1.1\r\n"
                    f"Host: {target}\r\n"
                    f"Proxy-Authorization: Basic {auth_b64}\r\n\r\n"
                ).encode("ascii"),
            )
            assert resp_blocked.startswith(b"HTTP/1.1 403 ")

        # 3. Authenticated HTTP GET forwarded through pinned IP to real origin socket
        orig_is_public = scraper._is_public_ip

        def _allow_loopback_for_origin(ip_str: str) -> bool:
            if ip_str == "127.0.0.1":
                return True
            return orig_is_public(ip_str)

        with patch("skills.scraper_skill._is_public_ip", side_effect=_allow_loopback_for_origin), \
             patch("skills.scraper_skill.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("127.0.0.1", origin_port))]):
            resp_ok = _raw_proxy_request(
                host, port,
                (
                    f"GET http://pinned-origin.example:{origin_port}/ HTTP/1.1\r\n"
                    f"Host: pinned-origin.example:{origin_port}\r\n"
                    f"Proxy-Authorization: Basic {auth_b64}\r\n\r\n"
                ).encode("ascii"),
            )
            assert b"200 OK" in resp_ok
            assert b"hello-from-pinned-origin" in resp_ok
    finally:
        proxy.stop()
        origin.shutdown()
        origin.server_close()
        origin_thread.join(timeout=2.0)


def test_native_host_session_broker_lifecycle_and_unix_ipc():
    import tempfile

    broker = NativeHostSessionBroker(ttl_s=0.15)
    with tempfile.TemporaryDirectory(prefix="maxnh_", dir="/tmp") as short_dir:
        sock_path = Path(short_dir) / "nh.sock"
        broker.start_ipc(sock_path)
        try:
            # Socket permissions strictly 0o600
            mode = stat.S_IMODE(sock_path.stat().st_mode)
            assert mode == 0o600

            def _ipc(req: dict) -> dict:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
                    c.settimeout(2.0)
                    c.connect(str(sock_path))
                    c.sendall(json.dumps(req).encode("utf-8"))
                    return json.loads(c.recv(4096).decode("utf-8"))

            issued = _ipc({"op": "issue"})
            assert issued["ok"] is True
            tok = issued["token"]
            sid = issued["session_id"]
            assert tok.startswith("nh_") and sid.startswith("desk_")

            # Validate succeeds, invalid token rejected
            assert _ipc({"op": "validate", "token": tok})["session_id"] == sid
            assert _ipc({"op": "validate", "token": "nh_wrong"})["ok"] is False

            # Revoke invalidates token
            assert _ipc({"op": "revoke", "token": tok})["ok"] is True
            assert _ipc({"op": "validate", "token": tok})["ok"] is False

            # Expiry enforced
            issued2 = _ipc({"op": "issue"})
            time.sleep(0.2)
            assert _ipc({"op": "validate", "token": issued2["token"]})["ok"] is False
        finally:
            broker.stop_ipc()
        assert not sock_path.exists()


def test_scrape_public_url_pinned_uses_pinned_client():
    with patch("skills.scraper_skill.pinned_http_get", return_value=("https://example.com", b"<html>ok</html>")) as mock_get:
        url, body = scraper.scrape_public_url_pinned("https://example.com")
        assert url == "https://example.com"
        assert body == "<html>ok</html>"
        mock_get.assert_called_once()


def test_managed_chrome_browser_proxy_args():
    from core.control import ManagedChromeBrowser

    proxy = PinnedBrowserProxy()
    proxy.start()
    try:
        browser = ManagedChromeBrowser(proxy, chrome_binary="/usr/bin/true")
        args = browser.build_args("https://example.com", "/tmp/test_profile")
        assert f"--proxy-server=http://{proxy.host}:{proxy.port}" in args
        assert "--proxy-bypass-list=<-loopback>" in args
        assert f"--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE {proxy.host}" in args
        assert "--disable-quic" in args
        assert "--force-webrtc-ip-handling-policy=disable_non_proxied_udp" in args
        assert "--user-data-dir=/tmp/test_profile" in args
        assert "--disable-extensions" in args
        assert args[-1] == "https://example.com"
    finally:
        proxy.stop()


def test_http_control_validates_native_host_token_and_ignores_spoofed_session(monkeypatch):
    from fastapi.testclient import TestClient
    from unittest.mock import MagicMock
    import api.http_server as http_server
    from core.control import get_native_host_broker

    test_token = "phase6g-test-token"
    monkeypatch.setenv("MAX_ACCESS_TOKEN", test_token)
    monkeypatch.setattr(http_server, "settings", MagicMock(access_token=test_token))
    client = TestClient(http_server.app)

    broker = get_native_host_broker()
    sid_a, tok_a, _ = broker.issue_session()
    try:
        # Invalid native host token -> 401
        bad = client.get(
            "/control/status",
            headers={"Authorization": f"Bearer {test_token}", "X-Native-Host-Token": "nh_invalid"},
        )
        assert bad.status_code == 401

        # Valid native host token ignores spoofed client session_id
        r1 = client.post(
            "/control/action",
            json={"action": "close_app", "params": {"app_name": "Calculator"}, "session_id": "spoofed-session"},
            headers={"Authorization": f"Bearer {test_token}", "X-Native-Host-Token": tok_a},
        )
        assert r1.status_code == 200
        assert r1.json()["state"] == "awaiting_approval"

        # Spoofed session_id without valid native host token -> 401
        spoof_status = client.get(
            "/control/status",
            params={"session_id": "spoofed-session"},
            headers={"Authorization": f"Bearer {test_token}"},
        )
        assert spoof_status.status_code == 401

        # Real authenticated native host session sees its pending action
        real_status = client.get(
            "/control/status",
            headers={"Authorization": f"Bearer {test_token}", "X-Native-Host-Token": tok_a},
        ).json()
        assert real_status["state"] == "awaiting_approval"

        # Revoked token -> 401
        broker.revoke_session(tok_a)
        revoked = client.get(
            "/control/status",
            headers={"Authorization": f"Bearer {test_token}", "X-Native-Host-Token": tok_a},
        )
        assert revoked.status_code == 401
    finally:
        broker.revoke_session(tok_a)


def test_http_control_strict_require_native_host_token(monkeypatch):
    from fastapi.testclient import TestClient
    from unittest.mock import MagicMock
    import api.http_server as http_server

    test_token = "phase6-strict-token"
    monkeypatch.setenv("MAX_ACCESS_TOKEN", test_token)
    monkeypatch.setenv("MAX_REQUIRE_NATIVE_HOST_TOKEN", "true")
    monkeypatch.setattr(http_server, "settings", MagicMock(access_token=test_token))
    client = TestClient(http_server.app)

    # Missing X-Native-Host-Token must fail closed with 401 when flag is enabled
    res = client.get("/control/status", headers={"Authorization": f"Bearer {test_token}"})
    assert res.status_code == 401


def test_real_chrome_starts_against_pinned_proxy_and_cleans_up():
    import os
    from pathlib import Path
    from core.control import ManagedChromeBrowser

    chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    if not (os.path.isfile(chrome) and os.access(chrome, os.X_OK)):
        pytest.skip("Google Chrome not installed on host")

    hits = []

    class _OriginHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            body = b"<html><body>AUTHENTICATED_CHROME_VIA_PROXY_OK</body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            return

    origin = ThreadingHTTPServer(("127.0.0.1", 0), _OriginHandler)
    oport = origin.server_address[1]
    origin_thread = threading.Thread(target=origin.serve_forever, daemon=True)
    origin_thread.start()

    proxy = PinnedBrowserProxy()
    proxy.start()
    browser = ManagedChromeBrowser(proxy, chrome_binary=chrome)
    profile_dir = None

    orig_is_public = scraper._is_public_ip
    orig_getaddr = socket.getaddrinfo

    def _allow_origin(ip_str: str) -> bool:
        return True if ip_str == "127.0.0.1" else orig_is_public(ip_str)

    def _fake_getaddr(host, port, *args, **kwargs):
        if host == "chrome-auth-test.example":
            return [(2, 1, 6, "", ("127.0.0.1", oport))]
        return orig_getaddr(host, port, *args, **kwargs)

    try:
        with patch("skills.scraper_skill._is_public_ip", side_effect=_allow_origin), \
             patch("skills.scraper_skill.socket.getaddrinfo", side_effect=_fake_getaddr):
            proc = browser.start(f"http://chrome-auth-test.example:{oport}/probe", authenticate_via_cdp=True)
            profile_dir = Path(browser._user_data_dir)
            assert proc.pid > 0
            assert profile_dir.exists()
            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline and not hits:
                time.sleep(0.1)
            assert "/probe" in hits
    finally:
        browser.stop()
        proxy.stop()
        origin.shutdown()
        origin.server_close()
        origin_thread.join(timeout=2.0)

    # After stop: credentials revoked, process terminated, temp profile removed
    assert browser._proc is None
    assert profile_dir is not None and not profile_dir.exists()
    assert proxy._is_authorized(proxy._expected_auth_header()) is False


def test_pf_anchor_policy_generation_and_input_validation():
    from core.control import ANCHOR_NAME, provisioning_commands, render_pf_anchor_rules

    rules = render_pf_anchor_rules("_maxbrowser", "127.0.0.1", 54321)
    assert f"anchor: {ANCHOR_NAME}" in rules
    assert "pass out quick on lo0 inet proto tcp from any to 127.0.0.1 port 54321 user _maxbrowser keep state" in rules
    assert "block drop out quick inet proto { tcp udp icmp } from any to any user _maxbrowser" in rules
    assert "block drop out quick inet6 from any to any user _maxbrowser" in rules

    # Injection / invalid inputs rejected
    with pytest.raises(ValueError):
        render_pf_anchor_rules("root\npass out all", "127.0.0.1", 8080)
    with pytest.raises(ValueError):
        render_pf_anchor_rules("_maxbrowser", "0.0.0.0", 8080)
    with pytest.raises(ValueError):
        render_pf_anchor_rules("_maxbrowser", "127.0.0.1", 70000)

    cmds = provisioning_commands()
    assert ANCHOR_NAME in cmds["install"] and ANCHOR_NAME in cmds["rollback"]


def test_browser_identity_and_safe_pf_conf_patching():
    import hashlib
    import os
    from types import SimpleNamespace
    from core.control import (
        ANCHOR_NAME,
        BrowserIdentityError,
        build_updated_pf_conf,
        can_safely_rollback,
        resolve_browser_identity,
    )

    # Disallowed / missing identities fail closed
    for bad_user in ("root", "nobody", "daemon", "root\nfoo"):
        with pytest.raises(BrowserIdentityError):
            resolve_browser_identity(bad_user)

    with pytest.raises(BrowserIdentityError):
        resolve_browser_identity("_maxbrowser_nonexistent_xyz")

    # Current user UID is rejected even under another name
    with patch("core.control.egress_policy.pwd.getpwnam", return_value=SimpleNamespace(pw_name="_maxbrowser", pw_uid=os.getuid(), pw_gid=20, pw_dir="/var/empty")):
        with pytest.raises(BrowserIdentityError):
            resolve_browser_identity("_maxbrowser")

    # Valid dedicated UID succeeds
    with patch("core.control.egress_policy.pwd.getpwnam", return_value=SimpleNamespace(pw_name="_maxbrowser", pw_uid=999, pw_gid=999, pw_dir="/var/empty")):
        ident = resolve_browser_identity("_maxbrowser")
        assert ident.username == "_maxbrowser" and ident.uid == 999

    # Safe idempotent /etc/pf.conf patcher preserves Apple anchors
    apple_conf = 'anchor "com.apple/*"\nload anchor "com.apple" from "/etc/pf.anchors/com.apple"\n'
    patched = build_updated_pf_conf(apple_conf)
    assert 'anchor "com.apple/*"' in patched
    assert f'anchor "{ANCHOR_NAME}"' in patched
    assert build_updated_pf_conf(patched) == patched  # idempotent

    # Partial/conflicting declaration rejected
    with pytest.raises(ValueError):
        build_updated_pf_conf(f'{apple_conf}anchor "{ANCHOR_NAME}"\n')

    # Rollback safety check detects third-party edits
    digest = hashlib.sha256(patched.encode("utf-8")).hexdigest()
    assert can_safely_rollback(patched, digest) is True
    assert can_safely_rollback(patched + "# admin edit\n", digest) is False
