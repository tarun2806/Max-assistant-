import asyncio
import hashlib
import os
import struct
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from core.config import LLMMode
from core.llm_engine.llama_cpp_provider import LlamaCppProvider
from core.llm_engine.model_manager import (
    InsufficientMemoryError,
    InvalidModelError,
    LocalModelManager,
    ModelNotFoundError,
    RuntimeUnavailableError,
    is_valid_gguf_file,
)
from core.llm_orchestrator import LLMOrchestrator
from core.model_provider import (
    ModelCapability,
    ModelRequest,
    OfflineModeError,
    ProviderError,
    ProviderKind,
    ProviderUnavailableError,
)


def _write_fake_gguf(path: Path, payload: bytes = b"\x00" * 64) -> Path:
    header = b"GGUF" + struct.pack("<I", 3) + payload
    path.write_bytes(header)
    return path


class _FakeLlama:
    def __init__(self, delay_s: float = 0.0, text: str = '{"intent":"chat"}'):
        self.delay_s = delay_s
        self.text = text
        self.closed = False

    def create_chat_completion(self, messages, max_tokens=256, temperature=0.2, stream=False):
        if self.delay_s:
            time.sleep(self.delay_s)
        if stream:
            return iter([
                {"choices": [{"delta": {"content": "hello "}}]},
                {"choices": [{"delta": {"content": "offline"}}]},
            ])
        return {"choices": [{"message": {"content": self.text}}]}

    def close(self):
        self.closed = True


def test_discovery_missing_invalid_and_checksum(tmp_path):
    mgr = LocalModelManager(models_dir=tmp_path, loader_fn=lambda p, c: _FakeLlama(), available_ram_fn=lambda: 8 * 1024**3)
    assert mgr.discover_models() == []
    assert mgr.resolve_model() is None

    bad = tmp_path / "bad.gguf"
    bad.write_bytes(b"NOT_A_GGUF_FILE_AT_ALL_123456")
    ok, reason = is_valid_gguf_file(bad)
    assert ok is False and "magic" in reason.lower()

    good = _write_fake_gguf(tmp_path / "Qwen2.5-1.5B-Instruct-Q4_K_M.gguf")
    digest = hashlib.sha256(good.read_bytes()).hexdigest()
    assert mgr.verify_checksum(good, digest) is True
    with pytest.raises(InvalidModelError):
        mgr.verify_checksum(good, "0" * 64)


def test_load_unload_idle_and_resource_guards(tmp_path):
    _write_fake_gguf(tmp_path / "Qwen2.5-1.5B-Instruct-Q4_K_M.gguf")

    # Missing runtime
    mgr_no_rt = LocalModelManager(models_dir=tmp_path, runtime_check_fn=lambda: False)
    with pytest.raises(RuntimeUnavailableError):
        mgr_no_rt.ensure_loaded()

    # Missing model
    mgr_no_model = LocalModelManager(models_dir=tmp_path / "empty", loader_fn=lambda p, c: _FakeLlama())
    with pytest.raises(ModelNotFoundError):
        mgr_no_model.ensure_loaded()

    # Insufficient RAM guard
    mgr_low_ram = LocalModelManager(
        models_dir=tmp_path,
        loader_fn=lambda p, c: _FakeLlama(),
        available_ram_fn=lambda: 100 * 1024 * 1024,  # 100 MB
    )
    with pytest.raises(InsufficientMemoryError):
        mgr_low_ram.ensure_loaded()

    # Lazy load, reuse, idle unload
    created = []
    mgr = LocalModelManager(
        models_dir=tmp_path,
        idle_unload_s=10.0,
        loader_fn=lambda p, c: (created.append(1) or _FakeLlama()),
        available_ram_fn=lambda: 8 * 1024**3,
    )
    m1 = mgr.ensure_loaded()
    m2 = mgr.ensure_loaded()
    assert m1 is m2 and len(created) == 1
    assert mgr.unload_if_idle(now=time.time() + 100.0) is True
    assert m1.closed is True
    assert mgr.status()["model_loaded"] is False


def test_provider_generate_stream_classify_and_timeout(tmp_path):
    _write_fake_gguf(tmp_path / "Qwen2.5-1.5B-Instruct-Q4_K_M.gguf")
    mgr = LocalModelManager(
        models_dir=tmp_path,
        loader_fn=lambda p, c: _FakeLlama(text='{"intent":"open_app"}'),
        available_ram_fn=lambda: 8 * 1024**3,
    )
    prov = LlamaCppProvider(manager=mgr)
    assert prov.info().kind == ProviderKind.LOCAL
    assert prov.is_available() is True

    resp = asyncio.run(prov.generate(ModelRequest(prompt="hi")))
    assert resp.provider == "llama_cpp"
    assert resp.kind == ProviderKind.LOCAL

    async def _collect():
        return [c async for c in prov.generate_stream(ModelRequest(prompt="hi"))]

    assert "".join(asyncio.run(_collect())) == "hello offline"
    assert asyncio.run(prov.classify(ModelRequest(prompt="open notes")))["intent"] == "open_app"

    # Timeout
    mgr_slow = LocalModelManager(
        models_dir=tmp_path,
        loader_fn=lambda p, c: _FakeLlama(delay_s=2.0),
        available_ram_fn=lambda: 8 * 1024**3,
    )
    prov_slow = LlamaCppProvider(manager=mgr_slow)
    with pytest.raises(ProviderError):
        asyncio.run(prov_slow.generate(ModelRequest(prompt="slow", timeout_s=1.0)))


def test_local_only_mode_blocks_cloud_fallback(tmp_path):
    mgr_empty = LocalModelManager(models_dir=tmp_path / "none", runtime_check_fn=lambda: False)
    orch = LLMOrchestrator(
        llm_mode=LLMMode.LOCAL_ONLY,
        default_provider="llama_cpp",
        fallback_provider="groq",
        llama_cpp_provider=LlamaCppProvider(manager=mgr_empty),
    )
    assert any(p["name"] == "llama_cpp" for p in orch.list_providers())

    async def _run():
        return [c async for c in orch.generate_stream("hello")]

    with pytest.raises((ProviderUnavailableError, OfflineModeError)):
        asyncio.run(_run())


def test_local_llm_status_http_endpoint(monkeypatch):
    monkeypatch.setenv("MAX_ACCESS_TOKEN", "test-llm-status-token")
    from api.http_server import app

    client = TestClient(app)
    assert client.get("/llm/local/status").status_code in (401, 403)
    res = client.get("/llm/local/status", headers={"Authorization": "Bearer test-llm-status-token"})
    assert res.status_code == 200
    body = res.json()
    assert "runtime_available" in body
    assert "model_installed" in body
    assert "context_limit" in body
    assert body["context_limit"] == 2048
    assert body["idle_unload_s"] == 90.0
    assert "power_source" in body
    assert "thermal_status" in body
    assert "n_threads" in body
    assert "throttled" in body
    assert "total_models_disk_mb" in body


def test_fresh_install_defaults_to_local_only_and_blocks_implicit_cloud(monkeypatch):
    from core.config import load_settings
    from core.model_provider import ModelRouter

    for key in ("MAX_LLM_MODE", "MAX_DEFAULT_PROVIDER", "MAX_FALLBACK_PROVIDER", "GROQ_API_KEY"):
        monkeypatch.delenv(key, raising=False)

    settings = load_settings(load_dotenv_file=False)
    assert settings.llm_mode == LLMMode.LOCAL_ONLY
    assert settings.default_provider == "llama_cpp"
    assert settings.is_cloud_allowed() is False

    # ModelRouter defaults to LOCAL_ONLY even when constructed without arguments.
    router = ModelRouter()
    assert router.llm_mode == LLMMode.LOCAL_ONLY

    # Even if GROQ_API_KEY is present, fresh default remains LOCAL_ONLY and cannot select Groq.
    monkeypatch.setenv("GROQ_API_KEY", "gsk_dummy_not_real")
    settings_with_key = load_settings(load_dotenv_file=False)
    assert settings_with_key.llm_mode == LLMMode.LOCAL_ONLY
    assert settings_with_key.default_provider == "llama_cpp"
    assert settings_with_key.is_cloud_allowed() is False

    orch = LLMOrchestrator(
        llm_mode=settings_with_key.llm_mode,
        default_provider=settings_with_key.default_provider,
        fallback_provider="groq",
    )
    with pytest.raises((OfflineModeError, ProviderUnavailableError)):
        orch.router.select(capability=ModelCapability.CHAT, preferred="groq", allow_fallback=True)


def test_inference_non_blocking_timeout_busy_cancellation_and_recovery(tmp_path):
    _write_fake_gguf(tmp_path / "Qwen2.5-1.5B-Instruct-Q4_K_M.gguf")
    release_evt = __import__("threading").Event()
    started_evt = __import__("threading").Event()

    class _BlockingFakeLlama:
        def __init__(self):
            self.closed = False

        def create_chat_completion(self, messages, max_tokens=256, temperature=0.2, stream=False):
            started_evt.set()
            if stream:
                def _gen():
                    for tok in ("a", "b", "c", "d"):
                        release_evt.wait(timeout=2.0)
                        yield {"choices": [{"delta": {"content": tok}}]}
                return _gen()
            release_evt.wait(timeout=2.0)
            return {"choices": [{"message": {"content": "done"}}]}

        def close(self):
            self.closed = True

    fake = _BlockingFakeLlama()
    mgr = LocalModelManager(
        models_dir=tmp_path,
        loader_fn=lambda p, c: fake,
        available_ram_fn=lambda: 8 * 1024**3,
    )
    prov = LlamaCppProvider(manager=mgr)

    async def _scenario():
        # 1. Event loop stays responsive while native inference is blocked.
        task = asyncio.create_task(prov.generate(ModelRequest(prompt="slow", timeout_s=0.15)))
        tick_start = time.monotonic()
        await asyncio.sleep(0.02)
        assert (time.monotonic() - tick_start) < 0.12

        # 2. Timeout honestly reports in-flight (does NOT falsely claim stopped).
        with pytest.raises(ProviderError, match="still be finishing"):
            await task
        assert started_evt.is_set()
        st = mgr.status()
        assert st["inference_in_flight"] is True
        assert st["inference_status"] == "timed_out_in_flight"

        # 3. Overlapping generation is rejected while native call is in flight.
        with pytest.raises(ProviderError, match="busy"):
            await prov.generate(ModelRequest(prompt="overlap", timeout_s=0.2))

        # 4. Unload while busy is deferred until the worker thread exits.
        assert mgr.unload() is False
        assert mgr.status()["pending_unload"] is True
        assert fake.closed is False

        # 5. Once worker finishes, pending unload executes and state recovers cleanly.
        release_evt.set()
        for _ in range(50):
            if not mgr.is_in_flight():
                break
            await asyncio.sleep(0.02)
        assert mgr.is_in_flight() is False
        assert mgr.status()["inference_status"] == "idle"
        assert fake.closed is True

        # 6. Cancellation during streaming marks cancelled_in_flight and recovers.
        release_evt.clear()
        started_evt.clear()

        async def _consume():
            async for _ in prov.generate_stream(ModelRequest(prompt="stream", timeout_s=2.0)):
                pass

        stream_task = asyncio.create_task(_consume())
        for _ in range(50):
            if started_evt.is_set():
                break
            await asyncio.sleep(0.01)
        stream_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await stream_task
        assert mgr.status()["inference_status"] in ("cancelled_in_flight", "idle")
        release_evt.set()
        for _ in range(50):
            if not mgr.is_in_flight():
                break
            await asyncio.sleep(0.02)
        assert mgr.is_in_flight() is False

    asyncio.run(_scenario())


def test_memory_estimate_and_selection_policy(tmp_path):
    from core.llm_engine.model_manager import DEFAULT_MAX_SWAP_PCT

    # Create sparse-like fake GGUF files using truncate to simulate real 3B and 1.5B sizes
    p3b = _write_fake_gguf(tmp_path / "Qwen2.5-3B-Instruct-Q4_K_M.gguf")
    p15b = _write_fake_gguf(tmp_path / "Qwen2.5-1.5B-Instruct-Q4_K_M.gguf")
    with p3b.open("r+b") as f:
        f.truncate(2104932768)  # Real Qwen2.5-3B Q4_K_M byte size
    with p15b.open("r+b") as f:
        f.truncate(1117320736)  # Real Qwen2.5-1.5B Q4_K_M byte size

    mgr_probe = LocalModelManager(models_dir=tmp_path, context_limit=4096)
    est_3b = mgr_probe.estimate_required_bytes(p3b.stat().st_size)
    est_15b = mgr_probe.estimate_required_bytes(p15b.stat().st_size)
    # 3B conservative estimate must exceed measured 3,602.9 MB peak RSS on Intel CPU.
    assert est_3b > int(3603 * 1024 * 1024)
    assert est_15b < est_3b
    # Context scaling check: 2K context requires less than 4K context.
    mgr_2k = LocalModelManager(models_dir=tmp_path, context_limit=2048)
    assert mgr_2k.estimate_required_bytes(p3b.stat().st_size) < est_3b

    # 1. Sufficient RAM -> prefers smaller 1.5B model by default for Intel laptop efficiency
    loaded = []
    def _make_loader(path, ctx):
        obj = _FakeLlama(text=path.name)
        loaded.append((path.name, obj))
        return obj

    mgr_high = LocalModelManager(
        models_dir=tmp_path,
        loader_fn=_make_loader,
        available_ram_fn=lambda: 6 * 1024**3,
        swap_pct_fn=lambda: 10.0,
        system_snapshot_fn=lambda: {"hardware": {"battery": {"power_source": "AC"}, "thermal": {"warning_level": "normal"}}},
    )
    assert mgr_high.select_safe_model().name == p15b.name
    m_15b = mgr_high.ensure_loaded()
    assert mgr_high.status()["model_name"] == p15b.name

    # 2. Switch to explicit 3B -> previous 1.5B is unloaded first (no simultaneous residency)
    m_3b = mgr_high.ensure_loaded(model_name=p3b.name)
    assert m_15b.closed is True
    assert m_3b.closed is False
    assert mgr_high.status()["model_name"] == p3b.name

    # 3. Unload and recover cleanly
    assert mgr_high.unload() is True
    assert m_3b.closed is True
    assert mgr_high.status()["model_loaded"] is False

    # 4. 3B unsafe, 1.5B safe -> automatic selection picks 1.5B
    mgr_mid = LocalModelManager(
        models_dir=tmp_path,
        loader_fn=_make_loader,
        available_ram_fn=lambda: 3200 * 1024 * 1024,  # 3.2 GB: enough for 1.5B, not 3B
        swap_pct_fn=lambda: 20.0,
        system_snapshot_fn=lambda: {"hardware": {"battery": {"power_source": "AC"}, "thermal": {"warning_level": "normal"}}},
    )
    assert mgr_mid.select_safe_model().name == p15b.name
    mgr_mid.ensure_loaded()
    assert mgr_mid.status()["model_name"] == p15b.name

    # 5. Explicit 3B request under 3.2 GB RAM is REFUSED (never silently downgraded)
    with pytest.raises(InsufficientMemoryError, match="explicitly selected"):
        mgr_mid.unload()
        mgr_mid.ensure_loaded(model_name=p3b.name)

    # 6. Neither safe -> refused with clear explanation
    mgr_low = LocalModelManager(
        models_dir=tmp_path,
        loader_fn=_make_loader,
        available_ram_fn=lambda: 1500 * 1024 * 1024,
        swap_pct_fn=lambda: 10.0,
    )
    assert mgr_low.select_safe_model() is None
    with pytest.raises(InsufficientMemoryError, match="Insufficient RAM"):
        mgr_low.ensure_loaded()

    # 7. High swap pressure -> refused even if available RAM looks high
    mgr_swap = LocalModelManager(
        models_dir=tmp_path,
        loader_fn=_make_loader,
        available_ram_fn=lambda: 8 * 1024**3,
        swap_pct_fn=lambda: DEFAULT_MAX_SWAP_PCT + 2.0,
    )
    with pytest.raises(InsufficientMemoryError, match="memory pressure"):
        mgr_swap.ensure_loaded()

    # 8. Empty dir -> never downloads automatically, refuses honestly
    empty_dir = tmp_path / "empty_models"
    mgr_empty = LocalModelManager(models_dir=empty_dir, runtime_check_fn=lambda: True)
    with pytest.raises(ModelNotFoundError):
        mgr_empty.ensure_loaded()
    assert not empty_dir.exists()


def test_battery_and_thermal_pressure_policies(tmp_path):
    from core.llm_engine.model_manager import ThermalPressureError

    _write_fake_gguf(tmp_path / "Qwen2.5-1.5B-Instruct-Q4_K_M.gguf")
    state = {"power": "AC", "thermal": "normal"}

    def _snap():
        return {
            "hardware": {
                "battery": {"power_source": state["power"]},
                "thermal": {"warning_level": state["thermal"]},
                "cpu": {"percent": 18.0},
            }
        }

    mgr = LocalModelManager(
        models_dir=tmp_path,
        loader_fn=lambda p, c: _FakeLlama(text="ok"),
        available_ram_fn=lambda: 8 * 1024**3,
        swap_pct_fn=lambda: 10.0,
        system_snapshot_fn=_snap,
    )
    prov = LlamaCppProvider(manager=mgr)

    # AC + normal thermal: unthrottled, 4 threads, 512 max tokens
    p_ac = mgr.resource_policy()
    assert p_ac["allow_inference"] is True
    assert p_ac["throttled"] is False
    assert p_ac["n_threads"] == 4
    assert p_ac["max_tokens"] == 512

    # Battery + normal thermal: conservative 2 threads, 256 max tokens, throttled=True
    state["power"] = "Battery"
    p_batt = mgr.resource_policy()
    assert p_batt["allow_inference"] is True
    assert p_batt["throttled"] is True
    assert p_batt["n_threads"] == 2
    assert p_batt["max_tokens"] == 256

    # Serious thermal pressure: refuses new load and inference
    state["thermal"] = "serious"
    p_hot = mgr.resource_policy()
    assert p_hot["allow_inference"] is False
    with pytest.raises(ThermalPressureError):
        mgr.ensure_loaded()
    with pytest.raises(ProviderUnavailableError, match="[Tt]hermal"):
        asyncio.run(prov.generate(ModelRequest(prompt="hello")))

    # Gradual recovery when thermal returns to normal
    state["thermal"] = "normal"
    resp = asyncio.run(prov.generate(ModelRequest(prompt="hello")))
    assert resp.text == "ok"


def test_planner_agent_uses_local_orchestrator_not_groq(monkeypatch):
    from unittest.mock import MagicMock
    from core.planner_agent import PlannerAgent

    monkeypatch.delenv("MAX_LLM_MODE", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "gsk_should_not_be_used")

    bus = MagicMock()
    planner = PlannerAgent(bus=bus)
    assert isinstance(planner.llm, LLMOrchestrator)
    assert planner.llm.llm_mode == LLMMode.LOCAL_ONLY
    # Groq provider must NOT be registered in LOCAL_ONLY mode
    assert all(p["name"] != "groq" for p in planner.llm.list_providers())

    # On unavailable local model, PlannerAgent delegates to CognitionAgent safely
    async def _fail(_prompt):
        raise ProviderUnavailableError("no local model")

    planner.llm.generate = _fail
    dag = asyncio.run(planner._get_llm_dag("prompt", "say hi"))
    assert dag["tasks"]["T1"]["agent"] == "cognition_agent"


def test_image_generation_blocked_in_local_only_mode(monkeypatch, tmp_path):
    from unittest.mock import MagicMock
    import requests
    from core.image_gen_adapter import ImageGenAdapter
    from skills.image_gen_skill import ImageGenSkill

    monkeypatch.delenv("MAX_LLM_MODE", raising=False)
    mock_get = MagicMock(side_effect=AssertionError("External HTTP request forbidden in local_only mode"))
    monkeypatch.setattr(requests, "get", mock_get)

    adapter = ImageGenAdapter(output_dir=str(tmp_path / "imgs"))
    assert adapter.generate("a sunset") is None
    assert adapter.generate("a sunset", allow_online=True) is None
    mock_get.assert_not_called()

    emitted = []
    bus = MagicMock()
    bus.emit = lambda event, payload: emitted.append((event, payload))
    skill = ImageGenSkill(bus=bus)
    skill.handle_generate({"prompt": "a sunset", "request_id": "img-1"})
    mock_get.assert_not_called()
    assert len(emitted) == 1
    assert emitted[0][1].get("error") == "offline_unavailable"


def test_semantic_memory_optional_without_chromadb(monkeypatch, tmp_path):
    import builtins
    from core.semantic_memory import SemanticMemory

    real_import = builtins.__import__

    def _no_chroma(name, *args, **kwargs):
        if name == "chromadb":
            raise ImportError("No module named 'chromadb'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _no_chroma)
    mem = SemanticMemory(storage_dir=str(tmp_path / "vectors"))
    assert mem.enabled is False
    assert mem.vault is None
    assert mem.unavailable_reason and "chromadb" in mem.unavailable_reason.lower()
    assert mem.query("hello") == []


def test_immutable_local_only_ignores_cloud_env_and_blocks_external_image_gen(monkeypatch, tmp_path):
    from unittest.mock import MagicMock
    import requests
    from core.config import LLMMode, load_settings
    from core.image_gen_adapter import ImageGenAdapter
    from core.llm_orchestrator import LLMOrchestrator
    from skills.image_gen_skill import ImageGenSkill

    for bad_mode in ("hybrid", "cloud_only", "HYBRID", "CLOUD_ONLY"):
        monkeypatch.setenv("MAX_LLM_MODE", bad_mode)
        settings = load_settings(load_dotenv_file=False)
        assert settings.llm_mode == LLMMode.LOCAL_ONLY
        orch = LLMOrchestrator()
        names = [p["name"] for p in orch.list_providers()]
        assert "groq" not in names

    mock_get = MagicMock(side_effect=AssertionError("External request forbidden"))
    monkeypatch.setattr(requests, "get", mock_get)
    adapter = ImageGenAdapter(output_dir=str(tmp_path / "imgs2"))
    assert adapter.generate("cat", allow_online=True) is None
    emitted = []
    bus = MagicMock()
    bus.emit = lambda event, payload: emitted.append((event, payload))
    ImageGenSkill(bus=bus).handle_generate({"prompt": "cat", "allow_online": True, "request_id": "img-2"})
    mock_get.assert_not_called()
    assert emitted and emitted[0][1]["error"] == "offline_unavailable"

