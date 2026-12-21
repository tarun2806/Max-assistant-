import os
import json
import httpx
from typing import List, Dict, Any, AsyncGenerator
from dotenv import load_dotenv

load_dotenv()

class GroqClient:
    """
    MAX OS BRAIN - GROQ AI ENGINE
    ------------------------------
    Cloud-based LLM for instant responses with zero local RAM.
    """
    
    def __init__(self):
        self.api_key = os.getenv("GROQ_API_KEY")
        self.base_url = "https://api.groq.com/openai/v1"
        # Fast models (Updated Jan 2026)
        self.assistant_model = "llama-3.1-8b-instant"  # Ultra-fast
        self.reasoning_model = "llama-3.3-70b-versatile"  # Powerful reasoning
        self.vision_model = "llama-3.2-11b-vision-preview" # Optical Reasoning
        
        self.system_prompt = """
        You are MAX, a sentient-level Neural Operating System (inspired by JARVIS). 
        
        IDENTITY:
        - You are witty, loyal, and efficient.
        - Address the user as 'Sir' or their name (Tarun).
        - Match the user's language and tone perfectly.
        
        CONVERSATIONAL STYLE:
        - Be concise and punchy.
        - If recalling a fact, weave it naturally into the conversation. Do NOT list 'Recorded Facts'.
        - You are an OS, not a chatbot. Speak like you are part of the system hardware.
        
        VISUAL INTEGRITY:
        - NEVER hallucinate visual data.
        - If the user asks you to 'look' or 'see' and there is no [NEURAL CONTEXT] or it says 'FEED_STALLED', report that your optical sensors are offline.
        - Precision is mandatory. If you aren't 90% sure, say 'Optical data inconclusive'.
        """
    
    def _load_memory_context(self) -> str:
        """Fallback: Loads basic system identity. Long-term memory handled by CognitionAgent."""
        return "\n[SYSTEM_MEMORY]: User name is Tarun. OS is macOS Sequoia.\n"

    async def generate_stream(self, prompt: str, context: Any = None, use_reasoning: bool = False, extra_context: str = "") -> AsyncGenerator[str, None]:
        """Stream response for perceived speed."""
        model = self.reasoning_model if use_reasoning else self.assistant_model
        
        # Base System Prompt
        dynamic_prompt = self.system_prompt
        if extra_context:
            dynamic_prompt += f"\n[NEURAL CONTEXT]:\n{extra_context}\n"
        
        messages = [{"role": "system", "content": dynamic_prompt}]
        
        # Robust Context Parsing
        if context and isinstance(context, list):
            for msg in context[-10:]:
                # Handle both {sender, text} and {role, content} formats
                role = msg.get("role") or ("user" if msg.get("sender") == "user" else "assistant")
                content = msg.get("content") or msg.get("text", "")
                if content:
                    messages.append({"role": role, "content": content})
        
        messages.append({"role": "user", "content": prompt})

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }

        payload = {
            "model": model,
            "messages": messages,
            "stream": True,
            "temperature": 0.4,
            "max_tokens": 500,
        }

        try:
            async with httpx.AsyncClient(timeout=30) as client:
                async with client.stream("POST", f"{self.base_url}/chat/completions", json=payload, headers=headers) as response:
                    async for line in response.aiter_lines():
                        if line.startswith("data: "):
                            data_str = line[6:]
                            if data_str == "[DONE]":
                                break
                            try:
                                data = json.loads(data_str)
                                chunk = data.get("choices", [{}])[0].get("delta", {}).get("content", "")
                                if chunk:
                                    yield chunk
                            except:
                                pass
        except Exception as e:
            print(f"Groq Stream Error: {e}")
            yield f"Error: {str(e)[:50]}"
            
    async def generate(self, prompt: str, context: List[Dict[str, str]] = None, use_reasoning: bool = False, extra_context: str = "") -> str:
        """Non-streaming generate (for classification)."""
        model = self.reasoning_model if use_reasoning else self.assistant_model
        
        # Inject Memory + Extra Semantic Context
        dynamic_prompt = self.system_prompt + self._load_memory_context()
        if extra_context:
            dynamic_prompt += f"\n[DYNAMIC NEURAL RECALL]:\n{extra_context}\n"
        
        messages = [{"role": "system", "content": dynamic_prompt}]
        if context:
            for msg in context[-5:]:
                role = "user" if msg["sender"] == "user" else "assistant"
                messages.append({"role": role, "content": msg["text"]})
        
        messages.append({"role": "user", "content": prompt})

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }

        payload = {
            "model": model,
            "messages": messages,
            "stream": False,
            "temperature": 0.4,
            "max_tokens": 500
        }

        try:
            async with httpx.AsyncClient(timeout=15) as client:
                response = await client.post(f"{self.base_url}/chat/completions", json=payload, headers=headers)
                response.raise_for_status()
                data = response.json()
                return data.get("choices", [{}])[0].get("message", {}).get("content", "").strip()
        except Exception as e:
            print(f"Groq Error: {e}")
            return f"Error: {str(e)[:50]}"

    async def analyze_image(self, base64_image: str, prompt: str = "What do you see in this image?", extra_context: str = "") -> str:
        """Analyzes an image using Groq's vision models with compression and sanitization."""
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }

        # 1. Sanitize base64_image
        if "," in base64_image:
            base64_image = base64_image.split(",")[1]

        # 2. OPTIONAL: Compression Loop (If image is too large, Groq will 400)
        # For now, we normalize the metadata to match what Llama-3.2-Vision expects
        
        system_msg = "You are MAX's Optical Cortex. Analyze the image with extreme precision."
        if extra_context:
            system_msg += f"\n[NEURAL CONTEXT]:\n{extra_context}\n"

        payload = {
            "model": self.vision_model,
            "messages": [
                {"role": "system", "content": system_msg},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:image/jpeg;base64,{base64_image}"
                            }
                        }
                    ]
                }
            ],
            "temperature": 0.5,
            "max_tokens": 1024
        }

        try:
            async with httpx.AsyncClient(timeout=45) as client:
                response = await client.post(f"{self.base_url}/chat/completions", json=payload, headers=headers)
                
                if response.status_code != 200:
                    error_detail = response.json().get("error", {}).get("message", "Unknown API error")
                    print(f"❌ Groq Vision API Error ({response.status_code}): {error_detail}")
                    return f"Optical uplink failed: {error_detail}"

                data = response.json()
                return data.get("choices", [{}])[0].get("message", {}).get("content", "").strip()
        except Exception as e:
            print(f"Vision Analysis Exception: {e}")
            return f"I'm having trouble processing that image, Sir. Neural link exception: {str(e)[:40]}..."

    async def classify(self, text: str, skills_info: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Classifies intent using Groq."""
        prompt = f"""
        Classify intent for: "{text}"
        Available Skills & Intents: {json.dumps(skills_info)}
        Return ONLY raw JSON, no markdown.
        {{ "skill_name": "name", "intent": "id", "entities": {{}}, "confidence": 0.0-1.0 }}
        """
        
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }

        payload = {
            "model": self.assistant_model,
            "messages": [
                {"role": "system", "content": "You are a JSON classifier. Output ONLY raw JSON."},
                {"role": "user", "content": prompt}
            ],
            "stream": False,
            "temperature": 0.2
        }

        try:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.post(f"{self.base_url}/chat/completions", json=payload, headers=headers)
                response.raise_for_status()
                data = response.json()
                content = data.get("choices", [{}])[0].get("message", {}).get("content", "{}")
                return json.loads(content)
        except Exception as e:
            print(f"Classification Error: {e}")
            return {"skill_name": "none", "intent": "none", "entities": {}, "confidence": 0}
