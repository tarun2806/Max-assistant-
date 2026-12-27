# MAX AI - Privacy-First Local AI Assistant

<div align="center">
  <h3>Local-Only macOS Personal AI Assistant</h3>
</div>

**MAX** (formerly Maya) is a local-only macOS personal AI assistant powered by local GGUF inference (`llama-cpp-python`), offline voice (Vosk + faster-whisper + macOS `say`), native Apple Vision OCR, encrypted local SQLite memory, and permission-gated macOS desktop automation.

## Security & Offline Policy

- **Immutable `LOCAL_ONLY` inference:** No prompts, memory, screenshots, or audio are sent to cloud AI services.
- **No external image generation:** Outbound image-generation API calls are permanently disabled.
- **Least-privilege approvals:** Sensitive desktop, file, and control actions require single-use, parameter-bound confirmation tokens.

## Quick Access

* **[Project Manual](./docs/PROJECT_MANUAL.md)** - Conceptual guide and setup.
* **[Architecture](./docs/ARCHITECTURE.md)** - System architecture overview.
* **[System Audit](./docs/architecture/SYSTEM_AUDIT.md)** - Implementation status.
* **[Work Log](./docs/WORK_LOG.md)** - Changelog of engineering updates.

## Fast Start

### Run Backend + Frontend (Development)

```bash
export MAX_ACCESS_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
python3 backend/main.py
npm --prefix frontend run dev
```

*(Install backend dependencies from the authoritative lockfile: `python3 -m pip install -r backend/requirements.lock.txt`.)*

---
*Powered by local llama.cpp, Python, FastAPI, React, and macOS Accessibility / Vision.*
