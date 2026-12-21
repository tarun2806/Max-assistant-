# MAX OS v4.0 NEURAL EVENT PROTOCOL

## 1. Execution Loop Events
The system now operates on a closed-loop PLAN-EXECUTE-OBSERVE-REPLAN cycle.

| Event Name | Source | Payload Keys | Purpose |
| :--- | :--- | :--- | :--- |
| `STEP_RESULT` | ExecutionEngine | `plan_id`, `task_id`, `status`, `result`, `error` | Observation: Emitted after every task to record outcome. |
| `REPLAN_REQUEST` | ExecutionEngine | `plan_id`, `failed_task_id`, `original_dag`, `error` | Trigger: Fired when a task fails, pausing the plan. |
| `PLAN_UPDATED` | PlannerAgent | `plan_id`, `dag` | Correction: Emitted with a surgical recovery DAG to resume progress. |

## 2. Updated Task Protocol
All Agents and Skills MUST now include `status` telemetry in their `TASK_COMPLETED` events.

**Success Pattern:**
```json
{
  "plan_id": "plan_123",
  "task_id": "T1",
  "status": "success",
  "result": "Description of what was achieved",
  "request_id": "req_abc"
}
```

**Failure Pattern:**
```json
{
  "plan_id": "plan_123",
  "task_id": "T1",
  "status": "failure",
  "error": "Reason for failure (e.g. App not found)",
  "request_id": "req_abc"
}
```

## 3. Retrying Capability
The `ExecutionEngine` maintains a `replan_count`. If a plan is updated more than 3 times without success, it is automatically aborted to protect system resources.
