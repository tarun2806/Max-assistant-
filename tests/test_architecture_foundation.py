import sys
import pytest

from core.capabilities import CapabilityManager
from core.config import BACKEND_DIR, LLMMode, PROJECT_ROOT, Settings, load_settings
from core.kernel_state import SystemState, kernel_state
from core.model_provider import (
    ModelCapability,
    ModelProvider,
    ModelRequest,
    ModelResponse,
    ModelRouter,
    OfflineModeError,
    ProviderInfo,
    ProviderKind,
    ProviderUnavailableError,
)
from core.permissions import (
    PermissionAction,
    PermissionDecision,
    PermissionManager,
    RiskLevel,
)
from core.platform import get_platform_adapter


class DummyProvider(ModelProvider):
    def __init__(self, name, kind, caps, available=True):
        self._info = ProviderInfo(name=name, kind=kind, capabilities=set(caps))
        self._available = available

    def info(self):
        return self._info

    def is_available(self):
        return self._available

    async def generate(self, request: ModelRequest) -> ModelResponse:
        return ModelResponse(
            text=f"from:{self._info.name}",
            provider=self._info.name,
            model="test-model",
            kind=self._info.kind,
        )

    async def generate_stream(self, request: ModelRequest):
        yield f"from:{self._info.name}"


def test_config_paths_anchored():
    assert PROJECT_ROOT.exists()
    assert BACKEND_DIR == PROJECT_ROOT / "backend"
    settings = load_settings()
    summary = settings.safe_summary()
    assert "groq_api_key" not in summary
    assert "access_token" not in summary
    assert "memory_key" not in summary


def test_config_cloud_policy():
    local_only = Settings(
        llm_mode=LLMMode.LOCAL_ONLY,
        default_provider="local",
        fallback_provider="groq",
        groq_api_key="test",
        host="127.0.0.1",
        port=8000,
        access_token=None,
        memory_key=None,
        request_timeout_s=30.0,
        require_confirm_high_risk=True,
    )
    assert local_only.is_cloud_allowed() is False

    hybrid = Settings(**{**local_only.__dict__, "llm_mode": LLMMode.HYBRID})
    assert hybrid.is_cloud_allowed() is True


def test_model_router_blocks_cloud_in_local_only_mode():
    router = ModelRouter(llm_mode=LLMMode.LOCAL_ONLY, default_provider="local", fallback_provider="groq")
    router.register(DummyProvider("local", ProviderKind.LOCAL, {ModelCapability.CHAT}, available=False))
    router.register(DummyProvider("groq", ProviderKind.CLOUD, {ModelCapability.CHAT}, available=True))

    with pytest.raises(OfflineModeError):
        router.select(ModelCapability.CHAT, preferred="groq")

    with pytest.raises(ProviderUnavailableError):
        router.select(ModelCapability.CHAT)


def test_model_router_fallback_and_capability_matching():
    router = ModelRouter(llm_mode=LLMMode.HYBRID, default_provider="local", fallback_provider="groq")
    router.register(DummyProvider("local", ProviderKind.LOCAL, {ModelCapability.CHAT}, available=True))
    router.register(DummyProvider("groq", ProviderKind.CLOUD, {ModelCapability.CHAT, ModelCapability.VISION}, available=True))

    assert router.select(ModelCapability.CHAT).info().name == "local"
    assert router.select(ModelCapability.VISION).info().name == "groq"

    router_no_fb = ModelRouter(llm_mode=LLMMode.HYBRID, default_provider="local")
    router_no_fb.register(DummyProvider("local", ProviderKind.LOCAL, {ModelCapability.CHAT}, available=False))
    router_no_fb.register(DummyProvider("groq", ProviderKind.CLOUD, {ModelCapability.CHAT}, available=True))
    with pytest.raises(ProviderUnavailableError):
        router_no_fb.select(ModelCapability.CHAT, allow_fallback=False)


def test_permission_manager_denies_arbitrary_shell():
    pm = PermissionManager()
    res = pm.check(PermissionAction(
        tool_id="shell",
        action="run",
        risk_level=RiskLevel.CRITICAL,
        is_arbitrary_shell=True,
    ))
    assert res.decision == PermissionDecision.DENY


def test_permission_manager_confirmation_single_use():
    pm = PermissionManager(confirmation_ttl_s=30.0)
    action = PermissionAction(tool_id="command", action="close_app", risk_level=RiskLevel.HIGH, target="Safari")

    first = pm.check(action)
    assert first.decision == PermissionDecision.REQUIRE_CONFIRMATION
    assert first.confirmation_token is not None

    approved = pm.check(action, confirmation_token=first.confirmation_token)
    assert approved.decision == PermissionDecision.ALLOW

    reused = pm.check(action, confirmation_token=first.confirmation_token)
    assert reused.decision == PermissionDecision.REQUIRE_CONFIRMATION


def test_permission_manager_diagnostic_read_only():
    pm = PermissionManager()
    original = kernel_state.get_state()
    try:
        kernel_state.current_state = SystemState.DIAGNOSTIC
        ro = pm.check(PermissionAction(tool_id="system", action="stats", risk_level=RiskLevel.READ_ONLY))
        assert ro.decision == PermissionDecision.ALLOW

        write = pm.check(PermissionAction(tool_id="file", action="create", risk_level=RiskLevel.LOW))
        assert write.decision == PermissionDecision.DENY
    finally:
        kernel_state.current_state = original


def test_capability_manager_backward_compatible_and_metadata():
    cm = CapabilityManager()
    cm.register("open_app", "Opens an application", {"app": "str"}, "OPEN_APP_REQUEST")
    cm.register(
        "close_app",
        "Closes an application",
        {"app": "str"},
        "CLOSE_APP",
        risk_level=RiskLevel.HIGH,
        requires_confirmation=True,
        category="system",
        platform="macos",
    )

    assert cm.resolve_event("open_app") == "OPEN_APP_REQUEST"
    assert cm.resolve_event("nonexistent") is None
    assert cm.get("close_app")["requires_confirmation"] is True
    assert "[REQUIRES_CONFIRMATION]" in cm.get_manifest_prompt()
    assert len(cm.list_capabilities()) == 2


def test_platform_adapter_macos():
    if sys.platform == "darwin":
        adapter = get_platform_adapter()
        assert adapter.name == "macos"
    else:
        with pytest.raises(NotImplementedError):
            get_platform_adapter()
