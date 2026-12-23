import io
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image

MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_IMAGE_DIMENSION = 4096
MAX_IMAGE_PIXELS = 16_000_000  # 16 MP decompression-bomb cap

ALLOWED_IMAGE_MIMES = frozenset({"image/jpeg", "image/png", "image/webp"})


class VisualError(RuntimeError):
    """Base error for visual processing failures."""


class VisualValidationError(VisualError):
    """Raised when visual input fails magic-byte, size, dimension, or decode checks."""


class VisualInputType(str, Enum):
    IMAGE = "image"
    SCREENSHOT = "screenshot"
    CAMERA_FRAME = "camera_frame"
    VIDEO = "video"


@dataclass
class VisualInput:
    input_type: VisualInputType
    data: bytes
    mime_type: str
    width: int
    height: int
    session_id: Optional[str] = None
    timestamp: float = field(default_factory=time.time)
    source: str = "upload"


@dataclass
class VisualAnalysisRequest:
    visual_input: VisualInput
    prompt: str = "Describe what you see accurately."
    run_ocr: bool = True
    run_vision_model: bool = True
    languages: Optional[List[str]] = None
    timeout_s: float = 30.0


@dataclass
class VisualAnalysisResult:
    source_type: VisualInputType
    timestamp: float
    ocr_text: str = ""
    ocr_detections: List[Dict[str, Any]] = field(default_factory=list)
    description: Optional[str] = None
    provider: Optional[str] = None
    error: Optional[str] = None
    observations: List[str] = field(default_factory=list)


@dataclass
class VisualContext:
    """Bounded visual summary suitable for injection into the Phase 3 pipeline."""
    source_type: str
    timestamp: float
    ocr_text: str = ""
    summary: str = ""
    provider: Optional[str] = None

    def to_prompt_snippet(self, max_chars: int = 2000) -> str:
        parts = [f"[VISUAL OBSERVATION | source={self.source_type}]"]
        if self.summary:
            parts.append(f"Visual description: {self.summary}")
        if self.ocr_text:
            parts.append(f"Extracted visible text (OCR): {self.ocr_text}")
        combined = "\n".join(parts)
        return combined[:max_chars]


class VisualProvider(ABC):
    """Interface for visual understanding providers (local or optional cloud)."""

    @abstractmethod
    async def analyze(self, visual_input: VisualInput, prompt: str, timeout_s: float = 30.0) -> Tuple[str, str]:
        """Returns (description, provider_name)."""


def detect_image_mime(data: bytes) -> Optional[str]:
    """Detects image MIME type strictly from file magic bytes (never extension)."""
    if not data or len(data) < 12:
        return None
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def validate_image_bytes(
    data: bytes,
    max_bytes: int = MAX_IMAGE_BYTES,
    max_dimension: int = MAX_IMAGE_DIMENSION,
    max_pixels: int = MAX_IMAGE_PIXELS,
) -> Tuple[str, int, int]:
    """
    Validates image bytes by magic header, byte cap, decode integrity,
    dimension bounds, and pixel count (protects against decompression bombs).
    Returns (mime_type, width, height).
    """
    if not data:
        raise VisualValidationError("Image data is empty.")
    if len(data) > max_bytes:
        raise VisualValidationError(f"Image exceeds maximum size limit ({max_bytes} bytes).")

    mime = detect_image_mime(data)
    if mime not in ALLOWED_IMAGE_MIMES:
        raise VisualValidationError("Unsupported or spoofed image format. Allowed: JPEG, PNG, WebP.")

    old_max = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = max_pixels
    try:
        with Image.open(io.BytesIO(data)) as img:
            width, height = img.size
            if width <= 0 or height <= 0:
                raise VisualValidationError("Image has invalid dimensions.")
            if width > max_dimension or height > max_dimension:
                raise VisualValidationError(
                    f"Image dimensions ({width}x{height}) exceed limit ({max_dimension}px)."
                )
            if width * height > max_pixels:
                raise VisualValidationError("Image pixel count exceeds safety limit.")
            img.verify()
        return mime, width, height
    except VisualValidationError:
        raise
    except Image.DecompressionBombError as exc:
        raise VisualValidationError("Image rejected: potential decompression bomb.") from exc
    except Exception as exc:
        raise VisualValidationError(f"Corrupt or unreadable image: {type(exc).__name__}") from exc
    finally:
        Image.MAX_IMAGE_PIXELS = old_max
