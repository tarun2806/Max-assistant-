"""
Voice Service - Main Voice Loop
Orchestrates: Wake Word → STT → MAX OS → TTS
"""
import threading
import logging
import asyncio
from typing import Optional
from agents.wake_word_agent import WakeWordDetector
from agents.stt_agent import STTAgent
from agents.tts_agent import TTSAgent

logger = logging.getLogger("VOICE_SERVICE")

class VoiceService:
    def __init__(self, orchestrator):
        """
        Initialize voice service
        orchestrator: MAX OS Orchestrator instance
        """
        self.orchestrator = orchestrator
        self.enabled = False
        self.thread = None
        
        # Initialize voice agents
        try:
            self.stt = STTAgent(model_size="base")
            self.tts = TTSAgent()
            self.wake_word = WakeWordDetector(
                keyword="hey max",
                on_wake=self.on_wake_word_detected
            )
            logger.info("✅ Voice Service initialized")
        except Exception as e:
            logger.error(f"❌ Voice Service Init Failed: {e}")
            self.enabled = False
    
    def on_wake_word_detected(self):
        """Called when Sound is detected (VAD)"""
        logger.info("🎙️ Sound detected - Recording...")
        
        # VAD Triggered: User is ALREADY speaking.
        # Don't play "Yes?" sound as it interrupts flow.
        
        # Record user's command
        text = self.stt.listen_and_transcribe(duration=5)
        
        if not text:
            # Ghost trigger / Noise
            logger.info("Noise ignored.")
            return
        
        logger.info(f"📝 Transcribed: '{text}'")
        
        # Process through MAX OS
        try:
            # Execute command
            # For VAD, we might want to check if "Max" is in text?
            # For now, we process everything to enable natural flow
            response = asyncio.run(self._execute_command(text))
            
            if response:
                logger.info(f"💬 MAX response: '{response}'")
                self.tts.speak_async(response)
            else:
                self.tts.speak_async("I didn't quite get that.")
                
        except Exception as e:
            logger.error(f"❌ Command execution error: {e}")
    
    async def _execute_command(self, text: str) -> str:
        """Execute command through orchestrator and collect response"""
        full_response = ""
        
        async for event in self.orchestrator.execute(text):
            if event.get("type") == "result":
                full_response += event.get("data", "")
            elif event.get("type") == "chunk":
                full_response += event.get("data", "")
            elif event.get("type") == "done":
                full_response = event.get("full_response", full_response)
        
        return full_response.strip()
    
    def start(self):
        """Start voice service in background thread"""
        if self.enabled:
            logger.warning("⚠️ Voice service already running")
            return
        
        self.enabled = True
        self.thread = threading.Thread(target=self._run_loop, daemon=True)
        self.thread.start()
        logger.info("🎙️ Voice Service started")
    
    def _run_loop(self):
        """Main voice loop (runs in background)"""
        try:
            self.wake_word.start()
        except Exception as e:
            logger.error(f"❌ Voice loop error: {e}")
            self.enabled = False
    
    def stop(self):
        """Stop voice service"""
        self.enabled = False
        if self.wake_word:
            self.wake_word.stop()
        logger.info("🛑 Voice Service stopped")
    
    def get_status(self) -> dict:
        """Get current voice service status"""
        return {
            "enabled": self.enabled,
            "stt_ready": hasattr(self, 'stt') and self.stt is not None,
            "tts_ready": hasattr(self, 'tts') and self.tts is not None,
            "wake_word_ready": hasattr(self, 'wake_word') and self.wake_word is not None
        }
