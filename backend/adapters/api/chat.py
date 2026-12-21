import json
import asyncio
from fastapi import APIRouter, UploadFile, File
from fastapi.responses import StreamingResponse
from models.schemas import CommandRequest
import numpy as np
import io
import wave

def create_chat_router(orchestrator, memory_manager, skill_manager):
    router = APIRouter(tags=["chat"])

    @router.post("/chat")
    async def chat(request: CommandRequest):
        # 🚀 NEW REACTIVE PIPELINE
        async def response_generator():
            async for event in orchestrator.execute(request.command):
                # We yield everything as SSE
                yield f"data: {json.dumps(event)}\n\n"
            
        return StreamingResponse(response_generator(), media_type="text/event-stream")
    
    return router
