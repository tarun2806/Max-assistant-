import logging
import os
import time
import subprocess
import json
import numpy as np
from typing import Dict, Any, List, Optional
from core.agent_bus import AgentBus
from hardware_io.stt import STTEngine

logger = logging.getLogger("LISTENER_AGENT")

class ListenerAgent:
    """
    MAX OS v4.0 Reflex-Aware Listening Agent
    Responsibility: Multi-stage Streaming Transcription -> Reflex Triggering.
    Implemented with Rolling Window Chunks (2-3s) for sub-second latency.
    """
    def __init__(self, bus: AgentBus):
        self.bus = bus
        self.stt = STTEngine()
        self.bus.subscribe("AUDIO_INPUT", self.handle_audio)
        self.bus.subscribe("STOP_LISTENER", self.stop_processing)
        self.is_processing = False
        self.current_request_id = None
        self.last_audio_time = time.time()

    def _get_duration(self, path: str) -> float:
        try:
            cmd = [
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", path
            ]
            output = subprocess.check_output(cmd).decode().strip()
            return float(output)
        except:
            return 0.0

    def _cleanup_owned_temp(self, path: Optional[str], cleanup_after: bool) -> None:
        if not cleanup_after or not path:
            return
        for candidate in (path, f"{path}.normalized.wav"):
            try:
                if os.path.isfile(candidate) and not os.path.islink(candidate):
                    os.remove(candidate)
            except OSError:
                pass

    def handle_audio(self, payload: Dict[str, Any]):
        path = payload.get("path")
        request_id = payload.get("request_id")
        context = payload.get("context", {})
        is_archival = context.get("purpose") == "archival"
        cleanup_after = bool(payload.get("cleanup_after"))
        
        self.last_audio_time = time.time()
        self.current_request_id = request_id
        self.is_processing = True
        
        if not path or not os.path.exists(path):
            logger.error("❌ Listener: Invalid audio path.")
            self.is_processing = False
            self._cleanup_owned_temp(path, cleanup_after)
            return

        # 🚀 ARCHIVAL MODE (Slow Path / Memory Only)
        if is_archival:
            logger.info(f"💾 Listener: Processing archival audio for {request_id}...")
            try:
                # Full File Transcription (High Fidelity)
                full_text = self.stt.transcribe(path).strip()
                if full_text:
                    logger.info(f"💾 Archival Result: '{full_text}'")
                    # 1. Save to Memory
                    self.bus.emit("SAVE_MEMORY", {
                        "text": full_text,
                        "request_id": request_id, 
                        "source": "voice_archival"
                    })
                    # 2. Semantic Indexing (Implicit via MemoryAgent)
            except Exception as e:
                logger.error(f"❌ Archival Failed: {e}")
            finally:
                self.is_processing = False
                self._cleanup_owned_temp(path, cleanup_after)
            return

        # ⚡ INTERACTIVE MODE (Legacy/Backend-Only Clients)
        duration = self._get_duration(path)
        logger.info(f"🎙️ Listener: Streaming {duration:.1f}s audio for {request_id}")
        
        # 0. INTERRUPT
        self.bus.emit("STOP_OUTPUT", {})
        
        # 1. ROLLING WINDOW PROCESSING (Requirement: 2-3s overlapping chunks)
        # Slicing the file manually allows us to trigger reflexes MUCH faster than waiting for Whisper
        # to process the entire recording or even full segments.
        
        full_transcript = ""
        last_processed_text = ""
        
        # Config
        window_size = 3.0
        step_size = 1.5 # 50% overlap
        
        try:
            current_start = 0.0
            while current_start < duration:
                if not self.is_processing: break
                
                # Extract chunk using ffmpeg (very fast)
                chunk_path = f"{path}_chunk_{current_start}.wav"
                try:
                    subprocess.run([
                        "ffmpeg", "-y", "-ss", str(current_start), "-t", str(window_size),
                        "-i", path, "-ar", "16000", "-ac", "1", chunk_path
                    ], check=False, capture_output=True, timeout=15)

                    chunk_text = self.stt.transcribe(chunk_path).strip()
                    if chunk_text:
                        if chunk_text.lower() not in full_transcript.lower():
                            full_transcript = f"{full_transcript} {chunk_text}".strip()
                            self.bus.emit("PARTIAL_TRANSCRIPT", {
                                "text": full_transcript,
                                "request_id": request_id
                            })
                            self.bus.emit("UI_TEXT", {"text": f"Heard: {full_transcript}..."})
                finally:
                    if os.path.exists(chunk_path):
                        try:
                            os.remove(chunk_path)
                        except OSError:
                            pass

                current_start += step_size

            # 2. FINALIZATION / COGNITIVE HANDOFF
            if self.is_processing and full_transcript:
                logger.info(f"📝 Listener: Final Sequence -> '{full_transcript}'")
                from core.voice.session import issue_voice_provenance_marker
                ctx = payload.get("context") or {}
                sid = payload.get("session_id") or (ctx.get("session_id") if isinstance(ctx, dict) else "") or ""
                rid = str(request_id or "")
                self.bus.emit("VOICE_TEXT", {
                    "text": full_transcript,
                    "source": "voice",
                    "session_id": sid,
                    "request_id": request_id,
                    "_voice_provenance": issue_voice_provenance_marker(sid, rid),
                    "context": ctx,
                })
        
        except Exception as e:
            logger.error(f"❌ Listener Streaming Error: {e}")
        finally:
            self.is_processing = False
            self._cleanup_owned_temp(path, cleanup_after)

    def stop_processing(self, payload: Dict[str, Any]):
        if payload.get("request_id") == self.current_request_id:
            logger.info("🛑 Listener: Stopping stream (Reflex Intercept).")
            self.is_processing = False

    def stop(self):
        self.is_processing = False
        self.stt.unload_model()

    def heartbeat(self):
        # RESOURCE GUARD: Unload Whisper only when idle > 5 min and NOT actively processing
        if not self.is_processing and (time.time() - self.last_audio_time > 300):
            logger.info("Listener: Unloading STT model due to inactivity.")
            self.stt.unload_model()

        self.bus.emit("AGENT_HEARTBEAT", {"agent": "listener_agent"})
