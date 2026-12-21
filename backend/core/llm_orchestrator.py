import os
import logging
from typing import List, Dict, Any, AsyncGenerator
from core.llm_engine.groq_client import GroqClient
from core.llm_engine.local_brain import MaxBrain

logger = logging.getLogger("LLM_ORCHESTRATOR")

class LLMOrchestrator:
    """
    MAX OS v5.0 Neural Orchestrator
    Responsibility: Dual-Brain Architecture.
    - Groq: High-level reasoning and complex generation.
    - MaxBrain: Instant OS command execution (MAX_BRAIN_V1).
    """
    def __init__(self):
        self.groq = GroqClient()
        self.local_brain = MaxBrain()
        logger.info("🧠 LLM Orchestrator: Dual-Brain System Online.")

    async def generate_stream(self, prompt: str, context: Any = None, use_reasoning: bool = False, extra_context: str = "") -> AsyncGenerator[str, None]:
        """Streams from Groq (Reasoning Brain)."""
        logger.debug("🧠 Using Cloud Brain (Groq)")
        async for chunk in self.groq.generate_stream(prompt, context, use_reasoning, extra_context):
            yield chunk

    async def generate(self, prompt: str, context: List[Dict[str, str]] = None, use_reasoning: bool = False, extra_context: str = "") -> str:
        """Non-streaming generation via Groq."""
        return await self.groq.generate(prompt, context, use_reasoning, extra_context)

    async def analyze_image(self, base64_image: str, prompt: str = "What do you see?", extra_context: str = "") -> str:
        """Vision analysis (Groq)."""
        return await self.groq.analyze_image(base64_image, prompt, extra_context)

    async def classify(self, text: str, skills_info: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        HYBRID CLASSIFICATION:
        1. Try Local Brain first (Instant, 0ms latency)
        2. Fallback to Groq for complex understanding
        """
        # 1. Ask Local Brain
        intent = await self.local_brain.classify_intent(text)
        
        if intent != "GENERAL_REASONING":
            logger.info(f"⚡ Local Brain interrupted: Detected OS Command [{intent}]")
            # Extract basic params instantly
            params = await self.local_brain.execute_command(intent, text)
            return {
                "skill": intent,
                "confidence": 1.0,
                "parameters": params,
                "engine": "MAX_CORE_V4 (Local)"
            }
            
        # 2. Ask Groq (Complex Reasoning)
        logger.debug("🤔 Local Brain unsure, routing to Groq...")
        return await self.groq.classify(text, skills_info)
