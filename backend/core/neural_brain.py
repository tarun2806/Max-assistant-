import json
import logging
import re
import random
from datetime import datetime
from typing import Optional, Dict, Tuple

logger = logging.getLogger("NEURAL_BRAIN")

class NeuralBrain:
    """
    MAX OS v3.5 COGNITIVE CORE
    --------------------------
    Implements Identity Separation, Perspective Resolution,
    and Structured Memory Retrieval.
    """
    def __init__(self):
        self.memory_path = "backend/memory/long_term.json"
        
        # Core Conversational Reflexes (word-boundary anchored to avoid false matches)
        self.reflexes = {
            r"\b(?:hi|hello|hey)\b": ["Greetings, Sir.", "Hello, Sir.", "At your service."],
            r"\b(?:bye|goodbye)\b": ["Goodbye, Sir. Systems going to standby.", "Farewell, Sir."],
            r"\b(?:what time is it|the time|current time)\b(?!\s+(?:in|at|for)\s+)": [lambda: f"The time is {datetime.now().strftime('%I:%M %p')}, Sir."],
            r"\b(?:what date is it|the date|today'?s date)\b": [lambda: f"Today's date is {datetime.now().strftime('%A, %B %d, %Y')}, Sir."],
            r"\b(?:status report|system status)\b": ["All cognitive layers are nominal. Neural loop is stable, Sir."],
            r"\b(?:thank you|thanks)\b": ["You're very welcome, Sir.", "At your service, always."],
            r"\bhow are you\b": ["I am operating at peak efficiency, ready for your command.", "All systems nominal."],
        }

    def _load_memory(self) -> Dict:
        try:
            with open(self.memory_path, 'r') as f:
                return json.load(f)
        except Exception as e:
            logger.error(f"❌ NeuralBrain: Failed to load memory: {e}")
            return {}

    def resolve_perspective(self, text: str) -> Tuple[str, str]:
        """
        Determines the Subject and the Intent of the query.
        Returns: (subject, intent_key)
        Subjects: 'user', 'assistant', 'unknown'
        """
        text = text.lower()
        
        # Identity Separation Logic
        is_asking_about_user = any(ref in text for ref in ["my", " me", " i ", " am i", "i'm"])
        is_asking_about_assistant = any(ref in text for ref in ["your", "you ", "you're", "max"])
        
        # 1. Perspective Switch
        subject = "unknown"
        if is_asking_about_user: subject = "user"
        elif is_asking_about_assistant: subject = "assistant"
        
        # 2. Intent Extraction (Simplified)
        intent = "generic"
        if "name" in text: intent = "name"
        elif "who" in text: intent = "identity"
        elif "where" in text or "location" in text: intent = "location"
        elif "preference" in text: intent = "preference"
        elif "know about" in text: intent = "profile"
        elif "job" in text or "work" in text or "occupation" in text: intent = "occupation"
        
        return subject, intent

    def process(self, text: str) -> Optional[str]:
        if not text or not isinstance(text, str):
            return None
        text_clean = text.lower().strip()
        logger.info(f"🧠 Cognitive Core processing: '{text_clean}'")

        memories = self._load_memory() or {}
        identities = memories.get("identities", {})
        layers = memories.get("memory_layers", {})

        subject, intent = self.resolve_perspective(text_clean)

        # --- 1. PERSPECTIVE-BASED RESPONSE ENGINE ---
        if memories and subject == "user":
            user_info = identities.get("user", {})
            profile = layers.get("user_profile", {})
            
            if intent == "name" or intent == "identity":
                name = user_info.get("name")
                return f"You are {name}, Sir." if name else "I don't have your name on record yet, Sir."
            
            if intent == "location":
                loc = user_info.get("location")
                return f"Based on my records, you are in {loc}." if loc else "I am not sure of your current location, Sir."
            
            if intent == "occupation":
                occ = profile.get("occupation")
                return f"You are a {occ}, Sir." if occ else "I don't have your occupation recorded."

            if intent == "profile":
                facts = layers.get("facts", [])
                summary = f"You are {user_info.get('name')}. "
                if facts:
                    summary += f"I have {len(facts)} distinct facts in my neural buffer, including that you are a {profile.get('occupation')}."
                return summary

        elif memories and subject == "assistant":
            assistant_info = identities.get("assistant", {})
            
            if intent == "name":
                return f"My name is {assistant_info.get('name')}, your personal Neural Operating System."
            
            if intent == "identity":
                return f"I am {assistant_info.get('name')}. {assistant_info.get('persona')}."

        # --- 2. REFLEX LAYER (Bypasses Perspective) ---
        for pattern, responses in self.reflexes.items():
            if re.search(pattern, text_clean):
                resp = random.choice(responses)
                return resp() if callable(resp) else resp

        # --- 3. PROACTIVE LEARNING CATCH ---
        if (text_clean.startswith("my name is") or text_clean.startswith("i am ")) and "?" not in text_clean:
             return None # Let LLM/MemoryAgent handle the learning tag

        return None
