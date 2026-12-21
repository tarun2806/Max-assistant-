"""
Wake Word Detection Agent - Abstracted to prevent import errors if PyAudio is missing
"""
import struct
import math
import time
import logging
from typing import Callable

logger = logging.getLogger("WAKE_WORD")

class WakeWordDetector:
    def __init__(self, keyword: str = "hey max", on_wake: Callable = None):
        self.keyword = keyword 
        self.on_wake = on_wake
        self.running = False
        self.audio = None
        self.stream = None
        self.pyaudio = None
        
        # Energy Thresholds
        self.THRESHOLD = 3000
        self.CHUNK = 1024
        self.RATE = 16000
        
        try:
            import pyaudio
            self.pyaudio = pyaudio
        except ImportError:
            logger.warning("⚠️ PyAudio not installed. Voice detection disabled.")

    def _get_rms(self, block):
        """Calculate Root Mean Square amplitude"""
        count = len(block) / 2
        format = "%dh" % (len(block) / 2)
        shorts = struct.unpack(format, block)
        sum_squares = 0.0
        for sample in shorts:
            n = sample * 1.0
            sum_squares += n * n
        return math.sqrt(sum_squares / count)

    def start(self):
        """Start listening for sound energy"""
        if not self.pyaudio:
            logger.error("❌ Cannot start VAD: PyAudio missing")
            return

        self.running = True
        try:
            self.audio = self.pyaudio.PyAudio()
            self.stream = self.audio.open(
                format=self.pyaudio.paInt16,
                channels=1,
                rate=self.RATE,
                input=True,
                frames_per_buffer=self.CHUNK
            )
            
            logger.info(f"🎧 VAD Listener started (Threshold: {self.THRESHOLD})")
            
            self.last_level_emit = 0
            
            while self.running:
                try:
                    from core.kernel_state import kernel_state, SystemState
                    block = self.stream.read(self.CHUNK, exception_on_overflow=False)
                    rms = self._get_rms(block)
                    
                    # 🛡️ Throttled Audio Level Emission (Backpressure at source)
                    current_time = time.time()
                    if current_time - self.last_level_emit > 0.05: # 20Hz max
                        # Suppress in DEGRADED mode to save bandwidth
                        if kernel_state.get_state() != SystemState.DEGRADED:
                            self.bus.emit("AUDIO_LEVEL", {"level": int(rms)}, priority=20) # Low priority
                        self.last_level_emit = current_time

                    if rms > self.THRESHOLD:
                        logger.info(f"🔊 Sound detected (Energy: {int(rms)})")
                        if self.on_wake:
                            self.on_wake()
                            time.sleep(1) 
                except Exception as e:
                    logger.error(f"Stream read error: {e}")
                    time.sleep(0.1)
                    
            self.stream.stop_stream()
            self.stream.close()
            self.audio.terminate()
            
        except Exception as e:
            logger.error(f"❌ VAD Init Failed: {e}")
            self.running = False
    
    def stop(self):
        self.running = False
