from fastapi import APIRouter, HTTPException, UploadFile, File
from pydantic import BaseModel
from core.orchestrator import Orchestrator
import json
import os
import tempfile
from mcp_servers.vision.vision_server import vision_service

router = APIRouter(tags=["input"])

class InputRequest(BaseModel):
    text: str

def create_input_router(orchestrator: Orchestrator, stt_instance=None):
    router = APIRouter(tags=["input"])

    @router.post("/input")
    async def handle_input(payload: InputRequest):
        text = payload.text.strip()
        print(f"📥 INPUT RECEIVED: '{text}'")

        if not text:
            raise HTTPException(status_code=400, detail="Empty input")

        full_response = ""
        events = []
        
        async for event in orchestrator.execute(text):
            events.append(event)
            if event["type"] in ["chunk", "result"]:
                if "data" in event:
                    full_response += event["data"]
            elif event["type"] == "done":
                 full_response = event.get("full_response", full_response)

        return {
            "status": "ok",
            "response": full_response,
            "events": events
        }

    @router.post("/voice-input")
    async def handle_voice_input(file: UploadFile = File(...)):
        """Receives audio file, transcribes to text, returns text"""
        print(f"🎙️ VOICE INPUT: Received file {file.filename}")
        
        # 1. Save to temp file
        with tempfile.NamedTemporaryFile(delete=False, suffix=".webm") as tmp:
            tmp.write(await file.read())
            tmp_path = tmp.name
            
        try:
            # 2. Transcribe using provided instance (pre-loaded)
            if stt_instance:
                text = stt_instance.transcribe(tmp_path)
            else:
                # Fallback: Lazy load once and cache if possible (but we passed it in)
                from agents.stt_agent import STTAgent
                _stt = STTAgent(model_size="base") # Use the pre-downloaded base model
                text = _stt.transcribe(tmp_path)
            
            os.unlink(tmp_path) # Cleanup
            
            print(f"📝 TRANSCRIBED: '{text}'")
            return {"status": "ok", "text": text}
            
        except Exception as e:
            if os.path.exists(tmp_path): os.unlink(tmp_path)
            print(f"❌ STT ERROR: {e}")
            return {"status": "error", "message": str(e)}

    @router.post("/vision-input")
    async def handle_vision_input(file: UploadFile = File(...)):
        """Receives image file, analyzes it, returns facts"""
        print(f"👁️ VISION INPUT: Received file {file.filename}")
        
        image_bytes = await file.read()
        
        try:
            # Process using vision service
            results = vision_service.analyze_image_bytes(image_bytes)
            print(f"🎯 VISION RESULTS: {results}")
            
            # Record in Memory so the Brain knows what it saw
            if results.get("status") == "success":
                fact = f"System saw: {', '.join(results.get('detected_objects', []))} in {results.get('report')} light."
                orchestrator.memory_manager.add_interaction("system", fact, {"type": "vision_facts", "data": results})

            return results
            
        except Exception as e:
            print(f"❌ VISION ERROR: {e}")
            return {"status": "error", "message": str(e)}

    return router
