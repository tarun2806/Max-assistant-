from abc import ABC, abstractmethod
from typing import List, Dict, Any

class Skill(ABC):
    @property
    @abstractmethod
    def skill_name(self) -> str:
        pass

    @property
    @abstractmethod
    def description(self) -> str:
        pass

    @property
    @abstractmethod
    def intents(self) -> List[str]:
        pass

    @property
    @abstractmethod
    def entities(self) -> List[str]:
        pass

    @abstractmethod
    async def handle(self, intent: str, entities: Dict[str, Any], context: Dict[str, Any]) -> str:
        pass

    def to_json(self):
        return {
            "skill_name": self.skill_name,
            "description": self.description,
            "intents": self.intents,
            "entities": self.entities
        }
