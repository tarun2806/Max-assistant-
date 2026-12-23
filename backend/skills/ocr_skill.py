import logging
import os
from typing import Any, Dict, List

from core.agent_bus import AgentBus
from core.capabilities import capability_manager
from core.security_manager import SecurityManager

try:
    import Vision
    from Cocoa import NSURL
    HAS_NATIVE_VISION = True
except ImportError:
    HAS_NATIVE_VISION = False

logger = logging.getLogger("OCR_SKILL")


class OCRSkill:
    """
    MAX OS OCR Skill.
    Extracts visible text from validated local images using macOS Vision framework
    (`topCandidates_(1)` API with confidence and bounding boxes).
    """

    def __init__(self, bus: AgentBus):
        self.bus = bus
        self.bus.subscribe("PERFORM_OCR", self.handle_ocr)

        capability_manager.register(
            "perform_ocr",
            "Extracts text from an image or scanned document.",
            {"image_path": "Absolute path to the image file"},
            "PERFORM_OCR",
        )

    def handle_ocr(self, payload: Dict[str, Any]):
        image_path = payload.get("image_path")
        request_id = payload.get("request_id")
        if not image_path:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "I couldn't find the image to process, Sir.",
                "request_id": request_id,
            })
            return

        full_path = os.path.expanduser(str(image_path))
        if not SecurityManager.validate_path(full_path, "read"):
            logger.warning("Security Block: Denied OCR read access to %s", full_path)
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Security protocols prevent me from reading that image path, Sir.",
                "error": "access_denied",
                "request_id": request_id,
            })
            return

        if not os.path.exists(full_path):
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "I couldn't find the image to process, Sir.",
                "request_id": request_id,
            })
            return

        if not HAS_NATIVE_VISION:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "OCR capability is unavailable on this platform (Vision framework missing).",
                "error": "ocr_unavailable",
                "request_id": request_id,
            })
            return

        try:
            languages = payload.get("languages")
            detections = self._perform_native_ocr(full_path, languages=languages)
            if not detections:
                response_text = "I couldn't detect any text in that image, Sir."
                text_content = ""
            else:
                text_content = "\n".join(d["text"] for d in detections)
                response_text = f"I've extracted the following text from the image:\n\n{text_content}"

            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": response_text,
                "data": {
                    "extracted_text": text_content,
                    "detections": detections,
                },
                "request_id": request_id,
            })
        except Exception as e:
            logger.error("OCR Error: %s", type(e).__name__)
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"An error occurred during OCR: {e}",
                "error": "ocr_failed",
                "request_id": request_id,
            })

    def _perform_native_ocr(
        self,
        image_path: str,
        languages: List[str] | None = None,
    ) -> List[Dict[str, Any]]:
        if not HAS_NATIVE_VISION:
            raise RuntimeError("Native macOS Vision framework unavailable.")

        input_url = NSURL.fileURLWithPath_(image_path)
        request_handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(input_url, None)
        results: List[Dict[str, Any]] = []

        def completion_handler(request, error):
            if error:
                return
            observations = request.results()
            if not observations:
                return
            for observation in observations:
                top_candidates = observation.topCandidates_(1)
                if not top_candidates:
                    continue
                candidate = top_candidates[0]
                bbox = observation.boundingBox()
                results.append({
                    "text": str(candidate.string()),
                    "confidence": float(candidate.confidence()),
                    "x": float(bbox.origin.x),
                    "y": float(bbox.origin.y),
                    "w": float(bbox.size.width),
                    "h": float(bbox.size.height),
                })

        request = Vision.VNRecognizeTextRequest.alloc().initWithCompletionHandler_(completion_handler)
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        if languages:
            request.setRecognitionLanguages_(languages)

        success, error = request_handler.performRequests_error_([request], None)
        if not success:
            raise RuntimeError(str(error))
        return results
