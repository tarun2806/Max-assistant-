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

    def __init__(self, model_router: Optional[ModelRouter] = None):
        self.model_router = model_router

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

        # 2. Policy-gated Vision Model inference via ModelRouter
        if request.run_vision_model:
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
