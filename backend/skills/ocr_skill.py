import logging
import os
from typing import Dict, Any
from core.agent_bus import AgentBus
from core.security_manager import SecurityManager

from core.capabilities import capability_manager

# Try to import native Mac Vision via pyobjc
try:
    import Quartz
    import Vision
    from Cocoa import NSURL
    HAS_NATIVE_VISION = True
except ImportError:
    HAS_NATIVE_VISION = False

logger = logging.getLogger("OCR_SKILL")

class OCRSkill:
    """
    MAX OS v4.5 OCR Skill
    Responsibility: Extract text from images using native Mac Vision framework.
    """
    def __init__(self, bus: AgentBus):
        self.bus = bus
        self.bus.subscribe("PERFORM_OCR", self.handle_ocr)
        
        # 🧩 Register Strategic Capabilities
        capability_manager.register(
            "perform_ocr",
            "Extracts text from an image or scanned document.",
            {"image_path": "Absolute path to the image file"},
            "PERFORM_OCR"
        )

    def handle_ocr(self, payload: Dict[str, Any]):
        image_path = payload.get("image_path")
        request_id = payload.get("request_id")
        if not image_path:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "I couldn't find the image to process, Sir.",
                "request_id": request_id
            })
            return
        full_path = os.path.expanduser(str(image_path))
        if not SecurityManager.validate_path(full_path, "read"):
            logger.warning("Security Block: Denied OCR read access to %s", full_path)
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "Security protocols prevent me from reading that image path, Sir.",
                "error": "access_denied",
                "request_id": request_id
            })
            return
        if not os.path.exists(full_path):
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "I couldn't find the image to process, Sir.",
                "request_id": request_id
            })
            return
        image_path = full_path
        logger.info(f"👁️ OCR: Processing {image_path}")

        if not HAS_NATIVE_VISION:
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": "OCR capability is restricted on this architecture (Vision framework missing).",
                "request_id": request_id
            })
            return

        try:
            detections = self._perform_native_ocr(image_path)
            
            if not detections:
                response_text = "I couldn't detect any text in that image, Sir."
                text_content = ""
            else:
                text_content = "\n".join([d['text'] for d in detections])
                response_text = f"I've extracted the following text from the image:\n\n{text_content}"

            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": response_text,
                "data": {
                    "extracted_text": text_content,
                    "detections": detections
                },
                "request_id": request_id
            })

        except Exception as e:
            logger.error(f"❌ OCR Error: {e}")
            self.bus.emit("AGENT_RESPONSE_COMPLETE", {
                "text": f"An error occurred during OCR: {str(e)}",
                "request_id": request_id
            })

    def _perform_native_ocr(self, image_path: str) -> List[Dict[str, Any]]:
        input_url = NSURL.fileURLWithPath_(image_path)
        request_handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(input_url, None)
        
        results = []
        
        def completion_handler(request, error):
            if error: return
            observations = request.results()
            if observations:
                for observation in observations:
                    # observation is a VNRecognizedTextObservation
                    top_candidates = observation.topRecognizedStrings_(1)
                    if top_candidates:
                        text = top_candidates[0]
                        # Get bounding box (normalized coordinates)
                        bbox = observation.boundingBox()
                        results.append({
                            "text": text,
                            "x": bbox.origin.x,
                            "y": bbox.origin.y,
                            "w": bbox.size.width,
                            "h": bbox.size.height
                        })

        request = Vision.VNRecognizeTextRequest.alloc().initWithCompletionHandler_(completion_handler)
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        
        success, error = request_handler.performRequests_error_([request], None)
        if not success:
            raise Exception(str(error))
            
        return results
