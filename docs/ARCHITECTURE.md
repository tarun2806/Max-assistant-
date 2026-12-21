# MAX — System Architecture

> **Source of truth:** Reflects the approved Phase 1 architecture grounded in the Phase 0 audit.

## 1. Layer Boundaries

```text
Desktop UI (frontend/src)
  ├─ Rendering, voice interaction controls, permission/confirmation prompts
  ├─ Authenticated HTTP/WebSocket client (127.0.0.1:8000)
  └─ Zero direct OS execution, zero embedded secrets
          │
          ▼  (HTTP REST + WebSocket /ws)
Backend Core (backend/)
  ├─ api/http_server.py       API gateway, auth, NeuralBridge (Bus -> WS)
  ├─ core/config.py           Path anchoring & typed Settings (LLMMode policy)
  ├─ core/agent_bus.py        Single event bus (nervous system)
  ├─ core/orchestrator.py     Authoritative turn lifecycle & INTERACTION_FINAL
  ├─ core/kernel_state.py     SystemState transition machine & hysteresis
  ├─ core/permissions.py      Centralized PermissionManager & confirmation tokens
  ├─ core/capabilities.py     Authoritative tool registry & event resolution
  ├─ core/planner_agent.py    Multi-step task planning
  └─ core/execution_engine.py Task DAG execution & recovery
          │
          ├─► Intelligence Layer (backend/core/model_provider.py)
          │     ├─ ModelProvider ABC & ModelRouter (explicit LOCAL_ONLY / HYBRID / CLOUD_ONLY)
          │     ├─ Local tier: deterministic heuristics (system_reflex, MaxBrain) + optional local LLM
          │     └─ Cloud tier: optional Groq provider (never used silently in LOCAL_ONLY mode)
          │
          ├─► Tool & Capability Layer (backend/skills/, backend/agents/)
          │     ├─ Registered via core/capabilities.py with risk_level & confirmation metadata
          │     └─ Enforced via core/permissions.py (no arbitrary LLM-generated shell commands)
          │
          └─► Platform Adapter Layer (backend/core/platform/)
                ├─ PlatformAdapter ABC
                └─ MacOSAdapter (macOS-first: open, osascript quit, screencapture, notifications, audio)
```

## 2. Actual Active Backend Layout

```text
backend/
├── main.py                 # Entry point, lifespan, agent initialization
├── api/http_server.py      # Active FastAPI app & WebSocket NeuralBridge
├── core/
│   ├── config.py           # Anchored paths & typed Settings (Phase 1)
│   ├── model_provider.py   # ModelProvider ABC & policy-aware ModelRouter (Phase 1)
│   ├── permissions.py      # PermissionManager, RiskLevel, confirmation tokens (Phase 1)
│   ├── capabilities.py     # Authoritative CapabilityManager registry (enhanced Phase 1)
│   ├── platform/           # PlatformAdapter ABC + macOS implementation (Phase 1)
│   ├── agent_bus.py        # Event bus
│   ├── orchestrator.py     # Interaction lifecycle governor
│   ├── kernel_state.py     # SystemState machine
│   ├── intent_router.py    # Reflex -> heuristic -> reasoning router
│   ├── planner_agent.py    # DAG planner
│   ├── execution_engine.py # DAG runner
│   ├── security_manager.py # Path/command sandbox (to unify with permissions.py)
│   ├── security_vault.py   # Local encryption vault (to fix plaintext facts bug)
│   └── llm_engine/         # GroqClient & heuristic MaxBrain
├── agents/                 # Specialized agents (cognition, command, memory, tts, vision, etc.)
├── skills/                 # Registered tool handlers
├── hardware_io/            # STT engine
├── mcp_servers/vision/     # YOLOv5n ONNX server
└── utils/                  # Shared utilities
```

> **Legacy/unwired directories pending consolidation:** `backend/modules/`, `backend/adapters/api/`, `backend/adapters/voice/voice_service.py`, `backend/backend/` (stray cwd-relative key dir).

## 3. Data Flow (Single Orchestration Path)

1. User submits text or voice transcript via `POST /input` (or live mic in future voice phase).
2. `Orchestrator` records user turn (`STM_UPDATE`) and transitions state via `KernelStateManager`.
3. `IntentRouter` evaluates deterministic reflexes (`system_reflex`) → fast heuristics (`MaxBrain`) → `REASONING_REQUEST` or `PLAN_REQUEST`.
4. `ModelRouter` selects a permitted `ModelProvider` respecting `Settings.llm_mode`, capability requirements, and timeouts.
5. Any tool/system action passes through `CapabilityManager.resolve_event()` and `PermissionManager.check()` (with user confirmation token for `HIGH`/`CRITICAL` actions; arbitrary shell always denied).
6. `Orchestrator` emits `INTERACTION_FINAL` as the single closing signal, updating STM, TTS, and WebSocket UI via `NeuralBridge`.

## 4. Local-First & Cloud Policy (`LLMMode`)

| Mode | Local Providers | Cloud Providers | Offline Guarantee |
|---|---|---|---|
| `local_only` | Allowed | **Blocked** (`OfflineModeError`) | Zero network calls to cloud LLMs |
| `hybrid` (default) | Preferred when capable/available | Explicit opt-in / fallback | Logged provider selection |
| `cloud_only` | Skipped | Allowed | Requires internet & valid API key |

## 5. Permission Model (`core/permissions.py`)

| Risk Level | Default Decision | Examples |
|---|---|---|
| `read_only` | `ALLOW` (even in `DIAGNOSTIC`) | System stats, memory read, capability listing |
| `low` | `ALLOW` (denied in `DIAGNOSTIC`) | Harmless queries, app focus |
| `medium` | `ALLOW` (audited; denied in `DIAGNOSTIC`) | Opening URLs, creating files in allowed roots |
| `high` | `REQUIRE_CONFIRMATION` (single-use TTL token) | Closing apps, GUI click/type/message macros, file deletion |
| `critical` | `REQUIRE_CONFIRMATION` or `DENY` | Arbitrary shell (always `DENY`), destructive system actions |

## 6. Agent & Task Lifecycle

- **Kernel states:** `BOOTING` → `CONNECTING` → `READY` ↔ `IDLE` ↔ `THINKING` ↔ `EXECUTING` → (`DEGRADED` / `RECOVERING` / `ERROR` / `DIAGNOSTIC` / `SHUTTING_DOWN`).
- **One orchestrator:** `Orchestrator` owns turn completion (`INTERACTION_FINAL`); `ExecutionEngine` owns DAG execution; `AgentBus` owns event delivery (async handler dispatch fix tracked for next phase).

## 7. Implementation Dependency Order

1. Security & runtime hardening (`http_server.py`, `SecurityManager`, `AgentBus` async dispatch, remove `backend/backend/`).
2. Broken core repairs (`VisionAgent`, `OCRSkill`, `MemoryAgent` encryption, `CognitionAgent`, `TTSAgent`, `PlannerAgent`/`ExecutionEngine`, wire `config`/`permissions`/`capabilities`/`platform`).
3. Intelligence consolidation (harden `GroqClient` behind `ModelProvider`, add optional real local LLM provider, unified tool calling).
4. Voice rebuild (real `"Hey MAX"` wake-word, unified STT/TTS, live mic capture + barge-in).
5. Vision & screen control (authorized macOS screenshot capture via `MacOSAdapter`, YOLO NMS, explicit cloud-vision consent).
6. Frontend consolidation (choose canonical UI, remove mocks/dead code, centralize API client, fix lint/hooks/accessibility).
7. Dead-code cleanup & documentation sync.
