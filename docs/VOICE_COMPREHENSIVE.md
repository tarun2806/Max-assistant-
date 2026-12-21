# MAX OS: Voice System Architecture & Troubleshooting

> **Comprehensive guide to the Voice Pipeline (STT/TTS), Microphone Locking, and known Fixes.**

---

## 🎙️ 1. Voice System Architecture (v1.7)

MAX OS supports **optional voice interaction** while maintaining the stable text-first core.

### The Pipeline

```
1. Wake Word Detection ("Hey Max")
   ↓
2. Audio Recording (5 seconds)
   ↓
3. Speech-to-Text (faster-whisper / Vosk fallback)
   ↓
4. Text Pipeline (existing MAX OS logic)
   ↓
5. Text-to-Speech (piper-tts)
```

### Components

- **Wake Word**: Porcupine (lightweight, currently disabled due to missing audio drivers).
- **STT**: `faster-whisper` (primary) -> `Vosk` (fallback).
- **TTS**: `piper-tts` (fast, natural).

### Production Resilience

- **Voice runs in background thread**: It never blocks the main API.
- **Graceful Degradation**: If `pyaudio` or `sounddevice` are missing (as in some cloud environments), the Voice Service **auto-disables** itself to prevent crashes.

---

## 🔒 2. Exclusive Mic Access (The "Mic Lock")

To preventing browser/backend conflicts, we implemented a **Three-Layer Protection System**.

### Layer 1: Backend Lock (`asyncio.Lock`)

* **Location:** `/backend/core/stt_manager.py`
- **Mechanism:** `async with self._transcription_lock:`
- **Effect:** Only ONE transcription can run at a time. Queues others.

### Layer 2: Health Check Endpoint

* **Endpoint:** `GET /system/health`
- **New Field:** `"busy": true/false`
- **Effect:** Frontend checks this before attempting to record.

### Layer 3: Frontend Guard

* **Location:** `useVoice.js`
- **Logic:** If `health.busy === true`, the record button is visually disabled and clicks are blocked.

---

## 🛠️ 3. Troubleshooting & Fixes (STT)

### Issue: "STT Unavailable" or Silent Crashes

**Fix Applied:**

1. **Background Service**: STT now initializes on boot in a separate thread.
2. **Health Monitoring**: `/system/health` exposes real status.
3. **Hard Timeouts**: 8-second limit on transcription to prevent hangs.
4. **Graceful Imports**: If `sounddevice` is missing, we catch the `ImportError` and log a warning instead of crashing.

### Issue: "Whisper not installed"

**Root Cause:** `faster-whisper` depends on `av` and `ffmpeg` which may be missing on some OS versions.
**Fix Applied:**

1. **Dual-Engine Fallback**: We added **Vosk** (lightweight, 40MB) as a backup.
2. **Auto-Switching**: If Whisper fails to load, the system transparently switches to Vosk.

### Issue: Audio Driver Missing (PyAudio)

**Fix Applied:**

1. **Lazy Imports**: `import pyaudio` is now inside the `start()` method, wrapped in try/catch.
2. Now the system can run on a headless server without `portaudio` installed.

---

## 📡 API Reference

### Start Voice Mode

```bash
POST /voice/start
```

### Stop Voice Mode

```bash
POST /voice/stop
```

### Check Status

```bash
GET /voice/status
```

---

*End of Documentation.*
