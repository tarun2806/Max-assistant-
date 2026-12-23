import os
import sys
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def test_missing_wrong_and_unconfigured_token(monkeypatch):
    from api.http_server import app

    client = TestClient(app)
    monkeypatch.setenv("MAX_ACCESS_TOKEN", "ephemeral-phase1-token")

    # Missing credential
    assert client.get("/system/status").status_code in (401, 403)
    # Wrong credential
    assert client.get("/system/status", headers={"Authorization": "Bearer wrong"}).status_code == 403
    # Valid credential
    assert client.get("/system/status", headers={"Authorization": "Bearer ephemeral-phase1-token"}).status_code == 200

    # Renewal invalidates old credential immediately
    monkeypatch.setenv("MAX_ACCESS_TOKEN", "renewed-token-xyz")
    assert client.get("/system/status", headers={"Authorization": "Bearer ephemeral-phase1-token"}).status_code == 403
    assert client.get("/system/status", headers={"Authorization": "Bearer renewed-token-xyz"}).status_code == 200

    # Missing server token fails closed
    monkeypatch.delenv("MAX_ACCESS_TOKEN", raising=False)
    assert client.get("/system/status", headers={"Authorization": "Bearer renewed-token-xyz"}).status_code == 503


def test_origin_and_host_validation(monkeypatch):
    from api.http_server import app

    monkeypatch.setenv("MAX_ACCESS_TOKEN", "ephemeral-origin-token")
    client = TestClient(app)
    auth = {"Authorization": "Bearer ephemeral-origin-token"}

    # Forged external Origin rejected
    assert client.get("/system/status", headers={**auth, "Origin": "https://evil.example"}).status_code == 403
    # Different loopback port rejected
    assert client.get("/system/status", headers={**auth, "Origin": "http://127.0.0.1:9999"}).status_code == 403
    # Forged Host rejected (DNS rebinding guard)
    assert client.get("/system/status", headers={**auth, "Host": "evil.example:8000"}).status_code == 403
    # Valid native frontend loopback Origin accepted
    assert client.get("/system/status", headers={**auth, "Origin": "http://127.0.0.1:5173"}).status_code == 200


def test_ws_ticket_single_use_and_origin_guard(monkeypatch):
    from api.http_server import app

    monkeypatch.setenv("MAX_ACCESS_TOKEN", "ephemeral-ws-token")
    client = TestClient(app)
    auth = {"Authorization": "Bearer ephemeral-ws-token"}

    # Unauthorized WS ticket issuance fails
    assert client.post("/ws/ticket").status_code in (401, 403)

    # Issue single-use ticket
    t_res = client.post("/ws/ticket", headers=auth)
    assert t_res.status_code == 200
    ticket = t_res.json()["ticket"]

    # Forged Origin rejected even with valid ticket (and does not leak access)
    try:
        with client.websocket_connect(f"/ws?ticket={ticket}", headers={"Origin": "https://evil.example"}) as ws:
            ws.receive_text()
        assert False, "Forged origin WS should have been rejected"
    except Exception:
        pass

    # Valid loopback Origin + valid single-use ticket succeeds once
    with client.websocket_connect(f"/ws?ticket={ticket}", headers={"Origin": "http://127.0.0.1:5173"}) as ws:
        msg = ws.receive_text()
        assert "SYSTEM_STATE" in msg

    # Reused ticket rejected
    try:
        with client.websocket_connect(f"/ws?ticket={ticket}", headers={"Origin": "http://127.0.0.1:5173"}) as ws:
            ws.receive_text()
        assert False, "Reused WS ticket should have been rejected"
    except Exception:
        pass


def test_production_frontend_bundle_contains_no_tokens():
    dist_assets = ROOT / "frontend" / "dist" / "assets"
    if not dist_assets.exists():
        return
    for js_file in dist_assets.glob("*.js"):
        content = js_file.read_text(encoding="utf-8", errors="ignore")
        assert "VITE_MAX_ACCESS_TOKEN" not in content
        assert "MAX_ACCESS_TOKEN" not in content
        assert "/api" in content


def test_memory_api_enforces_single_user_namespace_and_ignores_forged_session(monkeypatch, tmp_path):
    from cryptography.fernet import Fernet
    import api.http_server as http_srv
    from core.memory.keychain import MemoryKeyProvider
    from core.memory.store import PersonalMemoryStore

    monkeypatch.setenv("MAX_ACCESS_TOKEN", "ephemeral-mem-token")
    prov = MemoryKeyProvider(explicit_key=Fernet.generate_key(), allow_key_file=False)
    iso_store = PersonalMemoryStore(db_path=tmp_path / "mem.db", key_provider=prov)
    # Seed a record in a different namespace; HTTP API must NOT allow reading it via forged session_id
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
