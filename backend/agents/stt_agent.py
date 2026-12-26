"""
Speech-to-Text Agent
Uses faster-whisper for reliable local transcription
"""
import logging
import os
import numpy as np
from faster_whisper import WhisperModel
from typing import Optional
import subprocess

logger = logging.getLogger("STT_AGENT")

class STTAgent:
    def __init__(self, model_size: str = "base"):
        """
        Initialize STT with faster-whisper
        model_size: tiny, base, small, medium, large
        """
        self.model_size = model_size
        self.sample_rate = 16000
        self.temp_audio_path = "/tmp/max_audio_input.wav"
        self.sd = None
        self.sf = None
        
        # Audio dependencies
        try:
            import sounddevice as sd
            import soundfile as sf
            self.sd = sd
            self.sf = sf
        except ImportError:
             logger.warning("⚠️ sounddevice/soundfile not found. STT disabled.")

        try:
            logger.info(f"🧠 Loading Whisper model: {model_size}")
            # Local-only: never auto-download model weights at runtime
            self.model = WhisperModel(
                model_size,
                device="cpu",
                compute_type="int8",
                download_root="./models/whisper",
                local_files_only=True,
            )
            logger.info("✅ STT Agent ready")
        except Exception as e:
            logger.error(f"❌ STT Init Failed: {e}")
            # Do NOT raise, just degrade gracefully
    
    def record_audio(self, duration: int = 5) -> str:
        """
        Record audio from microphone
        Returns path to saved WAV file
        """
        if not self.sd or not self.sf:
            logger.error("❌ Audio capture unavailable")
            return None

        try:
            logger.info(f"🎤 Recording for {duration} seconds...")
            
            # Record audio
            audio_data = self.sd.rec(
                int(duration * self.sample_rate),
                samplerate=self.sample_rate,
                channels=1,
                dtype=np.int16
            )
            self.sd.wait()  # Wait for recording to finish
            
            # Save to WAV file
            self.sf.write(self.temp_audio_path, audio_data, self.sample_rate)
            logger.info(f"✅ Audio saved: {self.temp_audio_path}")
            
            return self.temp_audio_path
            
        except Exception as e:
            logger.error(f"❌ Recording Error: {e}")
            return None
    
    def transcribe(self, audio_path: Optional[str] = None) -> str:
        """
        Transcribe audio file to text
        If no path provided, uses last recorded audio
        """
        if not hasattr(self, 'model'):
            return "STT Model Unavailable"

        if not audio_path:
            audio_path = self.temp_audio_path
        
        if not os.path.exists(audio_path):
            logger.error(f"❌ Audio file not found: {audio_path}")
            return ""
            
        # 🔄 MANDATORY CONVERSION: WebM/Opus -> 16kHz Mono WAV
        # This ensures Whisper gets exactly what it needs, regardless of browser format.
        wav_path = f"{audio_path}.wav"
        created_wav = False
        try:
            logger.info(f"🔄 Converting {audio_path} to compatible WAV...")
            # -y: overwrite, -i: input, -ar: 16k rate, -ac: 1 channel, mono
            subprocess.run([
                "ffmpeg", "-y", "-i", audio_path, 
                "-ar", "16000", "-ac", "1", 
                wav_path
            ], check=True, capture_output=True)
            audio_path = wav_path
            created_wav = True
        except Exception as e:
            logger.error(f"❌ Audio Conversion Failed: {e}")
            # Try to continue with original, but it likely fails handled by Whisper
        
        try:
            logger.info(f"🧠 Transcribing with Faster-Whisper (VAD=OFF): {audio_path}")
            
            segments, info = self.model.transcribe(
                audio_path,
                language="en",
                beam_size=5,
                vad_filter=False # Disabled until onnxruntime is installed
            )
            
            segments = list(segments) # Force execution
            logger.info(f"🔢 Segments found: {len(segments)}")
            
            # Combine all segments
            text = " ".join(segment.text for segment in segments).strip()
            
            logger.info(f"✅ Transcription: '{text}'")
            
            # Validate result
            if not text:
                logger.warning("⚠️ Empty transcription detected")
                return ""
            
            return text
            
        except Exception as e:
            logger.error(f"❌ Transcription Error: {e}")
            return ""
        finally:
            if created_wav and os.path.exists(wav_path) and wav_path != self.temp_audio_path:
                try:
                    os.remove(wav_path)
                except OSError:
                    pass
    
    def listen_and_transcribe(self, duration: int = 5) -> str:
        """
        Convenience method: record + transcribe in one call
        """
        audio_path = self.record_audio(duration)
        if not audio_path:
            return ""
        
        text = self.transcribe(audio_path)
        
        # Cleanup
        try:
            if os.path.exists(audio_path):
                os.remove(audio_path)
        except:
            pass
        
        return text
