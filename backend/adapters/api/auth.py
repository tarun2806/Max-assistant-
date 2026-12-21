from fastapi import APIRouter
from pydantic import BaseModel
from typing import List, Optional
from utils.face_utils import enroll_face_batch, verify_face_biometrics

router = APIRouter(prefix="/auth", tags=["auth"])

class AuthRequest(BaseModel):
    image: str

class EnrollRequest(BaseModel):
    images: List[str]

@router.post("/enroll")
async def enroll_owner(request: EnrollRequest):
    """
    Saves a cluster of face samples for robust identification.
    """
    success, message = enroll_face_batch(request.images)
    return {"success": success, "message": message}

@router.post("/verify")
async def verify_face(request: AuthRequest):
    """
    Live biometric verification against stored cluster.
    """
    authenticated, message, conf = verify_face_biometrics(request.image)
    
    if message == "needs_enrollment":
        return {"authenticated": True, "needs_enrollment": True, "message": "INITIALIZE ENROLLMENT"}
        
    return {
        "authenticated": authenticated,
        "message": message,
        "confidence": conf,
        "user": "Tarun S" if authenticated else None
    }
@router.post("/register")
async def legacy_register(request: AuthRequest):
    """Fallback for old registration logic."""
    success, message = enroll_face_batch([request.image])
    return {"success": success, "message": message}
