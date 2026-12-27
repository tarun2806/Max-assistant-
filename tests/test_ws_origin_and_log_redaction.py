import logging
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def test_dynamic_cors_origins_parsing_and_exact_matching(monkeypatch):
    from core.config import load_settings

    # Custom frontend port allows both loopback hostnames exactly, rejects others
    monkeypatch.setenv("MAX_CORS_ORIGINS", "http://127.0.0.1:15181,http://localhost:15181")
    settings = load_settings(load_dotenv_file=False)
    allowed = set(settings.cors_origins)
    assert "http://127.0.0.1:15181" in allowed
    assert "http://localhost:15181" in allowed
    assert "http://127.0.0.1:5173" not in allowed
    assert "http://evil.example:15181" not in allowed
    assert "*" not in allowed

    # Verify MaxLauncher.swift sets MAX_CORS_ORIGINS from frontendPort and separates envs
    swift_src = (BACKEND_DIR.parent / "native" / "macos" / "MaxLauncher.swift").read_text(encoding="utf-8")
    assert 'backendEnv["MAX_CORS_ORIGINS"] = "http://127.0.0.1:\\(frontendPort),http://localhost:\\(frontendPort)"' in swift_src
    assert 'MAX_UI_SESSION' in swift_src and 'proxyEnv["MAX_UI_SESSION"]' in swift_src
    assert 'backendEnv["MAX_UI_SESSION"]' not in swift_src


def test_uvicorn_access_and_error_loggers_redact_ws_ticket():
    import main as max_main

    # Idempotent repeated installation must not accumulate duplicate filters
    max_main.install_ws_ticket_log_redaction()
    max_main.install_ws_ticket_log_redaction()
    for name in ("uvicorn.access", "uvicorn.error"):
        lg = logging.getLogger(name)
        matches = [f for f in lg.filters if isinstance(f, max_main._TicketQueryRedactionFilter)]
        assert len(matches) == 1

    secret_ticket = "DUMMY_WS_TICKET_987654"
    cases = [
        ("uvicorn.access", '%s - "%s %s HTTP/%s" %d', ("127.0.0.1:64855", "GET", f"/ws?ticket={secret_ticket}", "1.1", 403)),
        ("uvicorn.error", '%s - "WebSocket %s" [accepted]', ("127.0.0.1:64855", f"/ws?ticket={secret_ticket}")),
        ("uvicorn.error", '%s - "WebSocket %s" 403', ("127.0.0.1:64855", f"/ws?ticket={secret_ticket}&foo=bar")),
    ]
    for logger_name, msg, args in cases:
        rec = logging.LogRecord(
            name=logger_name, level=logging.INFO, pathname=__file__, lineno=1,
            msg=msg, args=args, exc_info=None,
        )
        flt = next(f for f in logging.getLogger(logger_name).filters if isinstance(f, max_main._TicketQueryRedactionFilter))
        assert flt.filter(rec) is True
        rendered = rec.getMessage()
        assert secret_ticket not in rendered
        assert "ticket=<REDACTED>" in rendered

    # Non-ticket query parameters remain intact
    normal = logging.LogRecord(
        name="uvicorn.access", level=logging.INFO, pathname=__file__, lineno=1,
        msg='%s - "GET %s HTTP/1.1" 200', args=("127.0.0.1:1234", "/tasks?limit=10"), exc_info=None,
    )
    acc_flt = next(f for f in logging.getLogger("uvicorn.access").filters if isinstance(f, max_main._TicketQueryRedactionFilter))
    acc_flt.filter(normal)
    assert "/tasks?limit=10" in normal.getMessage()
