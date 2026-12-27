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
