# 👁️ Passive Vision Safety Matrix

## 🛡️ Core Safety Protocols

MAX OS v4.5 introduces **Passive Vision**, a low-frequency ambient perception loop.
This document outlines the safety triggers and event controls.

### 1. 🚦 Activation States

| State | Command | Camera Status | CPU Load | Logic |
|:--- |:--- |:--- |:--- |:--- |
| **OFF** (Default) | "Turn off vision" | 🌑 **HARDWARE OFF** | 0% | No usage. |
| **PASSIVE** | "Start vision" | 🟢 **ACTIVE (1 FPS)** | ~2% | Motion -> Detection -> Event |
| **ACTIVE SNAPSHOT** | "What do you see?" | 🟢 **FLASH** | Spike | HD Snapshot -> Groq Vision |

### 2. 🔐 Privacy Guardrails

1.  **Motion Gating**: The camera stream is discarded continuously unless significant motion is detected.
    *   *Implementation*: `PassiveVisionController.detect_motion()`
2.  **Semantic Throttling**: The system prevents "stalking" behavior by suppressing repeated detections of the same object for 10 seconds.
    *   *Implementation*: `PassiveVisionController.summarize_inference()`
3.  **Local-Only**: Frame analysis happens strictly on the local device (YOLOv8n). Only text summaries (e.g., "Person detected") are sent to the Cognition Agent. Images are **NEVER** streamed to the cloud in Passive Mode.

### 3. 🧠 Cognition Reaction Rules

The Thinking Brain (`CognitionAgent`) receives `VISION_SIGNAL` events, but applies a strict **"User Consent" logic**:

*   **Allowed**: "Sir, I noticed you are holding a coffee cup." (Context Injection).
*   **Blocked**: Interrupting the user while they are speaking.
*   **Blocked**: Saving images without permission.

### 4. 🎛️ Manual Overrides

You can control the vision system via Voice or Text:

*   **Force Stop**: "Stop watching me" / "Kill vision"
    *   *Action*: Immediate release of `cv2.VideoCapture`.
*   **Debug Mode**: "Show vision debug"
    *   *Action*: Logs raw detection events to the console.

---

## 📡 Event Protocol Example

When the system sees a person enter the frame:

1.  **VisionAgent**: Detects motion -> Runs YOLO -> Finds "person" (0.95 conf).
2.  **VisionAgent**: Emits `VISION_EVENTS` (List) and `VISION_SIGNAL` (Summary).
3.  **CognitionAgent**: Receives signal: `"Observed: person"`.
4.  **CognitionAgent**: Adds to context buffer. Does NOT speak immediately unless addressed.
5.  **User**: "Who is there?"
6.  **CognitionAgent**: Utilizes buffer: "It appears to be a person, Sir."

---

**Status**: ✅ **SAFE & SECURE**
