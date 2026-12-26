from __future__ import annotations

import hashlib
import logging
import os
import struct
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import psutil

logger = logging.getLogger("LOCAL_MODEL_MANAGER")

GGUF_MAGIC = b"GGUF"
DEFAULT_CONTEXT_TOKENS = 2048
MAX_CONTEXT_TOKENS = 4096
DEFAULT_IDLE_UNLOAD_S = 90.0  # 60-120s inactivity unload window
DEFAULT_THREADS_AC = 4
DEFAULT_THREADS_BATTERY = 2
DEFAULT_MAX_TOKENS_AC = 512
DEFAULT_MAX_TOKENS_BATTERY = 256
DEFAULT_WEIGHTS_MULTIPLIER = 1.45  # Quantized weights + runtime/mmap expansion
DEFAULT_KV_CACHE_AT_4K_BYTES = 512 * 1024 * 1024  # 512 MiB KV cache @ 4096 ctx
DEFAULT_GEN_OVERHEAD_BYTES = 256 * 1024 * 1024    # 256 MiB load/generation peak buffer
DEFAULT_SYSTEM_HEADROOM_BYTES = 512 * 1024 * 1024 # 512 MiB macOS headroom
DEFAULT_MAX_SWAP_PCT = 90.0
SERIOUS_THERMAL_LEVELS = frozenset({"serious", "critical", "high", "trapping", "sleeping"})
# 1.5B is the sole default automatic reasoning model; 3B is optional and explicit-only.
PREFERRED_MODELS = ("Qwen2.5-1.5B-Instruct-Q4_K_M.gguf",)
OPTIONAL_EXPLICIT_MODELS = frozenset({"Qwen2.5-3B-Instruct-Q4_K_M.gguf"})


class ModelManagerError(RuntimeError):
    """Base error for local GGUF model management."""


class ModelNotFoundError(ModelManagerError):
    """Raised when no valid GGUF model is installed."""


class InvalidModelError(ModelManagerError):
    """Raised when a model file fails GGUF header or checksum validation."""


class InsufficientMemoryError(ModelManagerError):
    """Raised when available system RAM is too low to load the requested model safely."""


class RuntimeUnavailableError(ModelManagerError):
    """Raised when llama-cpp-python is not installed or cannot be imported."""


class ThermalPressureError(ModelManagerError):
    """Raised when serious/critical thermal pressure pauses new local inference."""


def default_models_dir() -> Path:
    override = os.getenv("MAX_MODELS_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / "Library" / "Application Support" / "MAX" / "models"


def is_valid_gguf_file(path: Path) -> tuple[bool, str]:
    """Validates GGUF magic bytes and format version (1..3) without loading model weights."""
    if not path.exists() or not path.is_file():
        return False, "File does not exist."
    try:
        if path.stat().st_size < 24:
            return False, "File is too small to be a valid GGUF model."
        with path.open("rb") as f:
            magic = f.read(4)
            if magic != GGUF_MAGIC:
                return False, "Invalid GGUF magic bytes."
            ver_bytes = f.read(4)
            version = struct.unpack("<I", ver_bytes)[0]
            if version not in (1, 2, 3):
                return False, f"Unsupported GGUF version: {version}."
        return True, ""
    except OSError as exc:
        return False, f"Unable to read model file: {type(exc).__name__}"


def compute_sha256(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


@dataclass(frozen=True)
class ModelDescriptor:
    name: str
    path: Path
    size_bytes: int
    valid_gguf: bool
    validation_error: Optional[str] = None


class LocalModelManager:
    """
    Safe lifecycle manager for a single CPU-quantized GGUF LLM on 8 GB Intel Macs.
    - Stores models outside MAX.app (~/Library/Application Support/MAX/models/).
    - Never downloads models automatically on startup.
    - Enforces 4K context cap, RAM headroom check, lazy loading, and idle unloading.
    """

    def __init__(
        self,
        models_dir: Optional[Path] = None,
        context_limit: int = DEFAULT_CONTEXT_TOKENS,
        idle_unload_s: float = DEFAULT_IDLE_UNLOAD_S,
        loader_fn: Optional[Callable[[Path, int], Any]] = None,
        available_ram_fn: Optional[Callable[[], int]] = None,
        runtime_check_fn: Optional[Callable[[], bool]] = None,
        swap_pct_fn: Optional[Callable[[], Optional[float]]] = None,
        system_snapshot_fn: Optional[Callable[[], Dict[str, Any]]] = None,
        threads_ac: int = DEFAULT_THREADS_AC,
        threads_battery: int = DEFAULT_THREADS_BATTERY,
    ):
        env_ctx = os.getenv("MAX_LOCAL_CTX", "").strip()
        resolved_ctx = int(env_ctx) if env_ctx.isdigit() else int(context_limit)
        env_idle = os.getenv("MAX_IDLE_UNLOAD_S", "").strip()
        resolved_idle = float(env_idle) if env_idle else float(idle_unload_s)
        self.models_dir = Path(models_dir) if models_dir else default_models_dir()
        self.context_limit = max(512, min(MAX_CONTEXT_TOKENS, resolved_ctx))
        self.idle_unload_s = max(10.0, min(600.0, resolved_idle))
        self.threads_ac = max(1, min(4, int(threads_ac)))
        self.threads_battery = max(1, min(4, int(threads_battery)))
        self._loader_fn = loader_fn
        self._available_ram_fn = available_ram_fn or (lambda: int(psutil.virtual_memory().available))
        self._runtime_check_fn = runtime_check_fn
        self._swap_pct_fn = swap_pct_fn or self._default_swap_pct
        self._system_snapshot_fn = system_snapshot_fn or self._default_system_snapshot

        self._lock = threading.Lock()
        self._model: Any = None
        self._loaded_name: Optional[str] = None
        self._loaded_path: Optional[Path] = None
        self._last_used_ts: float = 0.0
        self._last_error: Optional[str] = None
        self._inference_status: str = "idle"
        self._in_flight: bool = False
        self._pending_unload: bool = False

    @staticmethod
    def _default_system_snapshot() -> Dict[str, Any]:
        try:
            from core.system_intel.service import get_system_intelligence
            return get_system_intelligence().get_overview(force=False)
        except Exception:
            return {}

    def resource_policy(self) -> Dict[str, Any]:
        """
        Derives battery- and thermal-aware inference settings from the cached
        SystemIntelligenceService snapshot (zero aggressive polling).
        """
        snap = self._system_snapshot_fn() or {}
        hw = snap.get("hardware") or {}
        batt = hw.get("battery") or {}
        therm = hw.get("thermal") or {}
        cpu = hw.get("cpu") or {}

        power_source = batt.get("power_source") or "unknown"
        thermal_level = (therm.get("warning_level") or "unavailable").lower()
        cpu_percent = cpu.get("percent")
        on_battery = (power_source == "Battery")

        if thermal_level in SERIOUS_THERMAL_LEVELS:
            return {
                "allow_inference": False,
                "throttled": True,
                "reason": f"Thermal pressure is '{thermal_level}'; new local inference is paused.",
                "power_source": power_source,
                "thermal_status": thermal_level,
                "cpu_percent": cpu_percent,
                "n_threads": self.threads_battery,
                "max_tokens": DEFAULT_MAX_TOKENS_BATTERY,
            }

        if on_battery:
            return {
                "allow_inference": True,
                "throttled": True,
                "reason": "Running on battery power; conservative thread and token limits active.",
                "power_source": power_source,
                "thermal_status": thermal_level,
                "cpu_percent": cpu_percent,
                "n_threads": self.threads_battery,
                "max_tokens": DEFAULT_MAX_TOKENS_BATTERY,
            }

        return {
            "allow_inference": True,
            "throttled": False,
            "reason": None,
            "power_source": power_source,
            "thermal_status": thermal_level,
            "cpu_percent": cpu_percent,
            "n_threads": self.threads_ac,
            "max_tokens": DEFAULT_MAX_TOKENS_AC,
        }

    def runtime_available(self) -> bool:
        if self._runtime_check_fn is not None:
            return bool(self._runtime_check_fn())
        if self._loader_fn is not None:
            return True
        try:
            import llama_cpp  # noqa: F401
            return True
        except ImportError:
            return False

    def discover_models(self) -> List[ModelDescriptor]:
        if not self.models_dir.exists() or not self.models_dir.is_dir():
            return []
        found: List[ModelDescriptor] = []
        for entry in sorted(self.models_dir.glob("*.gguf")):
            valid, err = is_valid_gguf_file(entry)
            try:
                size = entry.stat().st_size
            except OSError:
                size = 0
            found.append(ModelDescriptor(
                name=entry.name,
                path=entry,
                size_bytes=size,
                valid_gguf=valid,
                validation_error=err or None,
            ))
        return found

    @staticmethod
    def _default_swap_pct() -> Optional[float]:
        try:
            sm = psutil.swap_memory()
            if sm.total and sm.total >= 1024 * 1024 * 1024:
                return float(sm.percent)
            return None
        except Exception:
            return None

    def _ranked_candidates(self, model_name: Optional[str] = None) -> tuple[List[ModelDescriptor], bool]:
        """Returns (ordered valid candidates, is_explicit_selection)."""
        models = [m for m in self.discover_models() if m.valid_gguf]
        if not models:
            return [], bool(model_name or os.getenv("MAX_LOCAL_MODEL", "").strip())

        explicit = (model_name or os.getenv("MAX_LOCAL_MODEL", "")).strip()
        if explicit:
            matched = [m for m in models if m.name == explicit]
            return matched, True

        ordered: List[ModelDescriptor] = []
        seen = set()
        # Automatic selection must never upgrade to optional explicit-only models (e.g. 3B).
        auto_models = [m for m in models if m.name not in OPTIONAL_EXPLICIT_MODELS]
        for preferred in PREFERRED_MODELS:
            for m in auto_models:
                if m.name == preferred and m.name not in seen:
                    ordered.append(m)
                    seen.add(m.name)
        for m in auto_models:
            if m.name not in seen:
                ordered.append(m)
                seen.add(m.name)
        return ordered, False

    def resolve_model(self, model_name: Optional[str] = None) -> Optional[ModelDescriptor]:
        candidates, _ = self._ranked_candidates(model_name)
        return candidates[0] if candidates else None

    def verify_checksum(self, path: Path, expected_sha256: str) -> bool:
        clean = (expected_sha256 or "").strip().lower()
        if len(clean) != 64:
            raise InvalidModelError("Expected SHA-256 digest must be 64 hex characters.")
        actual = compute_sha256(path).lower()
        if actual != clean:
            raise InvalidModelError("GGUF model SHA-256 checksum mismatch.")
        return True

    def estimate_memory_breakdown(self, model_size_bytes: int) -> Dict[str, int]:
        """Conservative memory estimate for CPU GGUF inference on Intel Macs."""
        weights_and_runtime = int(model_size_bytes * DEFAULT_WEIGHTS_MULTIPLIER)
        kv_cache = int((self.context_limit / 4096.0) * DEFAULT_KV_CACHE_AT_4K_BYTES)
        gen_overhead = DEFAULT_GEN_OVERHEAD_BYTES
        sys_headroom = DEFAULT_SYSTEM_HEADROOM_BYTES
        total = weights_and_runtime + kv_cache + gen_overhead + sys_headroom
        return {
            "model_file_bytes": int(model_size_bytes),
            "weights_and_runtime_bytes": weights_and_runtime,
            "kv_cache_bytes": kv_cache,
            "generation_overhead_bytes": gen_overhead,
            "system_headroom_bytes": sys_headroom,
            "total_required_bytes": total,
        }

    def estimate_required_bytes(self, model_size_bytes: int) -> int:
        return self.estimate_memory_breakdown(model_size_bytes)["total_required_bytes"]

    def _select_safe_candidate(
        self,
        model_name: Optional[str] = None,
    ) -> tuple[Optional[ModelDescriptor], Optional[str]]:
        """
        Selects the highest-priority installed model that passes conservative
        RAM headroom and swap-pressure checks.
        - Explicit user selection is never silently substituted.
        - Automatic selection prefers 3B if safe, else falls back to 1.5B.
        """
        candidates, is_explicit = self._ranked_candidates(model_name)
        if not candidates:
            return None, "No valid GGUF model found in models directory."

        swap_pct = self._swap_pct_fn()
        if swap_pct is not None and swap_pct >= DEFAULT_MAX_SWAP_PCT:
            return (
                None,
                f"High memory pressure (swap usage {swap_pct:.1f}% >= {DEFAULT_MAX_SWAP_PCT:.0f}%); "
                "refusing to load local model.",
            )

        available = self._available_ram_fn()
        avail_mb = available // (1024 * 1024)
        reasons: List[str] = []
        for desc in candidates:
            required = self.estimate_required_bytes(desc.size_bytes)
            req_mb = required // (1024 * 1024)
            if available >= required:
                return desc, None
            reasons.append(f"{desc.name}: {req_mb} MB required, {avail_mb} MB available")

        prefix = "Insufficient RAM for explicitly selected model" if is_explicit else "Insufficient RAM for any installed model"
        return None, f"{prefix} ({'; '.join(reasons)})."

    def select_safe_model(self, model_name: Optional[str] = None) -> Optional[ModelDescriptor]:
        desc, _ = self._select_safe_candidate(model_name)
        return desc

    def ensure_loaded(
        self,
        model_name: Optional[str] = None,
        expected_sha256: Optional[str] = None,
    ) -> Any:
        with self._lock:
            if self._model is not None and (model_name is None or self._loaded_name == model_name):
                self._last_used_ts = time.time()
                return self._model

            if not self.runtime_available():
                self._last_error = "llama_cpp runtime is not installed."
                raise RuntimeUnavailableError(self._last_error)

            candidates, _ = self._ranked_candidates(model_name)
            if not candidates:
                self._last_error = "No valid GGUF model found in models directory."
                raise ModelNotFoundError(self._last_error)

            desc, reason = self._select_safe_candidate(model_name)
            if desc is None:
                self._last_error = reason or "Insufficient RAM to load model."
                raise InsufficientMemoryError(self._last_error)

            valid, err = is_valid_gguf_file(desc.path)
            if not valid:
                self._last_error = err
                raise InvalidModelError(err)

            if expected_sha256 is not None:
                self.verify_checksum(desc.path, expected_sha256)

            policy = self.resource_policy()
            if not policy["allow_inference"]:
                self._last_error = policy["reason"]
                raise ThermalPressureError(self._last_error)

            # Unload previous text model AND any resident VLM (single heavyweight model policy)
            self._unload_locked()
            try:
                from core.vision.engine import local_vision_provider
                local_vision_provider.unload()
            except Exception as exc:
                logger.debug("VLM mutual-exclusion unload skipped: %s", type(exc).__name__)

            try:
                if self._loader_fn is not None:
                    instance = self._loader_fn(desc.path, self.context_limit)
                else:
                    from llama_cpp import Llama
                    instance = Llama(
                        model_path=str(desc.path),
                        n_ctx=self.context_limit,
                        n_threads=policy["n_threads"],
                        n_gpu_layers=0,  # CPU inference on Intel x86_64
                        verbose=False,
                    )
            except Exception as exc:
                self._last_error = f"Failed to load model: {type(exc).__name__}"
                raise ModelManagerError(self._last_error) from exc

            self._model = instance
            self._loaded_name = desc.name
            self._loaded_path = desc.path
            self._last_used_ts = time.time()
            self._last_error = None
            logger.info("Loaded local GGUF model '%s' (n_ctx=%d).", desc.name, self.context_limit)
            return self._model

    def _unload_locked(self) -> None:
        if self._model is not None:
            close_fn = getattr(self._model, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass
        self._model = None
        self._loaded_name = None
        self._loaded_path = None
        self._inference_status = "idle"

    def is_in_flight(self) -> bool:
        with self._lock:
            return self._in_flight

    def begin_inference(self, status: str = "generating") -> bool:
        """Atomically marks native inference as active. Returns False if already busy."""
        with self._lock:
            if self._in_flight:
                return False
            self._in_flight = True
            self._inference_status = status
            self._last_used_ts = time.time()
            return True

    def finish_inference(self, error: Optional[str] = None) -> None:
        """Called by the actual native worker thread when execution truly exits."""
        with self._lock:
            self._in_flight = False
            self._inference_status = "idle"
            if error is not None:
                self._last_error = error
            self._last_used_ts = time.time()
            if self._pending_unload:
                self._pending_unload = False
                self._unload_locked()

    def unload(self) -> bool:
        with self._lock:
            if self._in_flight:
                self._pending_unload = True
                return False
            was_loaded = self._model is not None
            self._unload_locked()
            return was_loaded

    def unload_if_idle(self, now: Optional[float] = None) -> bool:
        ts = now if now is not None else time.time()
        with self._lock:
            if self._model is None or self._in_flight:
                return False
            if (ts - self._last_used_ts) >= self.idle_unload_s:
                self._unload_locked()
                return True
            return False

    def mark_inference_status(self, status: str, error: Optional[str] = None) -> None:
        with self._lock:
            self._inference_status = status
            if error is not None:
                self._last_error = error
            self._last_used_ts = time.time()

    def status(self) -> Dict[str, Any]:
        with self._lock:
            desc = self.resolve_model(self._loaded_name)
            safe_desc, _ = self._select_safe_candidate(self._loaded_name)
            try:
                avail_mb = self._available_ram_fn() // (1024 * 1024)
            except Exception:
                avail_mb = None
            try:
                proc_rss_mb = round(psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024), 1)
            except Exception:
                proc_rss_mb = None
            swap_pct = self._swap_pct_fn()
            installed_models = self.discover_models()
            installed = [
                {
                    "name": m.name,
                    "size_mb": round(m.size_bytes / (1024 * 1024), 1),
                    "estimated_ram_mb": self.estimate_required_bytes(m.size_bytes) // (1024 * 1024),
                    "valid_gguf": m.valid_gguf,
                }
                for m in installed_models
            ]
            total_disk_mb = round(sum(m.size_bytes for m in installed_models) / (1024 * 1024), 1)
            policy = self.resource_policy()
            target_desc = safe_desc or desc
            return {
                "runtime_available": self.runtime_available(),
                "model_installed": desc is not None,
                "model_loaded": self._model is not None,
                "model_name": self._loaded_name or (target_desc.name if target_desc else None),
                "selected_model": safe_desc.name if safe_desc else None,
                "installed_models": installed,
                "total_models_disk_mb": total_disk_mb,
                "models_dir_exists": self.models_dir.exists(),
                "context_limit": self.context_limit,
                "idle_unload_s": self.idle_unload_s,
                "available_ram_mb": avail_mb,
                "process_rss_mb": proc_rss_mb,
                "cpu_percent": policy["cpu_percent"],
                "swap_used_pct": round(swap_pct, 1) if swap_pct is not None else None,
                "power_source": policy["power_source"],
                "thermal_status": policy["thermal_status"],
                "n_threads": policy["n_threads"],
                "max_tokens": policy["max_tokens"],
                "throttled": policy["throttled"],
                "throttle_reason": policy["reason"],
                "estimated_ram_mb": (self.estimate_required_bytes(target_desc.size_bytes) // (1024 * 1024)) if target_desc else None,
                "inference_status": self._inference_status,
                "inference_in_flight": self._in_flight,
                "pending_unload": self._pending_unload,
                "last_error": self._last_error,
            }


_shared_manager: Optional[LocalModelManager] = None
_shared_lock = threading.Lock()


def get_local_model_manager() -> LocalModelManager:
    global _shared_manager
    with _shared_lock:
        if _shared_manager is None:
            _shared_manager = LocalModelManager()
        return _shared_manager
