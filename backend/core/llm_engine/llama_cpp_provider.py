from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from typing import AsyncGenerator, Dict, List, Optional

from core.llm_engine.model_manager import (
    LocalModelManager,
    ModelManagerError,
    get_local_model_manager,
)
from core.model_provider import (
    ModelCapability,
    ModelProvider,
    ModelRequest,
    ModelResponse,
    ProviderError,
    ProviderInfo,
    ProviderKind,
    ProviderUnavailableError,
)

logger = logging.getLogger("LLAMA_CPP_PROVIDER")

DEFAULT_MAX_TOKENS = 512


class LlamaCppProvider(ModelProvider):
    """
    Offline local ModelProvider backed by llama.cpp / GGUF via LocalModelManager.
    Never makes network requests and never falls back to cloud providers.

    Concurrency & lifecycle guarantees:
    - Serializes native inference calls so the non-thread-safe Llama instance
      is never accessed concurrently.
    - Runs blocking native inference on a daemon worker thread so the asyncio
      event loop is never blocked.
    - On timeout or cancellation, does NOT falsely report that native inference
      has stopped: marks status as 'timed_out_in_flight' / 'cancelled_in_flight'
      until the worker thread truly exits and clears in_flight.
    """

    def __init__(
        self,
        manager: Optional[LocalModelManager] = None,
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ):
        self.manager = manager or get_local_model_manager()
        self.max_tokens = max(32, min(2048, int(max_tokens)))

    def info(self) -> ProviderInfo:
        desc = self.manager.resolve_model()
        model_label = desc.name if desc else "uninstalled"
        return ProviderInfo(
            name="llama_cpp",
            kind=ProviderKind.LOCAL,
            capabilities={
                ModelCapability.CHAT,
                ModelCapability.STREAMING,
                ModelCapability.REASONING,
                ModelCapability.CLASSIFICATION,
            },
            models={"chat": model_label, "reasoning": model_label},
            description="Local CPU GGUF inference provider via llama.cpp (offline, 4K context).",
        )

    def is_available(self) -> bool:
        return self.manager.runtime_available() and (self.manager.resolve_model() is not None)

    def _build_messages(self, request: ModelRequest) -> List[Dict[str, str]]:
        messages: List[Dict[str, str]] = []
        if request.system_context:
            messages.append({"role": "system", "content": request.system_context})
        for msg in (request.context or [])[-10:]:
            if not isinstance(msg, dict):
                continue
            role = msg.get("role") or ("user" if msg.get("sender") == "user" else "assistant")
            content = msg.get("content") if msg.get("content") is not None else msg.get("text", "")
            if content:
                messages.append({"role": role, "content": str(content)})
        messages.append({"role": "user", "content": request.prompt})
        return messages

    async def generate(self, request: ModelRequest) -> ModelResponse:
        if not self.is_available():
            raise ProviderUnavailableError(
                "Local llama_cpp provider is unavailable (runtime or valid GGUF model missing)."
            )
        policy = self.manager.resource_policy()
        if not policy["allow_inference"]:
            raise ProviderUnavailableError(policy["reason"] or "Inference paused due to thermal pressure.")
        if not self.manager.begin_inference("generating"):
            raise ProviderError(
                "Local inference is busy; a previous native operation is still running."
            )

        loop = asyncio.get_running_loop()
        result_fut: asyncio.Future = loop.create_future()
        messages = self._build_messages(request)
        temp = 0.2 if request.temperature is None else float(request.temperature)
        max_tokens = min(self.max_tokens, int(policy["max_tokens"]))
        timeout_s = max(0.1, float(request.timeout_s))

        def _safe_set(fn) -> None:
            try:
                if not result_fut.done():
                    loop.call_soon_threadsafe(fn)
            except RuntimeError:
                pass

        def _worker() -> None:
            err_label: Optional[str] = None
            try:
                llm = self.manager.ensure_loaded()
                raw = llm.create_chat_completion(
                    messages=messages,
                    max_tokens=max_tokens,
                    temperature=temp,
                    stream=False,
                )
                text = (
                    ((raw or {}).get("choices") or [{}])[0]
                    .get("message", {})
                    .get("content", "")
                    .strip()
                )
                model_name = self.manager.status().get("model_name") or "unknown"
                resp = ModelResponse(
                    text=text,
                    provider="llama_cpp",
                    model=model_name,
                    kind=ProviderKind.LOCAL,
                    raw=raw if isinstance(raw, dict) else {},
                )
                _safe_set(lambda: result_fut.set_result(resp) if not result_fut.done() else None)
            except ModelManagerError as exc:
                err_label = str(exc)
                _safe_set(
                    lambda e=exc: result_fut.set_exception(ProviderUnavailableError(str(e)))
                    if not result_fut.done() else None
                )
            except Exception as exc:
                err_label = type(exc).__name__
                _safe_set(
                    lambda e=exc: result_fut.set_exception(
                        ProviderError(f"Local inference failed: {type(e).__name__}.")
                    )
                    if not result_fut.done() else None
                )
            finally:
                self.manager.finish_inference(error=err_label)

        worker = threading.Thread(target=_worker, name="max-llama-generate", daemon=True)
        worker.start()

        try:
            return await asyncio.wait_for(asyncio.shield(result_fut), timeout=timeout_s)
        except asyncio.CancelledError:
            if self.manager.is_in_flight():
                self.manager.mark_inference_status("cancelled_in_flight", error="cancelled_in_flight")
            raise
        except asyncio.TimeoutError as exc:
            if self.manager.is_in_flight():
                self.manager.mark_inference_status("timed_out_in_flight", error="timeout_in_flight")
            raise ProviderError(
                f"Local inference timed out after {timeout_s:.1f}s "
                "(native operation may still be finishing in background)."
            ) from exc

    async def generate_stream(self, request: ModelRequest) -> AsyncGenerator[str, None]:
        if not self.is_available():
            raise ProviderUnavailableError(
                "Local llama_cpp provider is unavailable (runtime or valid GGUF model missing)."
            )
        policy = self.manager.resource_policy()
        if not policy["allow_inference"]:
            raise ProviderUnavailableError(policy["reason"] or "Inference paused due to thermal pressure.")
        if not self.manager.begin_inference("streaming"):
            raise ProviderError(
                "Local inference is busy; a previous native operation is still running."
            )

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue()
        cancel_event = threading.Event()
        sentinel = object()
        messages = self._build_messages(request)
        temp = 0.2 if request.temperature is None else float(request.temperature)
        max_tokens = min(self.max_tokens, int(policy["max_tokens"]))
        timeout_s = max(0.1, float(request.timeout_s))
        deadline = time.monotonic() + timeout_s

        def _put(item: object) -> None:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, item)
            except RuntimeError:
                pass

        def _worker() -> None:
            err_label: Optional[str] = None
            try:
                llm = self.manager.ensure_loaded()
                for part in llm.create_chat_completion(
                    messages=messages,
                    max_tokens=max_tokens,
                    temperature=temp,
                    stream=True,
                ):
                    if cancel_event.is_set():
                        err_label = "cancelled_cooperative"
                        break
                    delta = (
                        ((part or {}).get("choices") or [{}])[0]
                        .get("delta", {})
                        .get("content")
                    )
                    if delta:
                        _put(("chunk", str(delta)))
            except ModelManagerError as exc:
                err_label = str(exc)
                _put(("error", ProviderUnavailableError(str(exc))))
            except Exception as exc:
                err_label = type(exc).__name__
                _put(("error", ProviderError(f"Local stream failed: {type(exc).__name__}.")))
            finally:
                self.manager.finish_inference(error=err_label)
                _put(("done", sentinel))

        worker = threading.Thread(target=_worker, name="max-llama-stream", daemon=True)
        worker.start()

        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise asyncio.TimeoutError()
                kind, payload = await asyncio.wait_for(queue.get(), timeout=remaining)
                if kind == "chunk":
                    yield payload
                elif kind == "error":
                    raise payload
                elif kind == "done":
                    return
        except asyncio.CancelledError:
            cancel_event.set()
            if self.manager.is_in_flight():
                self.manager.mark_inference_status("cancelled_in_flight", error="cancelled_in_flight")
            raise
        except asyncio.TimeoutError as exc:
            cancel_event.set()
            if self.manager.is_in_flight():
                self.manager.mark_inference_status("timed_out_in_flight", error="timeout_in_flight")
            raise ProviderError(
                f"Local stream timed out after {timeout_s:.1f}s "
                "(native operation may still be finishing in background)."
            ) from exc

    async def classify(self, request: ModelRequest) -> Dict[str, str]:
        resp = await self.generate(request)
        try:
            parsed = json.loads(resp.text)
            if isinstance(parsed, dict):
                return {str(k): str(v) for k, v in parsed.items()}
        except json.JSONDecodeError:
            pass
        return {"intent": "chat", "raw": resp.text[:200]}
