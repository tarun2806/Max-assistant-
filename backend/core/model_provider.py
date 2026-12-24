from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, AsyncGenerator, Dict, List, Optional, Set
import logging

from core.config import LLMMode

logger = logging.getLogger("MODEL_PROVIDER")


class ProviderKind(str, Enum):
    LOCAL = "local"
    CLOUD = "cloud"


class ModelCapability(str, Enum):
    CHAT = "chat"
    STREAMING = "streaming"
    REASONING = "reasoning"
    VISION = "vision"
    CLASSIFICATION = "classification"
    TOOL_CALLING = "tool_calling"


class ProviderError(RuntimeError):
    """Base error for model provider failures."""


class OfflineModeError(ProviderError):
    """Raised when a cloud provider is requested while operating in local_only mode."""


class ProviderUnavailableError(ProviderError):
    """Raised when no configured provider satisfies the request."""


@dataclass(frozen=True)
class ProviderInfo:
    name: str
    kind: ProviderKind
    capabilities: Set[ModelCapability]
    models: Dict[str, str] = field(default_factory=dict)
    description: str = ""


@dataclass
class ModelRequest:
    prompt: str
    context: List[Dict[str, str]] = field(default_factory=list)
    system_context: str = ""
    capability: ModelCapability = ModelCapability.CHAT
    timeout_s: float = 30.0
    temperature: Optional[float] = None
    image_base64: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ModelResponse:
    text: str
    provider: str
    model: str
    kind: ProviderKind
    raw: Dict[str, Any] = field(default_factory=dict)


class ModelProvider(ABC):
    """Replaceable interface for local and cloud AI inference providers."""

    @abstractmethod
    def info(self) -> ProviderInfo:
        """Returns static metadata and declared capabilities for this provider."""

    @abstractmethod
    def is_available(self) -> bool:
        """Returns True if credentials, runtime, or local model are ready."""

    @abstractmethod
    async def generate(self, request: ModelRequest) -> ModelResponse:
        """Generates a complete response for the request."""

    @abstractmethod
    async def generate_stream(self, request: ModelRequest) -> AsyncGenerator[str, None]:
        """Yields incremental text chunks for streaming responses."""

    async def analyze_image(self, request: ModelRequest) -> ModelResponse:
        """Analyzes an image request; override when VISION capability is supported."""
        raise ProviderUnavailableError(
            f"Provider '{self.info().name}' does not support image analysis."
        )


class ModelRouter:
    """
    Explicit, policy-aware router across registered ModelProvider instances.

    Guarantees:
    - Cloud providers are never selected or fallen back to when llm_mode is LOCAL_ONLY.
    - Capability requirements are checked before dispatch.
    - Provider selection and fallbacks are transparent and logged.
    """

    def __init__(
        self,
        llm_mode: LLMMode = LLMMode.LOCAL_ONLY,
        default_provider: Optional[str] = None,
        fallback_provider: Optional[str] = None,
    ):
        self.llm_mode = llm_mode
        self.default_provider = default_provider
        self.fallback_provider = fallback_provider
        self._providers: Dict[str, ModelProvider] = {}

    def register(self, provider: ModelProvider) -> None:
        name = provider.info().name.lower()
        self._providers[name] = provider
        logger.info(
            "Registered model provider '%s' (%s) with capabilities: %s",
            name,
            provider.info().kind.value,
            sorted(c.value for c in provider.info().capabilities),
        )

    def list_providers(self) -> List[Dict[str, Any]]:
        result = []
        for name, provider in self._providers.items():
            meta = provider.info()
            result.append({
                "name": name,
                "kind": meta.kind.value,
                "available": provider.is_available(),
                "permitted_by_policy": self._is_permitted(meta.kind),
                "capabilities": sorted(c.value for c in meta.capabilities),
                "models": dict(meta.models),
            })
        return result

    def _is_permitted(self, kind: ProviderKind) -> bool:
        if self.llm_mode == LLMMode.LOCAL_ONLY:
            return kind == ProviderKind.LOCAL
        if self.llm_mode == LLMMode.CLOUD_ONLY:
            return kind == ProviderKind.CLOUD
        return True

    def select(
        self,
        capability: ModelCapability = ModelCapability.CHAT,
        preferred: Optional[str] = None,
        allow_fallback: bool = True,
    ) -> ModelProvider:
        candidates: List[str] = []
        for name in (preferred, self.default_provider, self.fallback_provider):
            if name:
                normalized = name.lower()
                if normalized not in candidates:
                    candidates.append(normalized)

        # Add remaining registered providers only when fallback is allowed
        if allow_fallback:
            for name in self._providers:
                if name not in candidates:
                    candidates.append(name)

        blocked_by_offline = False
        for name in candidates:
            provider = self._providers.get(name)
            if not provider:
                continue
            meta = provider.info()
            if not self._is_permitted(meta.kind):
                if preferred and name == preferred.lower():
                    blocked_by_offline = True
                continue
            if capability not in meta.capabilities:
                continue
            if not provider.is_available():
                continue
            return provider

        if blocked_by_offline and self.llm_mode == LLMMode.LOCAL_ONLY:
            raise OfflineModeError(
                f"Cloud provider '{preferred}' blocked because LLM mode is '{self.llm_mode.value}'."
            )

        raise ProviderUnavailableError(
            f"No available provider for capability '{capability.value}' under mode '{self.llm_mode.value}'."
        )
