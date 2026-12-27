import asyncio
import threading
import time
from unittest.mock import MagicMock

import pytest

from core.capabilities import capability_manager
from core.config import LLMMode
from core.conversation_context import ConversationContextStore
from core.intent import IntentCategory, IntentClassifier
from core.intent_router import IntentRouter
from core.llm_engine.groq_client import GroqAPIError, GroqClient
from core.llm_engine.groq_provider import GroqProvider
from core.llm_engine.ollama_provider import OllamaProvider
from core.llm_orchestrator import LLMOrchestrator
from core.model_provider import (
    ModelCapability,
    ModelRequest,
    ModelResponse,
    ModelRouter,
    OfflineModeError,
    ProviderError,
    ProviderInfo,
    ProviderKind,
    ProviderUnavailableError,
)


class FakeProvider:
    def __init__(self, name, kind, caps, available=True, reply="ok", fail=None):
        self._info = ProviderInfo(name=name, kind=kind, capabilities=set(caps))
        self._available = available
        self._reply = reply
        self._fail = fail
        self.calls = 0

    def info(self):
        return self._info

    def is_available(self):
        return self._available

    async def generate(self, request: ModelRequest) -> ModelResponse:
        self.calls += 1
        if self._fail:
            raise self._fail
        return ModelResponse(text=self._reply, provider=self._info.name, model="m", kind=self._info.kind)

    async def generate_stream(self, request: ModelRequest):
        self.calls += 1
        if self._fail:
            raise self._fail
        yield self._reply

    async def analyze_image(self, request: ModelRequest) -> ModelResponse:
        return await self.generate(request)


# --- Provider & Policy Tests ---

@pytest.mark.asyncio
async def test_local_only_never_falls_back_to_cloud():
    router_with_cloud = ModelRouter(llm_mode=LLMMode.LOCAL_ONLY, default_provider="ollama", fallback_provider="groq")
    local_p = FakeProvider("ollama", ProviderKind.LOCAL, {ModelCapability.CHAT, ModelCapability.STREAMING}, available=False)
    cloud_p = FakeProvider("groq", ProviderKind.CLOUD, {ModelCapability.CHAT, ModelCapability.STREAMING}, available=True)
    router_with_cloud.register(local_p)
    router_with_cloud.register(cloud_p)

    # Cloud provider cannot even enter a LOCAL_ONLY orchestrator
    with pytest.raises(OfflineModeError, match="Cloud provider"):
        LLMOrchestrator(llm_mode=LLMMode.LOCAL_ONLY, router=router_with_cloud)
    assert cloud_p.calls == 0

    router = ModelRouter(llm_mode=LLMMode.LOCAL_ONLY, default_provider="ollama")
    router.register(local_p)
    orch = LLMOrchestrator(llm_mode=LLMMode.LOCAL_ONLY, router=router)
    with pytest.raises(ProviderUnavailableError):
        await orch.generate("hello")
    assert cloud_p.calls == 0

    with pytest.raises(OfflineModeError):
        await orch.classify("explain quantum tunneling", [])


@pytest.mark.asyncio
async def test_hybrid_prefers_local_and_falls_back_explicitly():
    """MAX enforces LOCAL_ONLY unconditionally: HYBRID injected routers are rejected."""
    router = ModelRouter(llm_mode=LLMMode.HYBRID, default_provider="ollama", fallback_provider="groq")
    local_p = FakeProvider("ollama", ProviderKind.LOCAL, {ModelCapability.CHAT, ModelCapability.STREAMING}, available=True, reply="local-reply")
    cloud_p = FakeProvider("groq", ProviderKind.CLOUD, {ModelCapability.CHAT, ModelCapability.STREAMING}, available=True, reply="cloud-reply")
    router.register(local_p)
    router.register(cloud_p)

    with pytest.raises(OfflineModeError, match="LOCAL_ONLY"):
        LLMOrchestrator(llm_mode=LLMMode.HYBRID, router=router)
    assert cloud_p.calls == 0


@pytest.mark.asyncio
async def test_cloud_only_rejects_local_and_requires_credentials():
    """MAX enforces LOCAL_ONLY unconditionally: CLOUD_ONLY injected routers are rejected."""
    router = ModelRouter(llm_mode=LLMMode.CLOUD_ONLY, default_provider="groq")
    local_p = FakeProvider("ollama", ProviderKind.LOCAL, {ModelCapability.CHAT}, available=True)
    cloud_p = FakeProvider("groq", ProviderKind.CLOUD, {ModelCapability.CHAT}, available=False)
    router.register(local_p)
    router.register(cloud_p)

    with pytest.raises(OfflineModeError, match="LOCAL_ONLY"):
        LLMOrchestrator(llm_mode=LLMMode.CLOUD_ONLY, router=router)
    assert local_p.calls == 0
    assert cloud_p.calls == 0


@pytest.mark.asyncio
async def test_ollama_provider_disabled_reports_unavailable():
    provider = OllamaProvider(enabled=False)
    assert provider.is_available() is False
    with pytest.raises(ProviderUnavailableError):
        await provider.generate(ModelRequest(prompt="hi"))


def test_groq_client_normalizes_both_context_formats_and_requires_key():
    client = GroqClient(api_key="")
    assert client.is_configured() is False
    with pytest.raises(GroqAPIError):
        client._headers()

    msgs = GroqClient._normalize_messages(
        "sys",
        [
            {"role": "user", "content": "first"},
            {"sender": "assistant", "text": "second"},
            {"sender": "user", "text": "third"},
        ],
        "fourth",
    )
    assert msgs[0] == {"role": "system", "content": "sys"}
    assert msgs[1] == {"role": "user", "content": "first"}
    assert msgs[2] == {"role": "assistant", "content": "second"}
    assert msgs[3] == {"role": "user", "content": "third"}
    assert msgs[4] == {"role": "user", "content": "fourth"}


@pytest.mark.asyncio
async def test_groq_provider_propagates_errors_without_fake_output():
    bad_client = MagicMock(spec=GroqClient)
    bad_client.is_configured.return_value = True
    bad_client.assistant_model = "llama-3.1-8b-instant"
    bad_client.reasoning_model = "llama-3.3-70b-versatile"
    bad_client.vision_model = "llama-3.2-11b-vision-preview"

    async def fail_gen(**kw):
        raise GroqAPIError("Groq API returned HTTP 429.")

    bad_client.generate = fail_gen
    provider = GroqProvider(client=bad_client)
    with pytest.raises(ProviderError, match="429"):
        await provider.generate(ModelRequest(prompt="test"))


# --- Intent Understanding Tests ---

@pytest.mark.parametrize("text,expected_category,with_context", [
    ("hello max", IntentCategory.GREETING, False),
    ("What is photosynthesis?", IntentCategory.GENERAL_KNOWLEDGE, False),
    ("Write a Python function to reverse a list", IntentCategory.CODING_EXPLANATION, False),
    ("Search latest space news", IntentCategory.INFORMATION_RETRIEVAL, False),
    ("open Safari", IntentCategory.COMPUTER_CONTROL, False),
    ("open Safari and then check my notes", IntentCategory.MULTI_STEP_TASK, False),
    ("do it", IntentCategory.CLARIFICATION_REQUIRED, False),
    ("run bash command rm -rf", IntentCategory.UNSUPPORTED, False),
    ("tell me more", IntentCategory.FOLLOW_UP, True),
    ("stop", IntentCategory.CANCELLATION, False),
])
def test_intent_classifier_all_categories(text, expected_category, with_context):
    ctx = [{"role": "user", "content": "previous question"}] if with_context else []
    intent = IntentClassifier().classify_sync(text, context=ctx)
    assert intent.category == expected_category


def test_low_confidence_or_ambiguous_intent_never_triggers_action():
    clf = IntentClassifier()
    ambig = clf.classify_sync("fix it")
    assert ambig.needs_clarification is True
    assert ambig.can_trigger_action() is False

    low = clf.classify_sync("I wonder if computers dream")
    assert low.confidence < 0.75
    assert low.can_trigger_action() is False


def test_intent_classifier_resolves_only_registered_capabilities():
    capability_manager.registry.pop("open_app", None)
    intent_no_cap = IntentClassifier().classify_sync("open Safari")
    assert intent_no_cap.supported_capability is None

    capability_manager.register("open_app", "Opens app", {"app": "str"}, "OPEN_APP_REQUEST")
    try:
        intent_with_cap = IntentClassifier().classify_sync("open Safari")
        assert intent_with_cap.supported_capability == "open_app"
    finally:
        capability_manager.registry.pop("open_app", None)


# --- Short-Term Conversation Context Tests ---

def test_conversation_context_isolation_bounds_expiry_and_clear():
    store = ConversationContextStore(max_messages=3, ttl_s=0.1)

    store.append_turn("s1", "user", "m1")
    store.append_turn("s1", "assistant", "m2")
    store.append_turn("s1", "user", "m3")
    store.append_turn("s1", "assistant", "m4")

    store.append_turn("s2", "user", "other-session")

    s1_ctx = store.get_context("s1")
    s2_ctx = store.get_context("s2")
    assert [m["content"] for m in s1_ctx] == ["m2", "m3", "m4"]
    assert [m["content"] for m in s2_ctx] == ["other-session"]

    assert store.clear_session("s1") is True
    assert store.get_context("s1") == []
    assert len(store.get_context("s2")) == 1

    # Expiry check
    time.sleep(0.15)
    assert store.get_context("s2") == []


def test_conversation_context_concurrent_sessions():
    store = ConversationContextStore(max_messages=20, ttl_s=60.0)

    def writer(sid):
        for i in range(15):
            store.append_turn(sid, "user", f"{sid}:{i}")

    threads = [threading.Thread(target=writer, args=(f"sess_{i}",)) for i in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=2.0)

    for i in range(5):
        sid = f"sess_{i}"
        msgs = store.get_context(sid)
        assert len(msgs) == 15
        assert all(m["content"].startswith(f"{sid}:") for m in msgs)


# --- IntentRouter Integration Tests ---

@pytest.mark.asyncio
async def test_intent_router_single_pipeline_routing():
    mock_bus = MagicMock()
    router = IntentRouter(mock_bus)

    # Cancellation
    await router._async_route({"text": "stop", "request_id": "r1"})
    names = [c[0][0] for c in mock_bus.emit.call_args_list]
    assert "STOP_OUTPUT" in names and "AGENT_RESPONSE_COMPLETE" in names

    # Ambiguous clarification
    mock_bus.emit.reset_mock()
    await router._async_route({"text": "do it", "request_id": "r2"})
    assert mock_bus.emit.call_args[0][0] == "AGENT_RESPONSE_COMPLETE"
    assert mock_bus.emit.call_args[0][1]["needs_clarification"] is True

    # Unsupported request blocked
    mock_bus.emit.reset_mock()
    await router._async_route({"text": "run bash command id", "request_id": "r3"})
    assert mock_bus.emit.call_args[0][0] == "AGENT_RESPONSE_COMPLETE"
    assert mock_bus.emit.call_args[0][1]["unsupported"] is True

    # Multi-step routes to authoritative REASONING_REQUEST with requires_planning=True
    mock_bus.emit.reset_mock()
    await router._async_route({"text": "open Safari and then check my notes", "request_id": "r4", "session_id": "sess_a"})
    assert mock_bus.emit.call_args[0][0] == "REASONING_REQUEST"
    assert mock_bus.emit.call_args[0][1]["session_id"] == "sess_a"
    assert mock_bus.emit.call_args[0][1]["intent"]["requires_planning"] is True

    # Informational question routes to REASONING_REQUEST (not PLAN_REQUEST)
    mock_bus.emit.reset_mock()
    await router._async_route({"text": "Explain how TCP handshakes work", "request_id": "r5", "session_id": "sess_b"})
    assert mock_bus.emit.call_args[0][0] == "REASONING_REQUEST"
    assert mock_bus.emit.call_args[0][1]["session_id"] == "sess_b"


def test_http_and_ws_share_authoritative_text_input_pipeline(monkeypatch):
    from fastapi.testclient import TestClient
    import api.http_server as http_server

    token = "phase3_integration_test_token"
    monkeypatch.setenv("MAX_ACCESS_TOKEN", token)
    headers = {"Authorization": f"Bearer {token}"}

    captured = []

    async def fake_request(event_type, payload, response_type, timeout=45.0):
        captured.append((event_type, dict(payload), response_type))
        return {"text": f"ack:{payload['session_id']}", "request_id": "req_int_1"}

    monkeypatch.setattr(http_server.bus, "request", fake_request)

    client = TestClient(http_server.app)

    # 1. HTTP /input routes through TEXT_INPUT with session_id
    res = client.post(
        "/input",
        headers=headers,
        json={"text": "hello", "session_id": "http_sess", "context": {}},
    )
    assert res.status_code == 200
    assert res.json()["response"] == "ack:http_sess"

    # 2. WebSocket /ws routes through the exact same TEXT_INPUT pipeline
    ticket = client.post("/ws/ticket", headers=headers).json()["ticket"]
    with client.websocket_connect(f"/ws?ticket={ticket}") as ws:
        initial = ws.receive_json()
        assert initial["type"] == "SYSTEM_STATE"
        ws.send_json({"type": "input", "text": "hello ws", "session_id": "ws_sess", "context": {}})
        reply = ws.receive_json()
        assert reply["type"] == "INTERACTION_FINAL"
        assert reply["payload"]["text"] == "ack:ws_sess"

    assert len(captured) == 2
    assert captured[0][0] == "TEXT_INPUT" and captured[0][1]["session_id"] == "http_sess"
    assert captured[1][0] == "TEXT_INPUT" and captured[1][1]["session_id"] == "ws_sess"
    assert captured[0][2] == captured[1][2] == "INTERACTION_FINAL"


# --- Phase 3 Final Fix: Default Session Isolation Tests ---

@pytest.mark.parametrize("bad_id", [None, "", "   ", "../escape", "a" * 100, "bad id with spaces", "semi;colon"])
def test_invalid_or_missing_session_id_never_uses_shared_default(bad_id):
    store = ConversationContextStore(max_messages=5, ttl_s=60.0)
    store.append_turn(bad_id, "user", "should-not-be-stored")
    assert store.get_context(bad_id) == []
    assert store.get_context("default") == []
    assert store.clear_session(bad_id) is False
    assert store.session_count() == 0

    resolved = store.resolve_session_id(bad_id)
    assert resolved != "default"
    assert store.is_valid_session_id(resolved) is True


def test_http_and_ws_without_session_id_get_isolated_ephemeral_sessions(monkeypatch):
    from fastapi.testclient import TestClient
    import api.http_server as http_server

    token = "phase3_ephemeral_session_test_token"
    monkeypatch.setenv("MAX_ACCESS_TOKEN", token)
    headers = {"Authorization": f"Bearer {token}"}

    seen_http = []
    seen_ws = []

    async def fake_request(event_type, payload, response_type, timeout=45.0):
        sid = payload["session_id"]
        if payload["text"].startswith("http"):
            seen_http.append(sid)
        else:
            seen_ws.append(sid)
        return {"text": f"ok:{sid}", "request_id": "req_eph"}

    monkeypatch.setattr(http_server.bus, "request", fake_request)
    client = TestClient(http_server.app)

    # Two HTTP requests without session_id must receive distinct ephemeral IDs
    r1 = client.post("/input", headers=headers, json={"text": "http 1"})
    r2 = client.post("/input", headers=headers, json={"text": "http 2"})
    assert r1.status_code == 200 and r2.status_code == 200
    assert seen_http[0] != seen_http[1]
    assert seen_http[0] != "default" and seen_http[1] != "default"

    # Two separate WebSocket connections without session_id must receive distinct ephemeral IDs
    t1 = client.post("/ws/ticket", headers=headers).json()["ticket"]
    with client.websocket_connect(f"/ws?ticket={t1}") as ws1:
        ws1.receive_json()
        ws1.send_json({"type": "input", "text": "ws 1"})
        ws1.receive_json()

    t2 = client.post("/ws/ticket", headers=headers).json()["ticket"]
    with client.websocket_connect(f"/ws?ticket={t2}") as ws2:
        ws2.receive_json()
        ws2.send_json({"type": "input", "text": "ws 2"})
        ws2.receive_json()

    assert seen_ws[0] != seen_ws[1]
    assert seen_ws[0] != "default" and seen_ws[1] != "default"


