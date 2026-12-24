import io
import os
from unittest.mock import MagicMock

import pytest
from PIL import Image, ImageDraw, ImageFont

from core.config import LLMMode
from core.model_provider import (
    ModelCapability,
    ModelRequest,
    ModelResponse,
    ModelRouter,
    ProviderInfo,
    ProviderKind,
)
from core.vision import (
    VisualAnalysisRequest,
    VisualIntelligenceEngine,
    VisualInputType,
    VisualValidationError,
    detect_image_mime,
    sample_video_frames,
    validate_image_bytes,
)
from agents.vision_agent import VisionAgent
from skills.ocr_skill import HAS_NATIVE_VISION, OCRSkill


def _make_png_bytes(width: int = 320, height: int = 100, text: str = "") -> bytes:
    img = Image.new("RGB", (width, height), color=(255, 255, 255))
    if text:
        draw = ImageDraw.Draw(img)
        try:
            font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 36)
        except Exception:
            font = ImageFont.load_default()
        draw.text((20, 30), text, fill=(0, 0, 0), font=font)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_bytes(width: int = 64, height: int = 64) -> bytes:
    img = Image.new("RGB", (width, height), color=(10, 20, 30))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


def _make_webp_bytes(width: int = 64, height: int = 64) -> bytes:
    img = Image.new("RGB", (width, height), color=(40, 50, 60))
    buf = io.BytesIO()
    img.save(buf, format="WEBP")
    return buf.getvalue()


# --- Image Validation & Security Tests ---

def test_magic_byte_validation_and_spoof_rejection():
    png = _make_png_bytes()
    jpg = _make_jpeg_bytes()
    webp = _make_webp_bytes()

    assert detect_image_mime(png) == "image/png"
    assert detect_image_mime(jpg) == "image/jpeg"
    assert detect_image_mime(webp) == "image/webp"
    assert validate_image_bytes(png) == ("image/png", 320, 100)

    # Spoofed/non-image content rejected
    with pytest.raises(VisualValidationError):
        validate_image_bytes(b"not an image at all")
    with pytest.raises(VisualValidationError):
        validate_image_bytes(b"")
    # Oversized rejected
    with pytest.raises(VisualValidationError):
        validate_image_bytes(png, max_bytes=16)
    # Oversized dimensions rejected
    with pytest.raises(VisualValidationError):
        validate_image_bytes(png, max_dimension=100)
    # Corrupt PNG header
    with pytest.raises(VisualValidationError):
        validate_image_bytes(b"\x89PNG\r\n\x1a\n" + b"corrupt_payload_bytes")


# --- Real Local Native macOS Vision OCR Test ---

def test_real_native_macos_vision_ocr_extracts_text(tmp_path):
    if not HAS_NATIVE_VISION:
        pytest.skip("Native macOS Vision framework unavailable.")

    png_bytes = _make_png_bytes(width=420, height=120, text="MAX VISION 123")
    engine = VisualIntelligenceEngine()
    detections = engine.run_native_ocr(png_bytes)
    joined = " ".join(d["text"] for d in detections).upper()
    assert "MAX" in joined
    assert "123" in joined

    # Also verify repaired OCRSkill._perform_native_ocr uses topCandidates_(1)
    img_path = tmp_path / "ocr_test.png"
    img_path.write_bytes(png_bytes)
    skill = OCRSkill(MagicMock())
    skill_dets = skill._perform_native_ocr(str(img_path))
    assert any("MAX" in d["text"].upper() for d in skill_dets)
    assert all("confidence" in d for d in skill_dets)


# --- Provider Policy Tests (MOCKED vision provider) ---

@pytest.mark.asyncio
async def test_visual_engine_local_only_blocks_cloud_vision():
    class FakeCloudVision:
        def __init__(self):
            self.calls = 0

        def info(self):
            return ProviderInfo("groq", ProviderKind.CLOUD, {ModelCapability.VISION})

        def is_available(self):
            return True

        async def generate(self, req):
            raise NotImplementedError

        async def generate_stream(self, req):
            raise NotImplementedError

        async def analyze_image(self, req: ModelRequest) -> ModelResponse:
            self.calls += 1
            return ModelResponse("cloud desc", "groq", "vision", ProviderKind.CLOUD)

    router = ModelRouter(llm_mode=LLMMode.LOCAL_ONLY, default_provider="groq")
    cloud = FakeCloudVision()
    router.register(cloud)

    engine = VisualIntelligenceEngine(model_router=router)
    vi = engine.create_input(_make_png_bytes(), input_type=VisualInputType.IMAGE, session_id="vis_1")
    res = await engine.analyze(VisualAnalysisRequest(visual_input=vi, run_ocr=False, run_vision_model=True))

    assert cloud.calls == 0
    assert res.description is None
    assert res.error is not None


@pytest.mark.asyncio
async def test_visual_engine_hybrid_invokes_mocked_provider_and_builds_context():
    class FakeVision:
        def info(self):
            return ProviderInfo("mock_vis", ProviderKind.LOCAL, {ModelCapability.VISION})

        def is_available(self):
            return True

        async def generate(self, req):
            raise NotImplementedError

        async def generate_stream(self, req):
            raise NotImplementedError

        async def analyze_image(self, req: ModelRequest) -> ModelResponse:
            return ModelResponse("A white test banner.", "mock_vis", "v1", ProviderKind.LOCAL)

    router = ModelRouter(llm_mode=LLMMode.HYBRID, default_provider="mock_vis")
    router.register(FakeVision())

    engine = VisualIntelligenceEngine(model_router=router)
    vi = engine.create_input(_make_png_bytes(), input_type=VisualInputType.IMAGE, session_id="vis_2")
    res = await engine.analyze(VisualAnalysisRequest(visual_input=vi, run_ocr=False, run_vision_model=True))
    assert res.description == "A white test banner."
    assert res.provider == "mock_vis"
    ctx = engine.build_context(res)
    assert "[VISUAL OBSERVATION" in ctx.to_prompt_snippet()


# --- VisionAgent & Video Sampling Tests ---

def test_vision_agent_restored_and_stops_cleanly():
    mock_bus = MagicMock()
    agent = VisionAgent(mock_bus)
    assert agent.active is False
    agent.stop()
    assert agent.active is False


def test_sample_video_frames_rejects_missing_and_invalid_file(tmp_path):
    with pytest.raises(VisualValidationError):
        sample_video_frames(str(tmp_path / "missing.mp4"))

    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"not a valid video file")
    with pytest.raises(VisualValidationError):
        sample_video_frames(str(bad))


def test_sample_video_frames_deterministic_synthetic_video(tmp_path):
    """Generates a tiny synthetic video via OpenCV and verifies bounded sampling."""
    import cv2
    import numpy as np

    video_path = str(tmp_path / "synthetic.avi")
    writer = cv2.VideoWriter(video_path, cv2.VideoWriter_fourcc(*"MJPG"), 5.0, (160, 120))
    if not writer.isOpened():
        pytest.skip("OpenCV MJPG writer unavailable in this environment.")
    try:
        for i in range(15):  # 3 seconds @ 5fps
            frame = np.full((120, 160, 3), i * 15, dtype=np.uint8)
            writer.write(frame)
    finally:
        writer.release()

    samples = sample_video_frames(video_path, interval_s=1.0, max_frames=2, max_dimension=100)
    assert 1 <= len(samples) <= 2
    for ts, jpg_bytes in samples:
        assert ts >= 0.0
        mime, w, h = validate_image_bytes(jpg_bytes)
        assert mime == "image/jpeg"
        assert max(w, h) <= 100


def test_visual_context_integrates_with_phase3_session_context():
    from core.conversation_context import ConversationContextStore
    from core.vision import VisualAnalysisResult

    store = ConversationContextStore()
    sid = store.new_ephemeral_session_id()
    engine = VisualIntelligenceEngine()
    res = VisualAnalysisResult(
        source_type=VisualInputType.IMAGE,
        timestamp=1.0,
        ocr_text="Invoice #42",
        description="A receipt image",
        provider="mock_local",
    )
    snippet = engine.build_context(res).to_prompt_snippet()
    store.append_turn(sid, "user", snippet)

    ctx = store.get_context(sid)
    assert len(ctx) == 1
    assert "Invoice #42" in ctx[0]["content"]
    assert "A receipt image" in ctx[0]["content"]
    assert store.get_context(store.new_ephemeral_session_id()) == []


# --- Authenticated HTTP Vision Endpoints ---

def test_vision_ocr_and_analyze_endpoints_auth_and_validation(monkeypatch):
    from fastapi.testclient import TestClient
    import api.http_server as http_server

    token = "vision_endpoint_test_token"
    monkeypatch.setenv("MAX_ACCESS_TOKEN", token)
    headers = {"Authorization": f"Bearer {token}"}
    client = TestClient(http_server.app)

    # Unauthenticated rejected
    assert client.post("/vision/ocr").status_code in (401, 403)
    assert client.post("/vision/screenshot").status_code in (401, 403)

    # Spoofed image rejected with 400
    bad = client.post(
        "/vision/ocr",
        headers=headers,
        files={"file": ("evil.png", b"not an image", "image/png")},
    )
    assert bad.status_code == 400

    # Valid PNG passes OCR endpoint
    if HAS_NATIVE_VISION:
        png = _make_png_bytes(width=420, height=120, text="TEST OCR 42")
        ok = client.post(
            "/vision/ocr",
            headers=headers,
            files={"file": ("ok.png", png, "image/png")},
        )
        assert ok.status_code == 200
        assert "TEST" in ok.json()["text"].upper()


@pytest.mark.asyncio
async def test_groq_client_vision_mime_detection_and_empty_error(monkeypatch):
    import base64
    import httpx
    from core.llm_engine.groq_client import GroqAPIError, GroqClient

    captured = []

    class FakeResponse:
        def __init__(self, json_body):
            self._body = json_body

        def raise_for_status(self):
            pass

        def json(self):
            return self._body

    class FakeAsyncClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None):
            captured.append(json)
            return FakeResponse({"choices": [{"message": {"content": "A grounded description."}}]})

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)
    client = GroqClient(api_key="unit_test_key", vision_model="qwen/qwen3.8-27b")

    for raw, expected_mime in [
        (_make_jpeg_bytes(), "image/jpeg"),
        (_make_png_bytes(), "image/png"),
        (_make_webp_bytes(), "image/webp"),
    ]:
        b64 = base64.b64encode(raw).decode("ascii")
        out = await client.analyze_image(b64, prompt="describe")
        assert out == "A grounded description."
        sent_url = captured[-1]["messages"][1]["content"][1]["image_url"]["url"]
        assert sent_url.startswith(f"data:{expected_mime};base64,")
        assert captured[-1]["model"] == "qwen/qwen3.8-27b"

    # Unsupported MIME rejected before any HTTP call
    count_before = len(captured)
    with pytest.raises(GroqAPIError):
        await client.analyze_image(base64.b64encode(b"not-an-image-bytes").decode("ascii"))
    assert len(captured) == count_before

    # Empty provider response rejected as error
    class EmptyAsyncClient(FakeAsyncClient):
        async def post(self, url, json=None, headers=None):
            return FakeResponse({"choices": [{"message": {"content": "   "}}]})

    monkeypatch.setattr(httpx, "AsyncClient", EmptyAsyncClient)
    with pytest.raises(GroqAPIError, match="empty"):
        await client.analyze_image(base64.b64encode(_make_png_bytes()).decode("ascii"))


def test_opencv_preprocess_and_screenshot_compare_and_thermal_pause():
    import asyncio
    import cv2
    import numpy as np
    from core.vision.engine import compare_screenshots_cv, preprocess_image_cv
    from core.vision.types import VisualAnalysisRequest, VisualInputType, VisualValidationError

    # Create two synthetic PNGs
    img_a = np.full((300, 400, 3), 240, dtype=np.uint8)
    ok_a, enc_a = cv2.imencode(".png", img_a)
    assert ok_a
    bytes_a = enc_a.tobytes()

    img_b = img_a.copy()
    cv2.rectangle(img_b, (50, 50), (180, 140), (0, 0, 255), -1)
    ok_b, enc_b = cv2.imencode(".png", img_b)
    assert ok_b
    bytes_b = enc_b.tobytes()

    # Preprocess resizes oversized dimension cleanly and returns quality metrics
    prep = preprocess_image_cv(bytes_a, max_dimension=200)
    assert max(prep["width"], prep["height"]) == 200
    assert prep["resized"] is True
    assert isinstance(prep["blur_score"], float)
    assert isinstance(prep["brightness"], float)

    # Invalid image rejected
    with pytest.raises(VisualValidationError):
        preprocess_image_cv(b"not-an-image")

    # Identical screenshots report identical=True, diff_ratio=0.0
    same = compare_screenshots_cv(bytes_a, bytes_a)
    assert same["identical"] is True and same["diff_ratio"] == 0.0 and same["changed_regions"] == []

    # Modified screenshot detects changed region
    diff = compare_screenshots_cv(bytes_a, bytes_b)
    assert diff["identical"] is False and diff["diff_ratio"] > 0.0 and len(diff["changed_regions"]) >= 1

    # Thermal pressure pauses vision model inference honestly
    engine = VisualIntelligenceEngine(
        resource_policy_fn=lambda: {"allow_inference": False, "reason": "Thermal pressure is serious."}
    )
    vi = engine.create_input(bytes_a, input_type=VisualInputType.SCREENSHOT, source="user_capture")
    res = asyncio.run(engine.analyze(VisualAnalysisRequest(visual_input=vi, run_ocr=False, run_vision_model=True)))
    assert "thermal" in (res.error or "").lower()
    assert not res.description

