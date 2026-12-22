from typing import AsyncGenerator, Optional

from core.llm_engine.groq_client import GroqAPIError, GroqClient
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


class GroqProvider(ModelProvider):
    """Cloud ModelProvider adapter wrapping GroqClient."""

    def __init__(self, client: Optional[GroqClient] = None, api_key: Optional[str] = None):
        self.client = client if client is not None else GroqClient(api_key=api_key)

    def info(self) -> ProviderInfo:
        return ProviderInfo(
            name="groq",
            kind=ProviderKind.CLOUD,
            capabilities={
                ModelCapability.CHAT,
                ModelCapability.STREAMING,
                ModelCapability.REASONING,
                ModelCapability.VISION,
                ModelCapability.CLASSIFICATION,
            },
            models={
                "chat": self.client.assistant_model,
                "reasoning": self.client.reasoning_model,
                "vision": self.client.vision_model,
            },
            description="Optional Groq Cloud LLM provider.",
        )

    def is_available(self) -> bool:
        return self.client.is_configured()

    async def generate(self, request: ModelRequest) -> ModelResponse:
        if not self.is_available():
            raise ProviderUnavailableError("Groq provider is unavailable (missing API key).")
        use_reasoning = request.capability == ModelCapability.REASONING
        try:
            text = await self.client.generate(
                prompt=request.prompt,
                context=request.context,
                use_reasoning=use_reasoning,
                extra_context=request.system_context,
                timeout_s=request.timeout_s,
            )
            model = self.client.reasoning_model if use_reasoning else self.client.assistant_model
            return ModelResponse(
                text=text,
                provider="groq",
                model=model,
                kind=ProviderKind.CLOUD,
            )
        except GroqAPIError as exc:
            raise ProviderError(str(exc)) from exc

    async def generate_stream(self, request: ModelRequest) -> AsyncGenerator[str, None]:
        if not self.is_available():
            raise ProviderUnavailableError("Groq provider is unavailable (missing API key).")
        use_reasoning = request.capability == ModelCapability.REASONING
        try:
            async for chunk in self.client.generate_stream(
                prompt=request.prompt,
                context=request.context,
                use_reasoning=use_reasoning,
                extra_context=request.system_context,
                timeout_s=request.timeout_s,
            ):
                yield chunk
        except GroqAPIError as exc:
            raise ProviderError(str(exc)) from exc

    async def analyze_image(self, request: ModelRequest) -> ModelResponse:
        if not self.is_available():
            raise ProviderUnavailableError("Groq provider is unavailable (missing API key).")
        if not request.image_base64:
            raise ProviderError("Image data is required for vision analysis.")
        try:
            text = await self.client.analyze_image(
                base64_image=request.image_base64,
                prompt=request.prompt,
                extra_context=request.system_context,
                timeout_s=request.timeout_s,
            )
            return ModelResponse(
                text=text,
                provider="groq",
                model=self.client.vision_model,
                kind=ProviderKind.CLOUD,
            )
        except GroqAPIError as exc:
            raise ProviderError(str(exc)) from exc
