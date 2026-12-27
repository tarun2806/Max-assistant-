import logging
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.config import ConfigError, EnvironmentMode, LLMMode, Settings
from core.llm_orchestrator import LLMOrchestrator
from core.model_provider import (
    ModelCapability,
    ModelRequest,
    ModelResponse,
    ModelRouter,
    OfflineModeError,
    ProviderInfo,
    ProviderKind,
)


class _DummyProvider:
    def __init__(self, name: str, kind: ProviderKind):
        self._info = ProviderInfo(
            name=name,
            kind=kind,
            capabilities={
                ModelCapability.CHAT,
                ModelCapability.STREAMING,
                ModelCapability.VISION,
                ModelCapability.CLASSIFICATION,
            },
        )
        self.calls = 0

    def info(self) -> ProviderInfo:
        return self._info

    def is_available(self) -> bool:
        return True

    async def generate(self, req: ModelRequest) -> ModelResponse:
        self.calls += 1
        return ModelResponse(text="ok", provider=self._info.name, model="dummy")

    async def generate_stream(self, req: ModelRequest):
        self.calls += 1
        yield "ok"

    async def analyze_image(self, req: ModelRequest) -> ModelResponse:
        self.calls += 1
        return ModelResponse(text="ok", provider=self._info.name, model="dummy")


@pytest.mark.asyncio
async def test_local_only_cannot_be_bypassed_after_construction():
    router = ModelRouter(llm_mode=LLMMode.LOCAL_ONLY, default_provider="local_p")
    local_p = _DummyProvider("local_p", ProviderKind.LOCAL)
    cloud_p = _DummyProvider("cloud_p", ProviderKind.CLOUD)
    router.register(local_p)

    orch = LLMOrchestrator(llm_mode=LLMMode.LOCAL_ONLY, router=router)
    # Simulate rogue cloud provider registered after construction
    router._providers["cloud_p"] = cloud_p

    with pytest.raises(OfflineModeError):
        await orch.generate("hi", preferred_provider="cloud_p")
    with pytest.raises(OfflineModeError):
        async for _ in orch.generate_stream("hi", preferred_provider="cloud_p"):
            pass
    with pytest.raises(OfflineModeError):
        await orch.analyze_image("Zm9v", "what?", preferred_provider="cloud_p")
    with pytest.raises(OfflineModeError):
        await orch.classify("explain quantum mechanics", [])
    assert cloud_p.calls == 0


def test_settings_validate_rejects_non_local_modes():
    for mode in (LLMMode.HYBRID, LLMMode.CLOUD_ONLY):
        s = Settings(
            environment=EnvironmentMode.DEVELOPMENT,
            llm_mode=mode,
            default_provider="llama_cpp",
            fallback_provider=None,
            groq_api_key="fake",
            host="127.0.0.1",
            port=8000,
            cors_origins=("http://127.0.0.1:5173",),
            access_token="tok_12345",
            memory_key=None,
            request_timeout_s=30.0,
            require_confirm_high_risk=True,
            enable_code_lab=False,
            ws_ticket_ttl_s=30.0,
        )
        with pytest.raises(ConfigError, match="LOCAL_ONLY"):
            s.validate(require_auth=True)


@pytest.mark.asyncio
async def test_ws_connect_validates_ticket_before_accept():
    from api.http_server import ConnectionManager, ws_ticket_store

    mgr = ConnectionManager()

    # Invalid ticket -> accept MUST NOT be called
    ws_bad = MagicMock()
    ws_bad.headers = {"origin": "http://127.0.0.1:5173"}
    ws_bad.accept = AsyncMock()
    ws_bad.close = AsyncMock()
    assert await mgr.connect(ws_bad, ticket="not-a-real-ticket") is False
    ws_bad.accept.assert_not_awaited()
    ws_bad.close.assert_awaited_once_with(code=4003)

    # Missing ticket -> accept MUST NOT be called
    ws_missing = MagicMock()
    ws_missing.headers = {"origin": "http://127.0.0.1:5173"}
    ws_missing.accept = AsyncMock()
    ws_missing.close = AsyncMock()
    assert await mgr.connect(ws_missing, ticket=None) is False
    ws_missing.accept.assert_not_awaited()
    ws_missing.close.assert_awaited_once_with(code=4003)

    # Valid single-use ticket -> accepted once, reused ticket rejected before accept
    ticket, _ = ws_ticket_store.issue()
    ws_ok = MagicMock()
    ws_ok.headers = {"origin": "http://127.0.0.1:5173"}
    ws_ok.accept = AsyncMock()
    ws_ok.close = AsyncMock()
    assert await mgr.connect(ws_ok, ticket=ticket) is True
    ws_ok.accept.assert_awaited_once()
    mgr.disconnect(ws_ok)

    ws_reuse = MagicMock()
    ws_reuse.headers = {"origin": "http://127.0.0.1:5173"}
    ws_reuse.accept = AsyncMock()
    ws_reuse.close = AsyncMock()
    assert await mgr.connect(ws_reuse, ticket=ticket) is False
    ws_reuse.accept.assert_not_awaited()
    ws_reuse.close.assert_awaited_once_with(code=4003)


def test_ticket_redaction_filter_fails_closed():
    from main import _TicketQueryRedactionFilter

    flt = _TicketQueryRedactionFilter()

    class _ExplodingRecord(logging.LogRecord):
        @property
        def msg(self):
            raise RuntimeError("boom")

        @msg.setter
        def msg(self, value):
            pass

    rec = _ExplodingRecord("uvicorn.access", logging.INFO, __file__, 1, "x", (), None)
    assert flt.filter(rec) is False


def test_ml_skill_handles_dict_input_cleanly():
    from skills.ml_skill import MLSkill

    events = []
    bus = MagicMock()
    bus.emit = lambda evt, payload: events.append((evt, payload))
    skill = MLSkill(bus)

    skill.handle_prediction({"data": {"unexpected": 1}, "request_id": "req-1"})
    assert len(events) == 1
    assert events[0][0] == "AGENT_RESPONSE_COMPLETE"
    assert events[0][1]["data"]["predicted_value"] is None
    assert "list of numbers" in events[0][1]["text"]

    events.clear()
    skill.handle_prediction({"data": [1, 2, 3, 4], "request_id": "req-2"})
    assert len(events) == 1
    assert events[0][1]["data"]["predicted_value"] == pytest.approx(5.0, abs=0.05)
