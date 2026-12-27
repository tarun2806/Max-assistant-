# MAX — Offline-First AI Desktop Assistant

> A local-first personal AI assistant combining conversational intelligence, voice interaction, computer vision, and permission-controlled macOS desktop automation.

![Platform: macOS Intel x86_64](https://img.shields.io/badge/platform-macOS%20x86__64-111317?style=flat-square)
![Policy: LOCAL__ONLY](https://img.shields.io/badge/inference-LOCAL__ONLY-34d399?style=flat-square)
![Frontend: React 19](https://img.shields.io/badge/frontend-React%2019%20%2B%20Vite-6ea8fe?style=flat-square)
![Backend: FastAPI](https://img.shields.io/badge/backend-Python%20%2F%20FastAPI-e2b96f?style=flat-square)
![Native Host: Swift WKWebView](https://img.shields.io/badge/native-Swift%20%2F%20WKWebView-9ca3af?style=flat-square)

MAX is a full-stack desktop AI assistant engineered for **privacy, local execution, and controlled automation**. It runs local language, speech, and vision models directly on a Mac—without requiring cloud API keys or sending prompts, screenshots, audio, or personal memory to external AI services.

### Project Overview

| Attribute | Details |
|---|---|
| **Project** | MAX |
| **Category** | Full Stack + Applied AI / Systems Engineering |
| **Application** | Native-wrapped macOS desktop AI assistant |
| **Frontend** | React 19, Vite (`rolldown-vite`), Tailwind CSS v4 |
| **Backend** | Python 3.12+, FastAPI, Uvicorn |
| **Desktop Integration** | Swift (`MaxLauncher.swift`, `MaxHost.swift`), `WKWebView`, macOS Accessibility & Vision APIs |
| **Communication** | REST APIs + ticket-authenticated WebSockets |
| **AI Inference** | Local GGUF models via `llama-cpp-python==0.3.38` |
| **Voice** | Local Vosk, faster-whisper, macOS `say` |
| **Vision** | Apple Vision OCR, OpenCV, local VLM integration (`MTMDChatHandler`) |
| **Storage** | Local SQLite with Fernet / macOS Keychain encryption |
| **Architecture** | Offline-first, immutable `LOCAL_ONLY` policy |

---

## Table of Contents

- [Why MAX?](#why-max)
- [Key Features](#key-features)
- [System Architecture](#system-architecture)
- [Technology Stack](#technology-stack)
- [AI/ML Implementation Details](#aiml-implementation-details)
- [Backend & API Reference](#backend--api-reference)
- [Security & Privacy Model](#security--privacy-model)
- [Project Structure](#project-structure)
- [Installation & Setup](#installation--setup)
- [Usage Guide](#usage-guide)
- [Testing & Quality Assurance](#testing--quality-assurance)
- [Performance & Hardware](#performance--hardware)
- [Current Limitations & Future Improvements](#current-limitations--future-improvements)
- [Engineering Highlights & Interview Guide](#engineering-highlights--interview-guide)
- [Screenshots](#screenshots)
- [Author & Links](#author--links)

---

## Why MAX?

Most desktop AI assistants rely on cloud APIs, introducing recurring costs, network dependency, and privacy exposure for screen contents, microphone audio, and personal context.

MAX explores how to build a **credible local-first alternative** that:
- Keeps inference, voice processing, OCR, and memory on the user's machine.
- Separates AI reasoning from desktop execution through explicit permission checks and single-use approval tokens.
- Pairs a calm, modern **Obsidian Glass** interface and **Living Orbital Intelligence** centerpiece with real system telemetry—never fabricated metrics.

---

## Key Features

### Conversational AI *(Implemented)*
- Local GGUF text inference via `llama-cpp-python` with streaming responses over WebSockets.
- Deterministic fast-path routing for utility commands (including timezone conversion) alongside `CognitionAgent` reasoning.
- On-demand model loading, idle unloading, and bounded context/thread controls.

### Voice Assistant *(Implemented — requires local models & macOS microphone permission)*
- Local wake-word listening (Vosk), speech-to-text (faster-whisper / Vosk), and text-to-speech (macOS `say`).
- Real-time voice state updates (`IDLE`, `LISTENING`, `RECORDING`, etc.), mute, interrupt, and stop controls.
- Half-duplex echo suppression and HMAC-authenticated microphone provenance markers for voice-driven confirmations.

### Computer Vision *(Implemented — camera off by default; requires local VLM weights for pixel reasoning)*
- Explicit camera activation (never implicit) with live preview and on-demand frame analysis.
- Native Apple Vision OCR for fast text extraction from screenshots and uploaded images.
- Local vision-language model (`MTMDChatHandler`) integration for pixel-level visual Q&A.
- Opt-in, motion-gated scene following (`Follow Scene`).

### Desktop & Browser Automation *(Implemented — approval-gated)*
- macOS Accessibility (`AX`) element discovery and `VerifiedTarget`-bound UI interactions.
- Managed Chrome automation via Chrome DevTools Protocol (`ManagedChromeBrowser`).
- Multi-step task orchestration (`AutonomousTaskEngine`) where consequential actions pause for single-use, parameter-bound confirmation tokens.

### Persistent Encrypted Memory *(Implemented — opt-in)*
- Disabled by default; stores only user-approved facts in local SQLite.
- Encrypted using Fernet with macOS Keychain key storage.
- Full authenticated search, edit, two-step delete, enable/disable toggle, and two-step clear-all controls.

### Real-Time Communication & Native macOS Experience *(Implemented)*
- Same-origin loopback proxy in `MaxLauncher.swift` keeps bearer tokens out of production JavaScript bundles.
- Short-lived, single-use WebSocket tickets with origin enforcement and automatic reconnect backoff (`useWebSocket.js`).
- Clean **Obsidian Glass** UI: live **Chat** panel on the left, permanently visible **Living Orbital Intelligence** core (`OrbitalCore.jsx` / `OrbitalCore.css`) in the center, and compact **Live Vision / System / Tasks / Memory** inspector cards on the right.

### Optional / Legacy Components *(Non-primary)*
- `OllamaProvider`: optional local inference adapter, disabled by default.
- `groq_client.py` / `groq_provider.py`: legacy cloud modules retained only for historical unit tests; **unreachable from production `LLMOrchestrator`**.
- `vision_server.py` / `yolov5n.onnx`: legacy standalone detector referenced by compatibility modules and security tests.
- `ml_skill.py`: legacy linear-trend predictive skill (separate from `SystemPredictor`).

---

## System Architecture

### Request & Execution Pipeline

```mermaid
flowchart LR
    U[User Input / Voice / Vision] --> FE[React Desktop UI]
    FE -->|"REST + Bearer / Proxy"| API[FastAPI Backend]
    FE <-->|"WS + Single-Use Ticket"| API
    API --> IR[IntentRouter & CognitionAgent]
    IR --> PL[Structured Task Planning]
    PL --> EN[AutonomousTaskEngine]
    EN --> PM[PermissionManager]
    PM -->|"Single-Use Token"| TR[ToolRegistry]
    TR --> EX[Local Execution: AX / Chrome CDP / Files]
    EX --> VR[Verification & Response]
    VR --> FE
    IR <--> LLM[LLMOrchestrator LOCAL_ONLY]
    IR <--> MEM[Encrypted SQLite Memory]
```

### Subsystem Component View

```mermaid
flowchart TB
    subgraph Native["Native macOS Host (Swift)"]
        ML[MaxLauncher.swift]
        MH[MaxHost.swift / WKWebView]
        ML --> MH
    end

    subgraph Frontend["Frontend (React 19 + Vite)"]
        UI[Home.jsx + Obsidian Glass Panels]
        ORB[OrbitalCore.jsx / CSS 3D + SVG]
        WS[useWebSocket.js]
    end

    subgraph Backend["Backend (Python / FastAPI)"]
        HTTP[api/http_server.py]
        BUS[core/agent_bus.py]
        COG[agents/cognition_agent.py]
        TASK[core/tasks/engine.py]
        MEM[core/memory/store.py]
    end

    subgraph LocalAI["Local AI & Native APIs"]
        LCPP[llama-cpp-python / GGUF]
        VLM[LocalVisionProvider + Apple Vision OCR]
        VOICE[Vosk / faster-whisper / macOS say]
        AX[macOS AX + ManagedChromeBrowser CDP]
    end

    MH --> UI
    UI --> ORB
    UI --> WS
    WS <--> HTTP
    HTTP --> BUS
    BUS --> COG
    BUS --> TASK
    COG --> LCPP
    COG --> VLM
    COG --> MEM
    BUS --> VOICE
    TASK --> AX
```

---

## Technology Stack

| Layer | Technologies | Why Used |
|---|---|---|
| **Frontend** | React 19, Vite (`rolldown-vite@7.2.5`), Tailwind CSS v4, Axios, Lucide React | Fast, responsive desktop UI with modular Obsidian Glass panels and lightweight CSS/SVG orbital animation |
| **Backend** | Python 3.12+, FastAPI `0.128.0`, Uvicorn `0.40.0`, Pydantic `2.12.5`, psutil `7.2.1` | Typed async REST/WebSocket APIs, structured validation, and real system telemetry |
| **AI / ML** | `llama-cpp-python==0.3.38`, external GGUF (`Qwen2.5`), `MTMDChatHandler` (`SmolVLM2`), Vosk `0.3.44`, `faster-whisper==1.2.1`, OpenCV `4.12.0.88`, `scikit-learn==1.8.0` | Local CPU-friendly LLM, VLM, speech recognition, image processing, and trend utilities without cloud APIs |
| **Native Desktop** | Swift, `WKWebView`, `pyobjc-framework-Cocoa`, `Quartz`, `Vision` | Native macOS windowing, allowlisted child-process launch, OCR, and Accessibility integration |
| **Security & Storage** | SQLite, `cryptography==46.0.3` (Fernet), macOS Keychain, HMAC provenance markers | Encrypted local-only persistence, constant-time auth, and tamper-resistant confirmation flows |
| **Testing & CI** | `pytest`, `node --test`, ESLint, `swiftc -typecheck`, GitHub Actions | Automated backend regression, frontend WS/OrbitalCore unit tests, lint/build, and macOS syntax checks |

*(Note: `framer-motion` is listed in `frontend/package.json` but has no active imports in the current UI.)*

---

## AI/ML Implementation Details

> **Important distinction:** MAX is an **AI application engineering and local inference orchestration project**—it does **not** train foundation models such as Qwen, SmolVLM2, or Whisper.

- **Text inference:** `LLMOrchestrator` enforces `LOCAL_ONLY` and routes requests to `LlamaCppProvider`, which loads a user-installed GGUF model on demand, streams tokens asynchronously, and releases memory on unload/shutdown.
- **Vision pipeline:** Combines fast native Apple Vision OCR (for text-centric requests) with a local VLM via `MTMDChatHandler` (for pixel-level visual understanding). Camera activation is always explicit.
- **Voice pipeline:** Uses local Vosk for wake-word/offline recognition, faster-whisper for transcription, and macOS `say` for speech synthesis. Task-associated speech launch is guarded by atomic single-use reservations (`launch_tts_if_current`).
- **Predictive ML vs. LLM reasoning:** Lightweight system trend utilities (`SystemPredictor` / legacy `MLSkill`) are completely separate from LLM reasoning and do not fabricate metrics.
- **Model files:** Large `.gguf` weights are intentionally **excluded from Git and `.app` bundles** and must be placed locally in the user's configured model directory.

---

## Backend & API Reference

Selected verified endpoints from `backend/api/http_server.py` (all routes except `GET /status` and ticket-authenticated `/ws` require bearer authentication):

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/status` | Public health check for startup & reconnect probes |
| `POST` | `/ws/ticket` | Issue a short-lived, single-use WebSocket auth ticket |
| `WS` | `/ws` | Real-time state, streaming responses, telemetry, and events |
| `POST` | `/input` | Authoritative text command / conversation pipeline |
| `GET` | `/llm/local/status` | Loaded model, threads, RSS, power/thermal status |
| `POST` | `/vision/ocr`, `/vision/analyze`, `/vision/screenshot` | Local OCR, image analysis, and screenshot capture |
| `POST` | `/vision/camera/analyze`, `GET /vision/camera/status` | Explicit camera frame analysis & capability check |
| `GET` / `POST` | `/tasks`, `/tasks/{task_id}/approve`, `/tasks/{task_id}/cancel` | Task creation, inspection, approval, and cancellation |
| `GET` / `POST` / `PUT` / `DELETE` | `/memory`, `/memory/status`, `/memory/toggle`, `/memory/{id}`, `/memory/clear` | Encrypted local memory management |
| `GET` / `PUT` / `POST` | `/system/overview`, `/system/monitoring/start`, `/system/preferences` | Real CPU/RAM/storage/battery metrics & app list |
| `GET` / `POST` / `PUT` | `/proactive/status`, `/proactive/insights`, `/proactive/evaluate` | Opt-in proactive insights & plan previews |
| `GET` / `POST` | `/voice/status`, `/voice/start`, `/voice/mute`, `/voice/stop`, `/voice/interrupt` | Local voice controller lifecycle |

---

## Security & Privacy Model

- **Immutable `LOCAL_ONLY`:** `enforce_local_only()` runs unconditionally in `LLMOrchestrator` (`__init__`, `generate`, `generate_stream`, `analyze_image`, `classify`). Injected `HYBRID`/`CLOUD_ONLY` routers and `ProviderKind.CLOUD` providers are rejected at construction and dispatch time.
- **No cloud fallback or API keys:** Core local workflows require zero cloud credentials.
- **Authentication & WebSocket hardening:** Constant-time bearer comparison (`MAX_ACCESS_TOKEN`), strict Host/Origin checks (no wildcard CORS), and single-use ticket consumption **before** `websocket.accept()`.
- **Fail-closed log redaction:** `_TicketQueryRedactionFilter` strips `?ticket=...` from both `uvicorn.access` and `uvicorn.error` and returns `False` on exception.
- **Child environment isolation:** `MaxLauncher.swift` and `launcher.py` construct strict allowlisted environments so unrelated shell secrets never leak into child processes.
- **Approval-gated automation:** Desktop and browser mutations require explicit single-use tokens bound to exact target identity (`VerifiedTarget`).

**Honest limitations:** Security controls protect against accidental cloud routing and unauthenticated local access, but the current macOS release candidate is **unsigned** (no Developer ID certificate available) and has not undergone a third-party penetration test.

---

## Project Structure

```text
Max-assistant-/
├── frontend/
│   ├── src/
│   │   ├── components/
│   │   │   ├── OrbitalCore.jsx        # Living Orbital Intelligence 3D CSS/SVG core
│   │   │   ├── OrbitalCore.css
│   │   │   ├── OnboardingModal.jsx
│   │   │   ├── ErrorBoundary.jsx
│   │   │   └── obsidian/              # ChatSidebar, RightInspector, Vision/Tasks/Memory/System/Proactive/Settings panels
│   │   ├── hooks/                     # useWebSocket, useVoiceStatus, useVision, useTasks, useMemory, useSystemIntel, useProactive
│   │   ├── layouts/                   # MaxMainLayout.jsx / .css
│   │   ├── pages/Home.jsx             # Main application controller
│   │   └── styles/globals.css         # Obsidian Glass design tokens
│   └── tests/                         # useWebSocket.test.mjs, orbitalCore.test.mjs
├── backend/
│   ├── api/http_server.py             # FastAPI REST & WebSocket gateway
│   ├── agents/                        # Cognition, Command, Listener, STT, TTS, Vision, WakeWord, etc.
│   ├── core/
│   │   ├── llm_engine/                # LlamaCppProvider, ModelManager, OllamaProvider, legacy Groq files
│   │   ├── vision/                    # LocalVisionProvider, Apple Vision OCR, temporal buffer
│   │   ├── voice/                     # Voice session, HMAC provenance markers
│   │   ├── control/                   # ManagedChromeBrowser (CDP), browser safety, dev tools
│   │   ├── platform/                  # macOS Accessibility (macos_ax.py)
│   │   ├── tasks/                     # AutonomousTaskEngine, ToolRegistry, permissions
│   │   ├── memory/                    # Encrypted SQLite PersonalMemoryStore
│   │   ├── system_intel/              # Hardware, battery, thermal & app monitoring
│   │   └── proactive/                 # Opt-in insight evaluation
│   ├── skills/                        # Legacy skill modules (e.g., ml_skill.py)
│   ├── main.py                        # FastAPI lifespan, resource registry & log redaction
│   └── requirements.lock.txt          # Authoritative pinned backend dependencies
├── native/macos/                      # MaxLauncher.swift, MaxHost.swift, Info.plist, max.entitlements
├── scripts/                           # build_macos_app.sh, sign_and_notarize.sh
├── tests/                             # Backend unit, integration & security regression suite
├── .github/workflows/ci.yml           # Frontend & macOS backend CI pipeline
├── MAX_FINAL_HANDOVER.md              # Engineering closure & handover summary
└── requirements.txt                   # Delegates to backend/requirements.lock.txt
```

---

## Installation & Setup

### Prerequisites
- macOS 14.0+ (Intel `x86_64` primary target)
- Python 3.12+
- Node.js 22+ and npm
- Homebrew `portaudio` (for PyAudio)

### 1. Install Dependencies
```bash
brew install portaudio
python3 -m pip install -r requirements.txt
npm --prefix frontend ci
```

### 2. Install Local Models (Separate from Git)
- Place your local text GGUF model (e.g., `Qwen2.5-1.5B-Instruct-Q4_K_M.gguf`) and optional VLM GGUF + mmproj in your configured local models directory (`MAX_MODELS_DIR` or `models/`).
- Place local speech models (`models/vosk-small`, `models/whisper`) if using offline voice features.

### 3. Configure Environment & Run (Development)
```bash
export MAX_ACCESS_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
python3 backend/main.py
npm --prefix frontend run dev
```
*(In development, optionally set `VITE_MAX_ACCESS_TOKEN` to match `MAX_ACCESS_TOKEN` so the Vite dev server authenticates against the local backend. Production builds never embed static tokens.)*

### 4. Grant macOS Permissions Manually
In **System Settings → Privacy & Security**, grant only the capabilities you choose to use:
- **Microphone** (voice commands)
- **Camera** (Live Vision)
- **Screen Recording** (screenshots & optional window titles)
- **Accessibility** (approved desktop automation)

---

## Usage Guide

1. **Start MAX** — Launch in dev mode or open the packaged `MAX-x86_64.app`. Confirm `LOCAL_ONLY` and `Ready · Local Only` appear in the top bar.
2. **Text Interaction** — Type in the left **Chat** panel (`⌘K` to focus).
3. **Voice Interaction** — Click **Start** in the Voice pill or toggle the mic button in the composer.
4. **Vision & OCR** — Open the **Live Vision** card in the right inspector to activate the camera, capture a screenshot, or upload an image.
5. **Tasks & Approvals** — Click **Tasks** to launch a goal or review pending steps; approve or deny protected actions using inline controls.
6. **Memory** — Click **Memory** (or open **Settings**) to enable encrypted local persistence, search, edit, or clear saved facts.

---

## Testing & Quality Assurance

Verified on the latest closure baseline (`main` @ `4eb9003`):

```bash
# Full backend regression (385 passed, 1 skipped)
python3 -B -m pytest tests/ -q --ignore=tests/test_gui_orchestrator.py

# Frontend ESLint (0 errors, 0 warnings)
npm --prefix frontend run lint

# Frontend unit tests (8 passed, 0 failed)
node --test frontend/tests/*.test.mjs

# Frontend production build
npm --prefix frontend run build

# Native Swift typecheck & shell syntax
swiftc -typecheck -target x86_64-apple-macosx14.0 native/macos/MaxLauncher.swift
bash -n scripts/build_macos_app.sh scripts/sign_and_notarize.sh
```

### Build Packaged Release Candidate (Intel `x86_64`)
```bash
MAX_TARGET_ARCH=x86_64 \
MAX_RELEASE_MODE=1 \
MAX_BUILD_DMG=1 \
MAX_PYTHON_RUNTIME_DIR="dist-release-candidate/python-312-x86_64" \
MAX_OUT_DIR="dist-release-candidate-final-handover" \
bash scripts/build_macos_app.sh
```

---

## Performance & Hardware

- **Tested hardware:** macOS `26.7.4` (`x86_64`), Intel Core i9-9880H @ 2.30 GHz, **16 GB RAM**.
- **Intended target:** Intel `x86_64` macOS laptops (including 8 GB target designs; **physical 8 GB RAM/swap benchmarking is not yet completed**).
- **Efficiency choices:** On-demand GGUF loading/unloading, bounded context/threads, pure CSS 3D + SVG `OrbitalCore` (no WebGL), `visibilitychange` animation suspension, and `prefers-reduced-motion` support.
- **Measured build artifact:** `MAX-x86_64.app` (`803M`), `MAX-x86_64.dmg` (`327M`, `hdiutil verify`: **VALID**).

---

## Current Limitations & Future Improvements

### Current Limitations
- Release candidate `.app`/`.dmg` is **unsigned** (no Apple Developer ID identity available for signing/notarization).
- Physical **8 GB Intel** RAM/swap qualification and a clean-profile interactive **macOS TCC** walkthrough are pending.
- GitHub Actions currently use major version tags (`@v4`/`@v5`) rather than immutable commit SHAs, and `backend/requirements.lock.txt` lacks `--hash=sha256:` digests.
- Legacy files (`groq_client.py`, `groq_provider.py`, `vision_server.py`, `yolov5n.onnx`) remain for test/compat references.

### Future Improvements
- Code signing and Apple notarization once Developer ID credentials are available.
- SHA-pinned CI actions and hash-locked Python requirements.
- Expanded automated evaluation benchmarks for LLM latency, OCR accuracy, and speech recognition quality.
- Native Apple Silicon (`arm64`) release packaging alongside Intel `x86_64`.

---

## Engineering Highlights & Interview Guide

### Technical Challenges & Decisions
- **Enforcing `LOCAL_ONLY` under dependency injection:** Discovered and closed a bypass where an injected `HYBRID` router could evade policy checks—now enforced unconditionally at construction and dispatch time in `LLMOrchestrator`.
- **WebSocket handshake hardening:** Moved single-use ticket consumption ahead of `websocket.accept()` and made Uvicorn `?ticket=` log redaction fail closed.
- **Safe native-to-web bridging:** `MaxLauncher.swift` isolates child environments via strict allowlists, proxies same-origin API requests so bearer tokens never enter JS, and dynamically propagates `MAX_CORS_ORIGINS` and `data-max-backend-port`.
- **Preventing unauthorized automation:** Accessibility and browser actions bind approval tokens to exact target identity (`VerifiedTarget`), and voice confirmations verify non-evicting, monotonic-expiry HMAC microphone provenance markers.
- **CPU-light visual identity:** Replaced a heavy 600-particle 2D canvas loop with a pure CSS 3D + SVG **Living Orbital Intelligence** core that pauses when hidden and respects reduced motion.

### What I Learned
- Designing strict security boundaries around autonomous desktop/browser automation.
- Orchestrating local LLM, VLM, and speech runtimes under real desktop memory and thermal constraints.
- Building deterministic async/concurrency tests for WebSockets, task cancellation, and TTS process ownership.
- Packaging React + FastAPI + bundled Python inside a native Swift `WKWebView` macOS app.

### Interview Discussion Topics
1. Why choose local GGUF inference over a cloud API for a desktop assistant?
2. How does `llama.cpp` execute quantized GGUF models on CPU?
3. How do you guarantee `LOCAL_ONLY` cannot be bypassed by injected routers or config overrides?
4. How does MAX prevent a stale or cancelled task from publishing results or speaking via TTS?
5. How does WebSocket ticket authentication work, and why consume the ticket before `accept()`?
6. How do Vosk and Whisper complement each other in a local voice pipeline?
7. How does MAX bind an approval token to an exact macOS Accessibility target?
8. How is persistent memory encrypted and isolated without exposing keys to child processes?
9. How does the native Swift host communicate dynamic backend ports securely to `WKWebView`?
10. How would you extend this architecture for multi-user or Apple Silicon deployments?

---

## Screenshots

*UI screenshots are not currently committed to the repository. Add verified captures under `docs/screenshots/` (e.g., Assistant Orbital Command Center, Live Vision, Tasks, System, Settings) and link them here.*

---

## Author & Links

- **Repository:** [tarun2806/Max-assistant-](https://github.com/tarun2806/Max-assistant-)
- **Owner:** `tarun2806` *(add portfolio, LinkedIn, or email links as desired)*
- **Additional Documentation:** [MAX_FINAL_HANDOVER.md](./MAX_FINAL_HANDOVER.md) · [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md) · [docs/EVENT_PROTOCOL.md](./docs/EVENT_PROTOCOL.md)
