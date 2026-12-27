# MAX — Final Project Handover

**Final Baseline:** `main` @ `4eb9003d4e46d33e0db515e9df64bc49b057ca72` (synced with `origin/main`)  
**Target Platform:** macOS Intel `x86_64` (macOS 14.0+ deployment target)  
**Policy:** Immutable `LOCAL_ONLY` — no cloud inference, no Groq fallback, no external telemetry, no automatic model downloads.

---

## 1. Purpose & Architecture

MAX is a privacy-first, local-only macOS personal AI assistant combining:
- **Frontend (`frontend/`):** React 19, Vite (`rolldown-vite`), Tailwind CSS v4, Lucide icons. Features the **Obsidian Glass** theme, a permanently visible **Living Orbital Intelligence** core (`OrbitalCore.jsx` / `OrbitalCore.css`), a left live chat panel (`ChatSidebar.jsx`), and a compact right inspector (`RightInspector.jsx`) with dismissible overlays for Vision, Tasks, Memory, System, Proactive, and Settings.
- **Backend (`backend/`):** Python 3.12+ / FastAPI / Uvicorn with an event-driven `AgentBus`, `IntentRouter`, `CognitionAgent`, `AutonomousTaskEngine`, `ToolRegistry`, `PermissionManager`, `ManagedChromeBrowser` (CDP), native macOS Accessibility (`macos_ax.py`), encrypted local SQLite memory (`PersonalMemoryStore`), and strict `LOCAL_ONLY` `LLMOrchestrator`.
- **Native macOS Host (`native/macos/`):** `MaxLauncher.swift` (allowlisted child env injection, ephemeral session token, same-origin proxy, dynamic `MAX_CORS_ORIGINS` and `data-max-backend-port`), `MaxHost.swift` (`WKWebView`), hardened entitlements (`max.entitlements`), and privacy usage descriptions (`Info.plist`).

---

## 2. AI / ML, Voice & Vision Stack

| Capability | Implementation | Notes |
|---|---|---|
| Local Text LLM | `llama-cpp-python==0.3.38` + external GGUF | Expects local GGUF in user model directory (not bundled in Git or `.app`). Tested previously with `Qwen2.5-1.5B-Instruct-Q4_K_M.gguf`. |
| Local Vision VLM | `MTMDChatHandler` / `LocalVisionProvider` | External GGUF + mmproj (`SmolVLM2-500M-Video-Instruct-Q8_0.gguf`). |
| Lightweight OCR | Apple Vision (`pyobjc-framework-Vision`) + OpenCV | Native macOS local OCR; camera never activates automatically. |
| Voice & Wake Word | Vosk + faster-whisper + macOS `say` | Local speech pipeline; `models/vosk-small` and `models/whisper` expected locally. |
| Optional Local Adapter | `OllamaProvider` | Disabled by default. |
| Legacy (Non-Production) | `groq_client.py`, `groq_provider.py`, `vision_server.py`, `yolov5n.onnx` | Unreachable from production `LLMOrchestrator` / startup; retained only for legacy unit-test/compat imports. |

---

## 3. Security & Privacy Design

- **Immutable `LOCAL_ONLY`:** `enforce_local_only()` runs unconditionally in `LLMOrchestrator` (`__init__`, `generate`, `generate_stream`, `analyze_image`, `classify`) and rejects injected `HYBRID`/`CLOUD_ONLY` routers or `ProviderKind.CLOUD` providers both at construction and at dispatch time. `Settings.validate()` rejects any non-`LOCAL_ONLY` mode.
- **Auth & WebSocket Hardening:** All API routes require constant-time bearer token auth (`MAX_ACCESS_TOKEN`), Host/Origin checks, and no wildcard CORS. `/ws` validates Origin and consumes a single-use short-lived ticket **before** calling `websocket.accept()`. Uvicorn access/error logs redact `?ticket=...` and fail closed on filter exceptions.
- **Permissions & Approvals:** Consequential desktop, browser, and task actions pause for explicit single-use confirmation tokens tied to exact target identity (`VerifiedTarget`). Voice confirmations require non-evicting, monotonic-expiry HMAC microphone provenance markers.
- **Memory & Storage:** Local SQLite database encrypted via Fernet / Keychain. No real secrets, tokens, or DB files are committed or bundled into `.app`.

---

## 4. Developer Commands

### Install
```bash
# Backend (authoritative lockfile; root requirements.txt delegates to it)
brew install portaudio
python3 -m pip install -r requirements.txt

# Frontend
npm --prefix frontend ci
```

### Run (Development)
```bash
export MAX_ACCESS_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
python3 backend/main.py
npm --prefix frontend run dev
```
*(Optional: set `VITE_MAX_ACCESS_TOKEN` in dev only to match `MAX_ACCESS_TOKEN`. Production builds never embed static tokens.)*

### Test
```bash
# Full backend regression
python3 -B -m pytest tests/ -q --ignore=tests/test_gui_orchestrator.py

# Frontend lint, unit tests, and production build
npm --prefix frontend run lint
node --test frontend/tests/*.test.mjs
npm --prefix frontend run build

# Native Swift typecheck & shell syntax
swiftc -typecheck -target x86_64-apple-macosx14.0 native/macos/MaxLauncher.swift
bash -n scripts/build_macos_app.sh scripts/sign_and_notarize.sh
```

### Build & Release (Intel `x86_64`)
```bash
MAX_TARGET_ARCH=x86_64 \
MAX_RELEASE_MODE=1 \
MAX_BUILD_DMG=1 \
MAX_PYTHON_RUNTIME_DIR="dist-release-candidate/python-312-x86_64" \
MAX_OUT_DIR="dist-release-candidate-final-handover" \
bash scripts/build_macos_app.sh

# Signing & notarization (requires Developer ID credentials)
MAX_TARGET_ARCH=x86_64 \
MAX_OUT_DIR="dist-release-candidate-final-handover" \
DEVELOPER_ID_IDENTITY="Developer ID Application: <NAME> (<TEAMID>)" \
NOTARY_PROFILE="<keychain-profile>" \
bash scripts/sign_and_notarize.sh
```

---

## 5. Final Verification Snapshot

- **Machine:** macOS `26.7.4` (`Build 25G429`), `x86_64`, `Intel(R) Core(TM) i9-9880H CPU @ 2.30GHz`, 16 GB RAM, 488 GiB free disk.
- **Backend Regression:** `385 passed, 1 skipped in 121.86s` (exit `0`).
- **Frontend ESLint & Tests:** `0` errors/warnings; `8 pass, 0 fail` (exit `0`).
- **Python AST / Shell / Swift:** `AST OK: 171 files`; `bash -n` and `swiftc -typecheck` passed (exit `0`).
- **Final Release Candidate:** `dist-release-candidate-final-handover/`
  - `MAX-x86_64.app`: `803M` (`MAX`, `MaxHost`, bundled `python3` all verified `x86_64`; native extension audit passed; fresh `OrbitalCore` frontend assets bundled; zero `.env`/`.db`/`.key`/`.vault_key`/`.gguf` files bundled).
  - `MAX-x86_64.dmg`: `327M`, SHA-256 `330abb9e5b9ac9d9e7fe1afb35734aefecd8853b56bf2f5e62cb48d80a80cc94`, `hdiutil verify`: **VALID**.

---

## 6. Known Limitations & Unverified Items

1. **Unsigned Release Candidate:** `0 valid identities found` — Apple Developer ID signing and notarization are required before external distribution.
2. **Interactive macOS TCC Walkthrough:** Full clean-profile interactive grants for Microphone, Camera, Screen Recording, Accessibility, and Apple Events were not re-run in this closure session.
3. **8 GB Intel Qualification:** Verification ran on a 16 GB Intel i9; physical 8 GB RAM/swap qualification has not been executed.
4. **Supply-Chain Pinning:** GitHub Actions in `.github/workflows/ci.yml` use major tags (`@v4`/`@v5`) rather than immutable commit SHAs, and `backend/requirements.lock.txt` pins versions without `--hash=sha256:` digests.
5. **Unused Frontend Dependency:** `framer-motion` remains in `frontend/package.json` with zero active imports.
6. **Legacy Compat Files Retained:** `groq_client.py`, `groq_provider.py`, `vision_server.py`, and `yolov5n.onnx` are preserved because legacy unit tests or compat modules still import them.
