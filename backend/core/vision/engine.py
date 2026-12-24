import base64
import logging
import os
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

from core.model_provider import ModelCapability, ModelRequest, ModelRouter, OfflineModeError, ProviderUnavailableError
from core.vision.types import (
    VisualAnalysisRequest,
    VisualAnalysisResult,
    VisualContext,
    VisualInput,
    VisualInputType,
    VisualValidationError,
    validate_image_bytes,
)

logger = logging.getLogger("VISUAL_ENGINE")

MAX_VIDEO_FRAMES = 12
MAX_VIDEO_BYTES = 50 * 1024 * 1024  # 50 MB


def preprocess_image_cv(
    image_bytes: bytes,
    max_dimension: int = 1280,
) -> Dict[str, Any]:
    """
    Lightweight OpenCV image preprocessing & quality metrics for validated images.
    Resizes oversized images to bound memory/OCR cost and releases arrays on return.
    """
    validate_image_bytes(image_bytes)
    import cv2
    import numpy as np

    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if frame is None:
        raise VisualValidationError("OpenCV could not decode image bytes.")

    orig_h, orig_w = frame.shape[:2]
    resized = False
    if max(orig_h, orig_w) > max_dimension:
        scale = max_dimension / float(max(orig_h, orig_w))
        frame = cv2.resize(frame, (max(1, int(orig_w * scale)), max(1, int(orig_h * scale))))
        resized = True

    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    blur_score = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    brightness = float(gray.mean())
    ok, encoded = cv2.imencode(".png", frame)
    if not ok:
        raise VisualValidationError("OpenCV failed to re-encode preprocessed image.")

    out_h, out_w = frame.shape[:2]
    del gray, frame, arr
    return {
        "original_width": orig_w,
        "original_height": orig_h,
        "width": out_w,
        "height": out_h,
        "resized": resized,
        "blur_score": round(blur_score, 2),
        "brightness": round(brightness, 2),
        "data": encoded.tobytes(),
    }


def compare_screenshots_cv(
    img_a_bytes: bytes,
    img_b_bytes: bytes,
    max_dimension: int = 1024,
    diff_threshold: int = 25,
) -> Dict[str, Any]:
    """
    Deterministically compares two user-provided screenshots via OpenCV without
    loading any VLM. Returns diff ratio and bounding regions of major changes.
    """
    validate_image_bytes(img_a_bytes)
    validate_image_bytes(img_b_bytes)
    import cv2
    import numpy as np

    a = cv2.imdecode(np.frombuffer(img_a_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
    b = cv2.imdecode(np.frombuffer(img_b_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
    if a is None or b is None:
        raise VisualValidationError("OpenCV could not decode one or both screenshots.")

    h = min(a.shape[0], b.shape[0], max_dimension)
    w = min(a.shape[1], b.shape[1], max_dimension)
    a_rs = cv2.resize(a, (max(1, w), max(1, h)))
    b_rs = cv2.resize(b, (max(1, w), max(1, h)))

    diff = cv2.absdiff(cv2.cvtColor(a_rs, cv2.COLOR_BGR2GRAY), cv2.cvtColor(b_rs, cv2.COLOR_BGR2GRAY))
    _, thresh = cv2.threshold(diff, diff_threshold, 255, cv2.THRESH_BINARY)
    changed_px = int(np.count_nonzero(thresh))
    total_px = max(1, thresh.size)
    diff_ratio = round(changed_px / float(total_px), 4)

    contours, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    regions = []
    for c in sorted(contours, key=cv2.contourArea, reverse=True)[:10]:
        area = cv2.contourArea(c)
        if area < 50:
            continue
        x, y, rw, rh = cv2.boundingRect(c)
        regions.append({"x": int(x), "y": int(y), "w": int(rw), "h": int(rh)})

    del diff, thresh, a_rs, b_rs, a, b
    return {
        "width": w,
        "height": h,
        "diff_ratio": diff_ratio,
        "changed_regions": regions,
        "identical": changed_px == 0,
    }


def sample_video_frames(
    video_path: str,
    interval_s: float = 1.0,
    max_frames: int = MAX_VIDEO_FRAMES,
    max_dimension: int = 1280,
) -> List[Tuple[float, bytes]]:
    """
    Samples bounded JPEG frames from a local video file without loading the
    entire video into memory. Releases decoder resources unconditionally.
    """
    if not video_path or not os.path.exists(video_path):
        raise VisualValidationError("Video file not found.")
    if os.path.getsize(video_path) > MAX_VIDEO_BYTES:
        raise VisualValidationError("Video exceeds maximum size limit (50 MB).")

    import cv2

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        cap.release()
        raise VisualValidationError("Unable to open or decode video file.")

    samples: List[Tuple[float, bytes]] = []
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        frame_step = max(1, int(round(fps * max(0.25, interval_s))))
        frame_idx = 0

        while len(samples) < max_frames:
            ret, frame = cap.read()
            if not ret:
                break
            if frame_idx % frame_step == 0:
                h, w = frame.shape[:2]
                if max(h, w) > max_dimension:
                    scale = max_dimension / float(max(h, w))
                    frame = cv2.resize(frame, (int(w * scale), int(h * scale)))
                ok, encoded = cv2.imencode(".jpg", frame)
                if ok:
                    ts = frame_idx / float(fps)
                    samples.append((round(ts, 2), encoded.tobytes()))
            frame_idx += 1
    finally:
        cap.release()

    return samples


class VisualIntelligenceEngine:
    """
    Authoritative Phase 5 visual analysis engine:
    - Validates inputs via magic bytes & dimension/pixel bounds.
    - Runs local OCR (macOS Vision framework) separately from vision inference.
    - Routes vision interpretation strictly through ModelRouter policy
      (local_only never falls back to cloud).
    - Cleans up all temporary files unconditionally.
    """

    def __init__(self, model_router: Optional[ModelRouter] = None, resource_policy_fn=None):
        self.model_router = model_router
        self._resource_policy_fn = resource_policy_fn or self._default_resource_policy

    @staticmethod
    def _default_resource_policy() -> Dict[str, Any]:
        try:
            from core.llm_engine.model_manager import get_local_model_manager
            return get_local_model_manager().resource_policy()
        except Exception:
            return {"allow_inference": True, "reason": None}

    def create_input(
        self,
        data: bytes,
        input_type: VisualInputType = VisualInputType.IMAGE,
        session_id: Optional[str] = None,
        source: str = "upload",
    ) -> VisualInput:
        mime, width, height = validate_image_bytes(data)
        return VisualInput(
            input_type=input_type,
            data=data,
            mime_type=mime,
            width=width,
            height=height,
            session_id=session_id,
            timestamp=time.time(),
            source=source,
        )

    def run_native_ocr(self, image_bytes: bytes, languages: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        """Runs local macOS Vision OCR on validated image bytes with guaranteed temp cleanup."""
        try:
            import Vision
            from Cocoa import NSURL
        except ImportError as exc:
            raise RuntimeError("Native macOS Vision framework unavailable.") from exc

        suffix = ".png"
        if image_bytes[:3] == b"\xff\xd8\xff":
            suffix = ".jpg"

        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tf:
                tf.write(image_bytes)
                tmp_path = tf.name

            url = NSURL.fileURLWithPath_(tmp_path)
            handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(url, None)
            detections: List[Dict[str, Any]] = []

            def _on_complete(request, error):
                if error:
                    return
                for obs in request.results() or []:
                    candidates = obs.topCandidates_(1)
                    if not candidates:
                        continue
                    top = candidates[0]
                    bbox = obs.boundingBox()
                    detections.append({
                        "text": str(top.string()),
                        "confidence": float(top.confidence()),
                        "x": float(bbox.origin.x),
                        "y": float(bbox.origin.y),
                        "w": float(bbox.size.width),
                        "h": float(bbox.size.height),
                    })

            req = Vision.VNRecognizeTextRequest.alloc().initWithCompletionHandler_(_on_complete)
            req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
            if languages:
                req.setRecognitionLanguages_(languages)

            ok, err = handler.performRequests_error_([req], None)
            if not ok:
                raise RuntimeError(f"Vision OCR failed: {err}")
            return detections
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

    async def analyze(self, request: VisualAnalysisRequest) -> VisualAnalysisResult:
        vi = request.visual_input
        result = VisualAnalysisResult(source_type=vi.input_type, timestamp=vi.timestamp)

        # 1. Local OCR (separate from model interpretation)
        if request.run_ocr:
            try:
                detections = self.run_native_ocr(vi.data, languages=request.languages)
                result.ocr_detections = detections
                result.ocr_text = "\n".join(d["text"] for d in detections if d.get("text"))
            except Exception as exc:
                logger.debug("Visual OCR unavailable: %s", type(exc).__name__)
                if not request.run_vision_model:
                    result.error = f"OCR failed: {type(exc).__name__}"

        # 2. Policy-gated Vision Model inference via ModelRouter (paused under serious thermal pressure)
        if request.run_vision_model:
            policy = self._resource_policy_fn() or {}
            if not policy.get("allow_inference", True):
                result.error = policy.get("reason") or "Vision model paused due to thermal pressure."
                return result
            if self.model_router is None:
                if not result.ocr_text:
                    result.error = "No vision model provider is configured."
                return result
            try:
                provider = self.model_router.select(
                    capability=ModelCapability.VISION,
                    allow_fallback=True,
                )
                b64 = base64.b64encode(vi.data).decode("ascii")
                model_req = ModelRequest(
                    prompt=request.prompt,
                    capability=ModelCapability.VISION,
                    image_base64=b64,
                    timeout_s=request.timeout_s,
                )
                resp = await provider.analyze_image(model_req)
                result.description = resp.text
                result.provider = resp.provider
            except OfflineModeError:
                result.error = "Cloud vision blocked because MAX is in local_only mode."
            except ProviderUnavailableError:
                result.error = "No permitted vision provider is currently available."
            except Exception as exc:
                logger.error("Vision inference error: %s", type(exc).__name__)
                result.error = f"Vision analysis failed: {type(exc).__name__}"

        return result

    def build_context(self, result: VisualAnalysisResult) -> VisualContext:
        return VisualContext(
            source_type=result.source_type.value,
            timestamp=result.timestamp,
            ocr_text=result.ocr_text,
            summary=result.description or "",
            provider=result.provider,
        )
