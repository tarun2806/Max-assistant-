# MAX — Event Protocol & Communication Contracts

## 1. Core Event Envelope
All events dispatched over `AgentBus` and bridged to the frontend WebSocket (`/ws`) use a structured envelope:

```json
{
  "type": "EVENT_NAME",
  "payload": {},
  "timestamp": 1700000000.0,
  "request_id": "req_abc",
  "seq_id": 42
}
```

## 2. Lifecycle & System Events

| Event Name | Direction | Key Payload Fields | Purpose |
| :--- | :--- | :--- | :--- |
| `SYSTEM_BOOT` | Kernel → Bus | `status`, `version`, `timestamp` | Signals boot completion |
| `SYSTEM_STATE` | Kernel → UI (WS) | `status` (`SystemState` enum value) | Authoritative UI state sync |
| `AGENT_READY` | Kernel → UI (WS) | `agent` | Individual agent initialized |
| `AGENT_STATUS` | Agents → UI (WS) | `agent`, `status`, `timestamp` | Heartbeat/status update |
| `TELEMETRY_UPDATE` | Telemetry → UI (WS) | `cpu_percent`, `ram_percent`, `uptime`, `battery` | System vitals |
| `SYSTEM_ERROR` | Any → UI (WS) | `message`, `fatal`, `request_id` | Error notification |
| `SYSTEM_RECOVERING` | Diagnosis → Kernel | `reason` | Triggers `RECOVERING` state |

## 3. Interaction & Conversation Events

| Event Name | Source → Target | Key Payload Fields | Purpose |
| :--- | :--- | :--- | :--- |
| `TEXT_INPUT` | API → Bus | `text`, `context`, `request_id` | User text turn |
| `REASONING_REQUEST` | IntentRouter → Cognition | `text`, `request_id` | Invoke LLM reasoning |
| `RESPONSE_START` | Cognition → UI (WS) | `request_id` | Start of streaming response |
| `RESPONSE_STREAM` | Cognition → UI (WS) | `chunk`, `request_id` | Incremental streamed text |
| `AGENT_RESPONSE_COMPLETE` | Agents → Orchestrator | `text`, `request_id` | Signals agent turn finished |
| `INTERACTION_FINAL` | Orchestrator → All/WS | `text`, `request_id`, `timestamp` | Single authoritative turn close |
| `STM_UPDATE` / `STM_QUERY` | Orchestrator / Agents → Memory | `role`, `content`, `res_id` | Short-term context management |

## 4. Voice & Cancellation Events

| Event Name | Source → Target | Key Payload Fields | Purpose |
| :--- | :--- | :--- | :--- |
| `AUDIO_INPUT` | API / Mic → Listener | `path`, `context` | Audio ingestion for STT |
| `PARTIAL_TRANSCRIPT` | Listener → IntentRouter | `text`, `request_id` | Live transcript update |
| `VOICE_TEXT` | Voice → IntentRouter | `text`, `request_id` | Finalized speech transcript |
| `AUDIO_LEVEL` | Mic → UI (WS) | `level` | Real-time orb/waveform meter |
| `STOP_OUTPUT` | API / User → TTS | `{}` | Immediate speech cancellation |
| `STOP_LISTENER` | Kernel / User → Listener | `{}` | Stop active listening |

## 5. Task Planning & Execution Loop Events
The planner uses a closed-loop **PLAN → EXECUTE → OBSERVE → REPLAN** cycle:

| Event Name | Source | Payload Keys | Purpose |
| :--- | :--- | :--- | :--- |
| `PLAN_REQUEST` | IntentRouter | `text`, `request_id` | Request multi-step DAG plan |
| `PLAN_READY` | PlannerAgent | `plan_id`, `dag` | Initial DAG ready for execution |
| `STEP_RESULT` | ExecutionEngine | `plan_id`, `task_id`, `status`, `result`, `error` | Observation after each task |
| `REPLAN_REQUEST` | ExecutionEngine | `plan_id`, `failed_task_id`, `original_dag`, `error` | Trigger recovery DAG on failure |
| `PLAN_UPDATED` | PlannerAgent | `plan_id`, `dag` | Recovery DAG to resume execution |
| `TASK_COMPLETED` | Agents / Skills | `plan_id`, `task_id`, `status`, `result`/`error`, `request_id` | Standardized task outcome |

**Note:** `original_dag` must be included in `REPLAN_REQUEST` (defect tracked from Phase 0 audit). `ExecutionEngine` must resolve target events through `CapabilityManager.resolve_event()`.

## 6. Permission & Vision Events

| Event Name | Direction | Key Payload Fields | Purpose |
| :--- | :--- | :--- | :--- |
| `VISION_CAPTURE_REQUEST` | Backend → UI (WS) | `request_id` | Request authorized frame capture |
| `VISION_ANALYSIS_REQUEST` | API → Cognition | `image`, `text`, `request_id` | Analyze image with permitted provider |
| `PERFORM_OCR` | Skill caller → OCRSkill | `image_path`, `request_id` | Local macOS Vision OCR |
| `PERMISSION_REQUIRED` *(planned)* | Backend → UI (WS) | `audit_id`, `tool_id`, `action`, `risk_level`, `confirmation_token` | Prompt user for high-risk approval |
