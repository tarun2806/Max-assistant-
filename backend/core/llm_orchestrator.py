import logging
from typing import Any, AsyncGenerator, Dict, List, Optional

from core.config import LLMMode, load_settings
from core.llm_engine.llama_cpp_provider import LlamaCppProvider
from core.llm_engine.local_brain import MaxBrain
from core.llm_engine.ollama_provider import OllamaProvider
from core.model_provider import (
    ModelCapability,
    ModelRequest,
    ModelRouter,
    OfflineModeError,
    ProviderError,
    ProviderKind,
    ProviderUnavailableError,
)

logger = logging.getLogger("LLM_ORCHESTRATOR")

INFERENCE_POLICY = "LOCAL_ONLY"


def enforce_local_only(mode: Optional[LLMMode] = None) -> None:
    """Authoritative runtime guard enforcing strict LOCAL_ONLY inference policy."""
    if INFERENCE_POLICY != "LOCAL_ONLY":
        raise OfflineModeError(f"Unsupported inference policy: {INFERENCE_POLICY}")
    if mode is not None and mode != LLMMode.LOCAL_ONLY:
        raise OfflineModeError(
            f"Inference mode '{mode.value}' is disabled. MAX enforces LOCAL_ONLY policy."
        )


class LLMOrchestrator:
    """
    Authoritative model routing orchestrator backed by ModelRouter.

    Policies (from Settings.llm_mode):
    - local_only: only local providers (e.g. Ollama); never falls back to cloud.
    - hybrid: prefers configured default provider; explicit policy-checked fallback.
    - cloud_only: only cloud providers (e.g. Groq).
    """

    def __init__(
        self,
        llm_mode: Optional[LLMMode] = None,
        default_provider: Optional[str] = None,
        fallback_provider: Optional[str] = None,
        router: Optional[ModelRouter] = None,
        groq_client: Optional[Any] = None,
        ollama_provider: Optional[OllamaProvider] = None,
        llama_cpp_provider: Optional[LlamaCppProvider] = None,
    ):
        settings = load_settings(load_dotenv_file=True)
        self.llm_mode = llm_mode if llm_mode is not None else settings.llm_mode
        self._injected_router = router is not None
        self.local_brain = MaxBrain()

        if router is not None:
            if self.llm_mode == LLMMode.LOCAL_ONLY:
                enforce_local_only(getattr(router, "llm_mode", None))
                for p_info in router.list_providers():
                    if str(p_info.get("kind", "")).lower() == ProviderKind.CLOUD.value:
                        raise OfflineModeError(
                            f"Cloud provider '{p_info.get('name')}' cannot be registered under LOCAL_ONLY policy."
                        )
            self.router = router
        else:
            enforce_local_only(self.llm_mode)
            default_name = default_provider or settings.default_provider
            fallback_name = fallback_provider if fallback_provider is not None else settings.fallback_provider
            self.router = ModelRouter(
                llm_mode=self.llm_mode,
                default_provider=default_name,
                fallback_provider=fallback_name,
            )
            self.llama_cpp = llama_cpp_provider if llama_cpp_provider is not None else LlamaCppProvider()
            self.ollama = ollama_provider if ollama_provider is not None else OllamaProvider()
            self.router.register(self.llama_cpp)
            self.router.register(self.ollama)
            # Immutable offline-only production architecture: never instantiate or register cloud providers.

        logger.info("LLMOrchestrator online (mode=%s).", self.llm_mode.value)

    def list_providers(self) -> List[Dict[str, Any]]:
        return self.router.list_providers()

    async def generate_stream(
        self,
        prompt: str,
        context: Any = None,
        use_reasoning: bool = False,
        extra_context: str = "",
        preferred_provider: Optional[str] = None,
        timeout_s: float = 30.0,
        memory_store: Any = None,
        session_id: Optional[str] = None,
    ) -> AsyncGenerator[str, None]:
        """Streams from the policy-selected provider. Raises ProviderError on failure."""
        from core.memory.store import format_memory_context

        if not self._injected_router:
            enforce_local_only(self.llm_mode)
        capability = ModelCapability.REASONING if use_reasoning else ModelCapability.CHAT
        provider = self.router.select(
            capability=capability,
            preferred=preferred_provider,
            allow_fallback=(self._injected_router and self.llm_mode != LLMMode.LOCAL_ONLY),
        )
        mem_ctx = format_memory_context(prompt, memory_store=memory_store, session_id=session_id)
        combined_context = "\n\n".join(p for p in (extra_context, mem_ctx) if p)
        req = ModelRequest(
            prompt=prompt,
            context=context if isinstance(context, list) else [],
            system_context=combined_context,
            capability=capability,
            timeout_s=timeout_s,
        )
        logger.debug("Streaming via provider '%s' (mode=%s).", provider.info().name, self.llm_mode.value)
        async for chunk in provider.generate_stream(req):
            yield chunk

    async def generate(
        self,
        prompt: str,
        context: Optional[List[Dict[str, str]]] = None,
        use_reasoning: bool = False,
        extra_context: str = "",
        preferred_provider: Optional[str] = None,
        timeout_s: float = 15.0,
        memory_store: Any = None,
        session_id: Optional[str] = None,
    ) -> str:
        """Non-streaming generation through the policy-selected provider."""
        from core.memory.store import format_memory_context

        if not self._injected_router:
            enforce_local_only(self.llm_mode)
        capability = ModelCapability.REASONING if use_reasoning else ModelCapability.CHAT
        provider = self.router.select(
            capability=capability,
            preferred=preferred_provider,
            allow_fallback=(self._injected_router and self.llm_mode != LLMMode.LOCAL_ONLY),
        )
        mem_ctx = format_memory_context(prompt, memory_store=memory_store, session_id=session_id)
        combined_context = "\n\n".join(p for p in (extra_context, mem_ctx) if p)
        req = ModelRequest(
            prompt=prompt,
            context=context if isinstance(context, list) else [],
            system_context=combined_context,
            capability=capability,
            timeout_s=timeout_s,
        )
        response = await provider.generate(req)
        return response.text

    async def analyze_image(
        self,
        base64_image: str,
        prompt: str = "What do you see?",
        extra_context: str = "",
        preferred_provider: Optional[str] = None,
        timeout_s: float = 45.0,
    ) -> str:
        """Vision analysis routed strictly through ModelRouter policy."""
        if not self._injected_router:
            enforce_local_only(self.llm_mode)
        provider = self.router.select(
            capability=ModelCapability.VISION,
            preferred=preferred_provider,
            allow_fallback=(self._injected_router and self.llm_mode != LLMMode.LOCAL_ONLY),
        )
        req = ModelRequest(
            prompt=prompt,
            system_context=extra_context,
            capability=ModelCapability.VISION,
            image_base64=base64_image,
            timeout_s=timeout_s,
        )
        response = await provider.analyze_image(req)
        return response.text

    async def classify(self, text: str, skills_info: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Hybrid classification with normalized output schema:
        1. Local deterministic MaxBrain first (zero network latency).
        2. Optional cloud classification only when permitted by LLMMode.
        """
        intent = await self.local_brain.classify_intent(text)
        if intent != "GENERAL_REASONING":
            params = await self.local_brain.execute_command(intent, text)
            return {
                "skill_name": intent,
                "intent": intent,
                "entities": params,
                "parameters": params,
                "confidence": 1.0,
                "engine": "MAX_CORE_LOCAL",
            }

        if not self._injected_router:
            enforce_local_only(self.llm_mode)
        if self.llm_mode == LLMMode.LOCAL_ONLY:
            raise OfflineModeError(
                "Cloud intent classification is disabled in LOCAL_ONLY mode; use CognitionAgent for local reasoning."
            )

        provider = self.router.select(
            capability=ModelCapability.CLASSIFICATION,
            allow_fallback=True,
        )
        classify_fn = getattr(provider, "classify", None)
        if callable(classify_fn):
            return await classify_fn(text, skills_info)

        return {"skill_name": "none", "intent": "none", "entities": {}, "parameters": {}, "confidence": 0.0}
