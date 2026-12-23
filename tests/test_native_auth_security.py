import http.server
import os
import re
import socket
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _extract_proxy_script() -> str:
    swift_src = (ROOT / "native" / "macos" / "MaxLauncher.swift").read_text(encoding="utf-8")
    m = re.search(r'let localProxyScript = #"""\n(.*?)\n"""#', swift_src, flags=re.DOTALL)
    assert m is not None, "Could not locate localProxyScript in MaxLauncher.swift"
    return m.group(1)


def test_missing_wrong_and_unconfigured_token(monkeypatch):
    from api.http_server import app

    client = TestClient(app)
    monkeypatch.setenv("MAX_ACCESS_TOKEN", "ephemeral-phase1-token")

    assert client.get("/system/status").status_code in (401, 403)
    assert client.get("/system/status", headers={"Authorization": "Bearer wrong"}).status_code == 403
    assert client.get("/system/status", headers={"Authorization": "Bearer ephemeral-phase1-token"}).status_code == 200

    monkeypatch.setenv("MAX_ACCESS_TOKEN", "renewed-token-xyz")
    assert client.get("/system/status", headers={"Authorization": "Bearer ephemeral-phase1-token"}).status_code == 403
    assert client.get("/system/status", headers={"Authorization": "Bearer renewed-token-xyz"}).status_code == 200

    monkeypatch.delenv("MAX_ACCESS_TOKEN", raising=False)
    assert client.get("/system/status", headers={"Authorization": "Bearer renewed-token-xyz"}).status_code == 503


def test_origin_and_host_validation(monkeypatch):
    from api.http_server import app

    monkeypatch.setenv("MAX_ACCESS_TOKEN", "ephemeral-origin-token")
    client = TestClient(app)
    auth = {"Authorization": "Bearer ephemeral-origin-token"}

    assert client.get("/system/status", headers={**auth, "Origin": "https://evil.example"}).status_code == 403
    assert client.get("/system/status", headers={**auth, "Origin": "http://127.0.0.1:9999"}).status_code == 403
    assert client.get("/system/status", headers={**auth, "Host": "evil.example:8000"}).status_code == 403
    assert client.get("/system/status", headers={**auth, "Origin": "http://127.0.0.1:5173"}).status_code == 200


def test_ws_ticket_single_use_and_origin_guard(monkeypatch):
    from api.http_server import app

    monkeypatch.setenv("MAX_ACCESS_TOKEN", "ephemeral-ws-token")
    client = TestClient(app)
    auth = {"Authorization": "Bearer ephemeral-ws-token"}

    assert client.post("/ws/ticket").status_code in (401, 403)

    t_res = client.post("/ws/ticket", headers=auth)
    assert t_res.status_code == 200
    ticket = t_res.json()["ticket"]

    # Forged Origin MUST fail with close code 4003 (no broad except Exception)
    with pytest.raises(WebSocketDisconnect) as bad_origin_exc:
        with client.websocket_connect(f"/ws?ticket={ticket}", headers={"Origin": "https://evil.example"}) as ws:
            ws.receive_text()
    assert bad_origin_exc.value.code == 4003

    # Valid loopback Origin + valid single-use ticket succeeds once
    with client.websocket_connect(f"/ws?ticket={ticket}", headers={"Origin": "http://127.0.0.1:5173"}) as ws:
        msg = ws.receive_text()
        assert "SYSTEM_STATE" in msg

    # Reused ticket MUST fail with close code 4003
    with pytest.raises(WebSocketDisconnect) as reuse_exc:
        with client.websocket_connect(f"/ws?ticket={ticket}", headers={"Origin": "http://127.0.0.1:5173"}) as ws:
            ws.receive_text()
    assert reuse_exc.value.code == 4003


def test_production_frontend_bundle_contains_no_tokens():
    dist_assets = ROOT / "frontend" / "dist" / "assets"
    assert dist_assets.exists(), "Production frontend dist/assets must be built before running this test"
    js_files = list(dist_assets.glob("*.js"))
    assert len(js_files) >= 1, "No JavaScript bundles found in frontend/dist/assets"
    for js_file in js_files:
        content = js_file.read_text(encoding="utf-8", errors="ignore")
        assert "VITE_MAX_ACCESS_TOKEN" not in content
        assert "MAX_ACCESS_TOKEN" not in content
        assert "/api" in content


def test_native_proxy_blocks_local_bypass_and_enforces_cookie(tmp_path):
    """Adversarial integration test executing the actual localProxyScript from MaxLauncher.swift."""
    backend_hits = []

    class DummyBackend(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def do_GET(self):
            backend_hits.append((self.path, self.headers.get("Authorization")))
            body = b'{"ok":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    api_port = _free_port()
    ui_port = _free_port()
    backend_srv = http.server.ThreadingHTTPServer(("127.0.0.1", api_port), DummyBackend)
    t = threading.Thread(target=backend_srv.serve_forever, daemon=True)
    t.start()

    proxy_script = _extract_proxy_script()
    (tmp_path / "index.html").write_text("<html>ok</html>", encoding="utf-8")
    env = {
        "PATH": "/usr/bin:/bin",
        "MAX_ACCESS_TOKEN": "backend-secret-123",
        "MAX_UI_SESSION": "ui-cookie-secret-456",
    }
    proxy_proc = subprocess.Popen(
        [sys.executable, "-B", "-c", proxy_script, str(tmp_path), str(ui_port), str(api_port)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    def _req(path, headers, method="GET", body=None):
        r = urllib.request.Request(f"http://127.0.0.1:{ui_port}{path}", data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(r, timeout=5) as resp:
                return resp.status, resp.read().decode("utf-8", errors="ignore")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", errors="ignore")

    try:
        # Wait for proxy to bind
        import time
        for _ in range(40):
            try:
                s, _ = _req("/", {"Host": f"127.0.0.1:{ui_port}"})
                if s == 200:
                    break
            except Exception:
                time.sleep(0.1)

        # 1. Spoofed Host + Origin WITHOUT cookie -> 403, backend NOT reached
        st, _ = _req("/api/memory", {"Host": f"127.0.0.1:{ui_port}", "Origin": f"http://127.0.0.1:{ui_port}"})
        assert st == 403
        # 2. Missing Origin WITHOUT cookie -> 403
        st, _ = _req("/api/memory", {"Host": f"127.0.0.1:{ui_port}"})
        assert st == 403
        # 3. Wrong cookie -> 403
        st, _ = _req("/api/memory", {"Host": f"127.0.0.1:{ui_port}", "Cookie": "MAX_UI_SESSION=wrong"})
        assert st == 403
        # 4. Forged Host WITH valid cookie -> 403
        st, _ = _req("/api/memory", {"Host": "evil.example", "Cookie": "MAX_UI_SESSION=ui-cookie-secret-456"})
        assert st == 403
        assert backend_hits == []

        # 5. Valid cookie + valid Host/Origin -> 200, proxy injects backend token
        st, _ = _req(
            "/api/memory",
            {
                "Host": f"127.0.0.1:{ui_port}",
                "Origin": f"http://127.0.0.1:{ui_port}",
                "Cookie": "MAX_UI_SESSION=ui-cookie-secret-456",
            },
        )
        assert st == 200
        assert backend_hits == [("/memory", "Bearer backend-secret-123")]

        # 6. Oversized Content-Length -> 413
        st, _ = _req(
            "/api/input",
            {
                "Host": f"127.0.0.1:{ui_port}",
                "Cookie": "MAX_UI_SESSION=ui-cookie-secret-456",
                "Content-Length": str(20 * 1024 * 1024),
            },
            method="POST",
        )
        assert st == 413
    finally:
        proxy_proc.terminate()
        proxy_proc.wait(timeout=5)
        backend_srv.shutdown()

    # 7. After launcher/proxy exits, port is unreachable
    with pytest.raises(Exception):
        _req("/", {"Host": f"127.0.0.1:{ui_port}"})


def test_memory_api_enforces_single_user_namespace_and_ignores_forged_session(monkeypatch, tmp_path):
    from cryptography.fernet import Fernet
    import api.http_server as http_srv
    from core.memory.keychain import MemoryKeyProvider
    from core.memory.store import PersonalMemoryStore

    monkeypatch.setenv("MAX_ACCESS_TOKEN", "ephemeral-mem-token")
    prov = MemoryKeyProvider(explicit_key=Fernet.generate_key(), allow_key_file=False)
    iso_store = PersonalMemoryStore(db_path=tmp_path / "mem.db", key_provider=prov)
    iso_store.set_enabled(True)
    secret_entry, _ = iso_store.create("Other namespace note", session_id="other-ns")

    monkeypatch.setattr(http_srv, "_get_memory_or_503", lambda: iso_store)
    client = TestClient(http_srv.app)
    auth = {"Authorization": "Bearer ephemeral-mem-token"}

    st = client.get("/memory/status?session_id=other-ns", headers=auth)
    assert st.status_code == 200
    assert st.json()["scope"] == "single_user"

    listed = client.get("/memory?session_id=other-ns", headers=auth)
    assert listed.status_code == 200
    assert all(m["id"] != secret_entry.id for m in listed.json()["memories"])

    deleted = client.delete(f"/memory/{secret_entry.id}?session_id=other-ns", headers=auth)
    assert deleted.status_code == 404
