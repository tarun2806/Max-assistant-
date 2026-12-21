from pydantic import BaseModel
from typing import Optional, List, Dict, Any

class CommandRequest(BaseModel):
    command: str
    user_id: Optional[str] = "default_user"

class AuthRequest(BaseModel):
    image: str # Base64 string
