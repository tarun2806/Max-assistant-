# 🔥 MAX OS - Work Log & changelog

This log records all major engineering work performed to transform Maya into **MAX OS**.

## 📅 [Current Session] - Vibe Coder Protocol Upgrade

### 🧠 1. Brain/Hands Architecture Refactor

**Objective:** Decouple "Cognition" from "Execution" to prevent hallucinations and ensure stability.

* **Restructured Backend:** Created a new modular architecture in `backend/`.
  * `core/intent_decoder`: Rule-based Regex intent matching (Layer 0/1).
  * `core/planner`: Deterministic Reasoning Engine (Layer 2).
  * `core/memory`: Knowledge & Working Memory management.
  * `core/llm_engine`: Abstraction for Ollama (Mistral/Llama3/Phi).
  * `modules/`: Moved all "Skills" (File, App, System) here to act as "The Hands".
  * `adapters/`: Segregated I/O (Voice, API, Vision).
* **Orchestrator Update:** Rewrote `orchestrator.py` to pipeline these layers: Fast Route -> Command Agent -> Task Planner -> Intent Router -> LLM.

### 👁️ 2. Neural Vision Pipeline (Fixing "Blindness")

**Objective:** Fix Python 3.14 incompatibility and enable real object detection.

* **ONNX Transition:** Switched from `ultralytics` Pytorch runtime (broken on 3.14) to `opencv-python-headless` + `yolov8n.onnx`.
* **Preprocessing:** Added Gamma Correction (Alpha 1.2) to boost visibility in dim rooms.
* **Integration:** Wired Vision MCP to the Orchestrator for "Vision Reasoning" (Layer 3).
* **Lazy Loading:** Added graceful fallback if ONNX weights are missing.

### 🗣️ 3. Voice System Abstraction (Crash Prevention)

**Objective:** Prevent backend crashes on systems with missing audio drivers.

* **Patch:** Modified `wake_word_agent` and `stt_agent` to try/catch `pyaudio` and `sounddevice` imports.
* **Fallback:** If audio drivers fail, Voice Service disables itself instead of killing the main process.

### ⚡ 4. UI & Performance Tuning

**Objective:** Eliminate lag and improve user feedback.

* **Frontend Polish:** Updated `Home.jsx` to remove unused variables and stabilize the Camera Feed.
* **Location Caching:** Implemented 30-minute caching for IP-based geolocation to prevent API latency.
* **Camera Reactive Pulse:** Fixed the "black screen" issue by making the video stream state reactive in React.

---

## 📜 Historical Logs (Previous Sessions)

*(See `BRAIN_UPGRADE.md` and `VOICE_SYSTEM.md` for older logs)*
