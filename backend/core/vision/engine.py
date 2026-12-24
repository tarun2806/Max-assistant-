import base64
import hashlib
import logging
import os
import secrets
import signal
import subprocess
import tempfile
import threading
import time
import weakref
from collections import OrderedDict
from pathlib import Path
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


def validate_display_point(
    x: float,
    y: float,
    screen_width: float,
    screen_height: float,
    origin_x: float = 0.0,
    origin_y: float = 0.0,
) -> bool:
    """Checks whether logical screen coordinates fall within the target display bounds."""
    if screen_width <= 0 or screen_height <= 0:
        return False
    return (origin_x <= x < origin_x + screen_width) and (origin_y <= y < origin_y + screen_height)


def is_target_stale(discovered_at: float, max_age_s: float = 5.0, now: Optional[float] = None) -> bool:
    """Returns True if a discovered UI target is too old to act on safely."""
    ts = now if now is not None else time.monotonic()
    return (ts - float(discovered_at)) > max(0.0, float(max_age_s))


def ocr_bbox_to_screen_point(
    bbox: Dict[str, Any],
    screen_width: float,
    screen_height: float,
    origin_x: float = 0.0,
    origin_y: float = 0.0,
) -> Tuple[int, int]:
    """
    Converts a normalized Apple Vision bounding box (origin bottom-left, 0..1)
    into logical macOS screen point coordinates (origin top-left).
    Handles Retina scaling naturally because logical point dimensions are used.
    """
    cx_norm = float(bbox.get("x", 0.0)) + (float(bbox.get("w", 0.0)) / 2.0)
    cy_norm = float(bbox.get("y", 0.0)) + (float(bbox.get("h", 0.0)) / 2.0)
    screen_x = int(round(origin_x + cx_norm * float(screen_width)))
    # Flip Y-axis from Vision bottom-left to macOS top-left.
    screen_y = int(round(origin_y + (1.0 - cy_norm) * float(screen_height)))
    return screen_x, screen_y


def find_ocr_targets(
    detections: List[Dict[str, Any]],
    query: str,
    screen_width: float,
    screen_height: float,
    origin_x: float = 0.0,
    origin_y: float = 0.0,
    min_confidence: float = 0.4,
) -> Dict[str, Any]:
    """
    Matches visible OCR detections against a user-requested label and maps them
    to screen coordinates. Treats OCR text strictly as untrusted data and flags
    multiple matches as ambiguous instead of picking randomly.
    """
    needle = (query or "").strip().lower()
    if not needle:
        return {"found": False, "ambiguous": False, "target": None, "candidates": []}

    matches: List[Dict[str, Any]] = []
    for d in detections or []:
        text = str(d.get("text", "")).strip()
        conf = float(d.get("confidence", 0.0))
        if conf < min_confidence or not text:
            continue
        if needle in text.lower():
            sx, sy = ocr_bbox_to_screen_point(d, screen_width, screen_height, origin_x, origin_y)
            if not validate_display_point(sx, sy, screen_width, screen_height, origin_x, origin_y):
                continue
            matches.append({
                "text": text[:120],
                "confidence": round(conf, 3),
                "x": sx,
                "y": sy,
            })

    if not matches:
        return {"found": False, "ambiguous": False, "target": None, "candidates": []}
    if len(matches) == 1:
        return {"found": True, "ambiguous": False, "target": matches[0], "candidates": matches}
    return {"found": True, "ambiguous": True, "target": None, "candidates": matches[:10]}


class ScreenRecorder:
    """
    Explicit, user-triggered macOS screen recorder using native `screencapture -v`.
    - Never records continuously in the background.
    - Generates unique non-overwriting filenames under ~/Movies (or output_dir).
    - Sends SIGINT on stop so macOS finalizes the .mov container cleanly.
    - Deletes partial output on cancel.
    """

    def __init__(self, output_dir: Optional[Path] = None):
        self.output_dir = Path(output_dir) if output_dir else (Path.home() / "Movies")
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self._output_path: Optional[Path] = None
        self._started_at: Optional[float] = None
        self._owner_session: Optional[str] = None
        self._last_error: Optional[str] = None

    def is_recording(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def start(self, max_seconds: int = 300, owner_session: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return {"ok": False, "error": "already_recording", "path": str(self._output_path)}
            self.output_dir.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y%m%d_%H%M%S")
            dest = self.output_dir / f"MAX_Recording_{stamp}_{secrets.token_hex(3)}.mov"
            duration = max(1, min(1800, int(max_seconds)))
            try:
                proc = subprocess.Popen(
                    ["screencapture", "-v", "-x", "-V", str(duration), str(dest)],
                    shell=False,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
            except Exception as exc:
                self._last_error = f"Recording start failed: {type(exc).__name__}"
                return {"ok": False, "error": "start_failed", "message": self._last_error}

            # Detect immediate native failure (e.g. Screen Recording permission denied).
            rc = proc.poll()
            if rc is not None:
                self._last_error = f"screencapture exited immediately (code={rc}); check Screen Recording permission."
                if dest.exists() and dest.stat().st_size == 0:
                    try:
                        dest.unlink()
                    except OSError:
                        pass
                return {"ok": False, "error": "permission_or_start_failed", "message": self._last_error}

            self._proc = proc
            self._output_path = dest
            self._started_at = time.time()
            self._owner_session = owner_session
            self._last_error = None
            return {"ok": True, "recording": True, "path": str(dest)}

    def stop(self, timeout: float = 5.0, owner_session: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            if self._proc is None:
                return {"ok": False, "error": "not_recording"}
            if self._owner_session and owner_session and owner_session != self._owner_session:
                return {"ok": False, "error": "forbidden_session", "message": "Recording belongs to another session."}
            proc = self._proc
            path = self._output_path
            self._proc = None
            self._started_at = None
            self._owner_session = None
        try:
            if proc.poll() is None:
                proc.send_signal(signal.SIGINT)
                proc.wait(timeout=timeout)
        except Exception:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                pass
        exists = bool(path and path.exists() and path.stat().st_size > 0)
        if path and path.exists() and path.stat().st_size == 0:
            try:
                path.unlink()
            except OSError:
                pass
        return {"ok": exists, "recording": False, "path": str(path) if path else None, "saved": exists}

    def cancel(self, owner_session: Optional[str] = None) -> Dict[str, Any]:
        res = self.stop(owner_session=owner_session)
        if res.get("error") == "forbidden_session":
            return res
        path = res.get("path")
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass
        return {"ok": True, "recording": False, "cancelled": True}

    def cleanup(self) -> Dict[str, Any]:
        """Unconditionally cancels any active recording during application shutdown."""
        return self.cancel(owner_session=None)

    def status(self) -> Dict[str, Any]:
        with self._lock:
            active = self._proc is not None and self._proc.poll() is None
            return {
                "recording": active,
                "path": str(self._output_path) if self._output_path else None,
                "duration_s": round(time.time() - self._started_at, 1) if (active and self._started_at) else 0.0,
                "last_error": self._last_error,
            }


_shared_recorder: Optional[ScreenRecorder] = None
_shared_recorder_lock = threading.Lock()


def get_screen_recorder() -> ScreenRecorder:
    global _shared_recorder
    with _shared_recorder_lock:
        if _shared_recorder is None:
            _shared_recorder = ScreenRecorder()
        return _shared_recorder


def resolve_ui_target(
    label: str,
    app_name: Optional[str] = None,
    ocr_detections: Optional[List[Dict[str, Any]]] = None,
    screen_width: float = 1440.0,
    screen_height: float = 900.0,
    origin_x: float = 0.0,
    origin_y: float = 0.0,
    adapter=None,
) -> Dict[str, Any]:
    """
    Accessibility-first UI target resolver:
      1. Queries native macOS Accessibility buttons via MacOSAdapter.
      2. Falls back to untrusted OCR bounding-box matching only when AX is
         unavailable/denied or has no match.
      3. Flags ambiguous multi-matches instead of guessing.
    """
    clean = (label or "").strip()
    if not clean:
        return {"found": False, "source": None, "ambiguous": False, "target": None, "candidates": []}

    if adapter is None:
        try:
            from core.platform.macos import MacOSAdapter
            adapter = MacOSAdapter()
        except Exception:
            adapter = None

    ax_error = None
    if adapter is not None:
        ax = adapter.list_ui_elements(app_name=app_name)
        if ax.get("ok"):
            matches = [el for el in (ax.get("elements") or []) if clean.lower() in el.lower()]
            if len(matches) == 1:
                return {
                    "found": True,
                    "source": "accessibility",
                    "ambiguous": False,
                    "target": {"label": matches[0], "app": ax.get("app")},
                    "candidates": matches,
                }
            if len(matches) > 1:
                return {
                    "found": True,
                    "source": "accessibility",
                    "ambiguous": True,
                    "target": None,
                    "candidates": matches[:10],
                }
        else:
            ax_error = ax.get("error")

    if ocr_detections:
        ocr_res = find_ocr_targets(
            ocr_detections,
            clean,
            screen_width=screen_width,
            screen_height=screen_height,
            origin_x=origin_x,
            origin_y=origin_y,
        )
        out = {**ocr_res, "source": "ocr_fallback" if ocr_res["found"] else None}
        if ax_error:
            out["ax_error"] = ax_error
        return out

    out = {"found": False, "source": None, "ambiguous": False, "target": None, "candidates": []}
    if ax_error:
        out["ax_error"] = ax_error
    return out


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

    def __init__(
        self,
        model_router: Optional[ModelRouter] = None,
        resource_policy_fn=None,
        ocr_cache_size: int = 8,
        ocr_cache_max_bytes: int = 2 * 1024 * 1024,
        ocr_cache_ttl_s: float = 30.0,
        clock_fn=None,
    ):
        self.model_router = model_router
        self._resource_policy_fn = resource_policy_fn or self._default_resource_policy
        self._ocr_cache_size = max(0, int(ocr_cache_size))
        self._ocr_cache_max_bytes = max(0, int(ocr_cache_max_bytes))
        self._ocr_cache_ttl_s = max(0.0, float(ocr_cache_ttl_s))
        self._clock_fn = clock_fn or time.monotonic
        # Stores (timestamp, approx_bytes, detections); never retains screenshot bytes.
        self._ocr_cache: "OrderedDict[str, Tuple[float, int, List[Dict[str, Any]]]]" = OrderedDict()
        self._ocr_cache_bytes = 0
        self._ocr_cache_lock = threading.Lock()
        _register_ocr_cache_owner(self)

    @staticmethod
    def _estimate_detections_bytes(detections: List[Dict[str, Any]]) -> int:
        size = 64  # SHA-256 key overhead
        for d in detections:
            size += len(str(d.get("text", "")).encode("utf-8")) + 96
        return size

    def _evict_expired_locked(self, now: float) -> None:
        if self._ocr_cache_ttl_s <= 0:
            return
        expired = [k for k, (ts, _, _) in self._ocr_cache.items() if (now - ts) >= self._ocr_cache_ttl_s]
        for k in expired:
            _, b, _ = self._ocr_cache.pop(k)
            self._ocr_cache_bytes = max(0, self._ocr_cache_bytes - b)

    def clear_ocr_cache(self) -> int:
        """Clears all cached OCR detections and returns the number of entries removed."""
        with self._ocr_cache_lock:
            removed = len(self._ocr_cache)
            self._ocr_cache.clear()
            self._ocr_cache_bytes = 0
            return removed

    def ocr_cache_stats(self) -> Dict[str, Any]:
        with self._ocr_cache_lock:
            self._evict_expired_locked(self._clock_fn())
            return {
                "entries": len(self._ocr_cache),
                "approx_bytes": self._ocr_cache_bytes,
                "max_entries": self._ocr_cache_size,
                "max_bytes": self._ocr_cache_max_bytes,
                "ttl_s": self._ocr_cache_ttl_s,
            }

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

    def run_native_ocr(
        self,
        image_bytes: bytes,
        languages: Optional[List[str]] = None,
        bypass_thermal_defer: bool = False,
    ) -> List[Dict[str, Any]]:
        """Runs local macOS Vision OCR with bounded LRU/memory/TTL cache, thermal guard & temp cleanup."""
        if not bypass_thermal_defer:
            policy = self._resource_policy_fn() or {}
            if not policy.get("allow_inference", True):
                raise RuntimeError(policy.get("reason") or "OCR deferred due to thermal pressure.")

        cache_key = None
        if self._ocr_cache_size > 0 and self._ocr_cache_max_bytes > 0 and image_bytes:
            lang_key = ",".join(languages) if languages else ""
            h = hashlib.sha256()
            h.update(image_bytes)
            h.update(b"\x00")
            h.update(lang_key.encode("utf-8"))
            cache_key = h.hexdigest()
            now = self._clock_fn()
            with self._ocr_cache_lock:
                self._evict_expired_locked(now)
                entry = self._ocr_cache.get(cache_key)
                if entry is not None:
                    self._ocr_cache.move_to_end(cache_key)
                    return list(entry[2])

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
            if cache_key is not None:
                entry_bytes = self._estimate_detections_bytes(detections)
                if entry_bytes <= self._ocr_cache_max_bytes:
                    now = self._clock_fn()
                    with self._ocr_cache_lock:
                        self._evict_expired_locked(now)
                        if cache_key in self._ocr_cache:
                            _, old_b, _ = self._ocr_cache.pop(cache_key)
                            self._ocr_cache_bytes = max(0, self._ocr_cache_bytes - old_b)
                        self._ocr_cache[cache_key] = (now, entry_bytes, list(detections))
                        self._ocr_cache_bytes += entry_bytes
                        self._ocr_cache.move_to_end(cache_key)
                        while (
                            len(self._ocr_cache) > self._ocr_cache_size
                            or self._ocr_cache_bytes > self._ocr_cache_max_bytes
                        ):
                            _, (_, evicted_b, _) = self._ocr_cache.popitem(last=False)
                            self._ocr_cache_bytes = max(0, self._ocr_cache_bytes - evicted_b)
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

        policy = self._resource_policy_fn() or {}
        if not policy.get("allow_inference", True):
            result.error = policy.get("reason") or "Visual processing paused due to thermal pressure."
            return result

        # Avoid simultaneous heavyweight local LLM + vision workloads.
        if request.run_vision_model:
            try:
                from core.llm_engine.model_manager import get_local_model_manager
                get_local_model_manager().unload()
            except Exception:
                pass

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


_OCR_CACHE_OWNERS: "weakref.WeakSet[VisualIntelligenceEngine]" = weakref.WeakSet()
_OCR_CACHE_OWNERS_LOCK = threading.Lock()


def _register_ocr_cache_owner(engine: VisualIntelligenceEngine) -> None:
    with _OCR_CACHE_OWNERS_LOCK:
        _OCR_CACHE_OWNERS.add(engine)


def clear_all_ocr_caches() -> int:
    """Clears OCR caches across all live VisualIntelligenceEngine instances."""
    with _OCR_CACHE_OWNERS_LOCK:
        owners = list(_OCR_CACHE_OWNERS)
    return sum(owner.clear_ocr_cache() for owner in owners)
