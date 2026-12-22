import json
import logging
import os
from typing import AsyncGenerator, Optional

import httpx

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

logger = logging.getLogger("OLLAMA_PROVIDER")


class OllamaProvider(ModelProvider):
    """
    Optional local ModelProvider adapter for an Ollama daemon on loopback.
    Never downloads models automatically and reports unavailable when disabled or unreachable.
    """

    def __init__(
        self,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        enabled: Optional[bool] = None,
    ):
        self.base_url = (base_url or os.getenv("MAX_OLLAMA_URL", "http://127.0.0.1:11434")).rstrip("/")
        self.model = model or os.getenv("MAX_OLLAMA_MODEL", "llama3.1:8b")
        if enabled is None:
            raw = os.getenv("MAX_ENABLE_OLLAMA", "false").strip().lower()
            self.enabled = raw in ("1", "true", "yes", "on")
        else:
            self.enabled = bool(enabled)

    def info(self) -> ProviderInfo:
        return ProviderInfo(
            name="ollama",
            kind=ProviderKind.LOCAL,
            capabilities={
                ModelCapability.CHAT,
                ModelCapability.STREAMING,
                ModelCapability.REASONING,
                ModelCapability.CLASSIFICATION,
            },
            models={"chat": self.model, "reasoning": self.model},
            description="Optional local Ollama inference server (loopback).",
        )

    def is_available(self) -> bool:
        """Returns True only when explicitly enabled in configuration."""
        return self.enabled and bool(self.model and self.base_url)

    def _build_messages(self, request: ModelRequest):
        messages = []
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
                "Local Ollama provider is not enabled (set MAX_ENABLE_OLLAMA=true when running Ollama)."
            )
        payload = {
            "model": self.model,
            "messages": self._build_messages(request),
            "stream": False,
        }
        try:
            async with httpx.AsyncClient(timeout=request.timeout_s) as client:
                response = await client.post(f"{self.base_url}/api/chat", json=payload)
                response.raise_for_status()
                data = response.json()
                text = data.get("message", {}).get("content", "").strip()
                return ModelResponse(
                    text=text,
                    provider="ollama",
                    model=self.model,
                    kind=ProviderKind.LOCAL,
                )
        except httpx.TimeoutException as exc:
            raise ProviderError(f"Ollama timed out after {request.timeout_s:.1f}s.") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"Ollama local request failed: {type(exc).__name__}.") from exc

    async def generate_stream(self, request: ModelRequest) -> AsyncGenerator[str, None]:
        if not self.is_available():
            raise ProviderUnavailableError(
                "Local Ollama provider is not enabled (set MAX_ENABLE_OLLAMA=true when running Ollama)."
            )
        payload = {
            "model": self.model,
            "messages": self._build_messages(request),
            "stream": True,
        }
        try:
            async with httpx.AsyncClient(timeout=request.timeout_s) as client:
                async with client.stream("POST", f"{self.base_url}/api/chat", json=payload) as response:
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        if not line.strip():
                            continue
                        try:
                            data = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        chunk = data.get("message", {}).get("content", "")
                        if chunk:
                            yield chunk
        except httpx.TimeoutException as exc:
            raise ProviderError(f"Ollama stream timed out after {request.timeout_s:.1f}s.") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"Ollama stream failed: {type(exc).__name__}.") from exc
