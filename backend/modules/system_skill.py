import datetime
from typing import List, Dict, Any
from .base import Skill

class SystemSkill(Skill):
    @property
    def skill_name(self) -> str:
        return "system"

    @property
    def description(self) -> str:
        return "Handles time, date, and basic calculations."

    @property
    def intents(self) -> List[str]:
        return ["get_time", "get_date", "calculate", "set_user_name", "purge_all"]

    @property
    def entities(self) -> List[str]:
        return ["expression"]

    async def handle(self, intent: str, entities: Dict[str, Any], context: Dict[str, Any]) -> str:
        if intent == "get_time":
            return f"The current time is {datetime.datetime.now().strftime('%I:%M %p')}."
        elif intent == "get_date":
            return f"Today is {datetime.datetime.now().strftime('%A, %B %d, %Y')}."
        elif intent == "calculate":
            expr = entities.get("expression")
            try:
                # Basic safety check (in production use a proper math parser)
                result = eval(expr, {"__builtins__": None}, {})
                return f"The result is {result}."
            except:
                return "I couldn't calculate that. Please provide a valid expression."
        elif intent == "set_user_name":
            name = entities.get("name", "User")
            return f"Understood. I'll refer to you as {name.title()} from now on."
        elif intent == "purge_all":
            memory = context.get("memory_manager")
            if memory:
                memory.purge_all()
                return "Neural context purged. I have been reset to core defaults."
            return "Memory system access denied."
        return "System skill intent not recognized."
