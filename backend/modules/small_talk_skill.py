import pyjokes
from typing import List, Dict, Any
from .base import Skill

class SmallTalkSkill(Skill):
    @property
    def skill_name(self) -> str:
        return "small_talk"

    @property
    def description(self) -> str:
        return "Handles casual conversation, greetings, and jokes."

    @property
    def intents(self) -> List[str]:
        return ["greeting", "farewell", "tell_joke", "how_are_you", "thank_you"]

    @property
    def entities(self) -> List[str]:
        return []

    async def handle(self, intent: str, entities: Dict[str, Any], context: Dict[str, Any]) -> str:
        if intent == "greeting":
            return "Hello! I'm Max, your personal AI assistant. How can I help you today?"
        elif intent == "farewell":
            return "Goodbye! Feel free to call on me anytime. I'll be here."
        elif intent == "tell_joke":
            try:
                return pyjokes.get_joke()
            except:
                return "Why did the AI go to therapy? Because it had too many issues to process!"
        elif intent == "how_are_you":
            return "I'm operating at peak efficiency, thank you for asking! How can I assist you?"
        elif intent == "thank_you":
            return "You're welcome! It's my pleasure to help."
        
        return "I'm here and ready to chat. What's on your mind?"
