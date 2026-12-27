import sys
from pathlib import Path
import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def test_phase13b_local_only_policy_and_no_groq_registration(monkeypatch):
    from core.config import LLMMode
    from core.llm_orchestrator import INFERENCE_POLICY, LLMOrchestrator

    assert INFERENCE_POLICY == "LOCAL_ONLY"
    # Even if GROQ_API_KEY is set in env, production LLMOrchestrator never registers cloud providers
    monkeypatch.setenv("GROQ_API_KEY", "gsk_fake_test_key_never_used")
    orch = LLMOrchestrator(llm_mode=LLMMode.LOCAL_ONLY)
    provider_names = {p.get("name", "").lower() for p in orch.list_providers()}
    assert "groq" not in provider_names
    assert "openai" not in provider_names
    assert "anthropic" not in provider_names
    assert "llama_cpp" in provider_names


def test_phase13b_legacy_voice_service_fails_closed():
    from adapters.voice.voice_service import VoiceService

    with pytest.raises(RuntimeError, match="Legacy VoiceService is disabled"):
        VoiceService(orchestrator=None)


def test_phase13b_single_production_tts_and_task_engine_wiring():
    main_src = (BACKEND_DIR / "main.py").read_text(encoding="utf-8")
    assert "TTSAgent(bus, task_engine=get_task_engine())" in main_src
    assert main_src.count("TTSAgent(") == 1


@pytest.mark.asyncio
async def test_phase13b1_rejects_cloud_hybrid_and_runtime_mutation():
    from core.config import LLMMode
    from core.llm_orchestrator import LLMOrchestrator, enforce_local_only
    from core.model_provider import OfflineModeError

    # Direct enforcement rejects CLOUD_ONLY and HYBRID
    enforce_local_only(LLMMode.LOCAL_ONLY)
    for bad_mode in (LLMMode.CLOUD_ONLY, LLMMode.HYBRID):
        with pytest.raises(OfflineModeError, match="LOCAL_ONLY"):
            enforce_local_only(bad_mode)
        with pytest.raises(OfflineModeError, match="LOCAL_ONLY"):
            LLMOrchestrator(llm_mode=bad_mode)

    # Runtime mutation of llm_mode on a production orchestrator fails closed
    orch = LLMOrchestrator(llm_mode=LLMMode.LOCAL_ONLY)
    orch.llm_mode = LLMMode.CLOUD_ONLY
    with pytest.raises(OfflineModeError, match="LOCAL_ONLY"):
        await orch.generate("hello")
    with pytest.raises(OfflineModeError, match="LOCAL_ONLY"):
        await orch.analyze_image("ZmFrZQ==", "describe")
    with pytest.raises(OfflineModeError, match="LOCAL_ONLY"):
        async for _ in orch.generate_stream("hello"):
            pass
    with pytest.raises(OfflineModeError, match="LOCAL_ONLY"):
        await orch.classify("what is quantum entanglement", [])


def test_phase13_injected_router_rejects_cloud_provider_under_local_only():
    from core.config import LLMMode
    from core.llm_orchestrator import LLMOrchestrator
    from core.model_provider import (
        ModelCapability,
        ModelProvider,
        ModelRouter,
        OfflineModeError,
        ProviderInfo,
        ProviderKind,
    )

    class _FakeCloud(ModelProvider):
        def info(self):
            return ProviderInfo(
                name="fake_cloud",
                kind=ProviderKind.CLOUD,
                capabilities={ModelCapability.CHAT},
            )
        def is_available(self):
            return True
        async def generate(self, req):
            raise AssertionError("must never be called")
        async def generate_stream(self, req):
            raise AssertionError("must never be called")
            yield ""

    # 1. Cloud provider in injected router rejected under LOCAL_ONLY
    r_cloud = ModelRouter(llm_mode=LLMMode.LOCAL_ONLY, default_provider="fake_cloud")
    r_cloud.register(_FakeCloud())
    with pytest.raises(OfflineModeError, match="Cloud provider"):
        LLMOrchestrator(llm_mode=LLMMode.LOCAL_ONLY, router=r_cloud)

    # 2. Non-LOCAL_ONLY injected router rejected under LOCAL_ONLY
    r_hybrid = ModelRouter(llm_mode=LLMMode.HYBRID, default_provider="local")
    with pytest.raises(OfflineModeError, match="LOCAL_ONLY"):
        LLMOrchestrator(llm_mode=LLMMode.LOCAL_ONLY, router=r_hybrid)


def test_phase13_launcher_and_frontend_audit_guards():
    swift_src = (BACKEND_DIR.parent / "native" / "macos" / "MaxLauncher.swift").read_text(encoding="utf-8")
    assert "ProcessInfo.processInfo.environment\n        cleanEnv.removeValue" not in swift_src
    assert 'data-max-backend-port=' in swift_src
    assert "backendEnv" in swift_src and "proxyEnv" in swift_src

    home_src = (BACKEND_DIR.parent / "frontend" / "src" / "pages" / "Home.jsx").read_text(encoding="utf-8")
    assert "data-max-backend-port" in home_src

    settings_panel_path = BACKEND_DIR.parent / "frontend" / "src" / "components" / "obsidian" / "SettingsPanel.jsx"
    settings_src = settings_panel_path.read_text(encoding="utf-8")
    assert "http://localhost:8000" not in settings_src
    assert "forget everything" not in settings_src
    assert not (BACKEND_DIR.parent / "frontend" / "src" / "components" / "SettingsModal.jsx").exists()
