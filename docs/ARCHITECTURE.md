# 🧠 MAX OS - System Architecture

> **"The Brain decides. The Hands execute. They never cross paths."**

## 🏗️ Core Design Philosophy

MAX OS is designed as a **deterministic agentic system**, not a probabilistic chatbot. It prioritizes:

1. **Rule-Based Execution** (Fast, Safe)
2. **Explicit Planning** (Planner Engine)
3. **LLM as a Tool/Interface** (not the kernel)

## 📂 Directory Structure

```text
/backend
├── /core                 # THE BRAIN (Cognition)
│   ├── intent_decoder/   # Rule-based router (Regex/Keyword)
│   ├── planner/          # Reasoning Engine (Task Decomposition)
│   ├── memory/           # Knowledge & Working Memory (Vector + SQL)
│   ├── llm_engine/       # Language Interface (Summaries/Explanations)
│   └── orchestrator.py   # The Central Nervous System
│
├── /modules              # THE HANDS (Action)
│   ├── app_skill/        # App opening/closing
│   ├── file_skill/       # File Readers/Writers
│   ├── vision_skill/     # Neural Vision
│   └── system_skill/     # OS Operations
│
├── /adapters             # I/O LAYERS
│   ├── voice/            # STT/TTS (Wake-word gated)
│   ├── vision/           # Camera input
│   └── api/              # FastAPI routes for UI
│
├── main.py               # Entry Point
```

## 🧠 Intelligence Layers

When a command enters `orchestrator.py`, it flows through:

1. **Layer 0: Reflexes** (regex)
    * *Example:* "Open Chrome" -> Instant Execution.
2. **Layer 1: Command Agent** (deterministic)
    * *Example:* "Shutdown" -> Confirmation Prompt.
3. **Layer 2: Task Planner** (multi-step)
    * *Example:* "Create a file called notes.txt and open it"
    * *Plan:* `[create_file(notes.txt), open_file(notes.txt)]`
4. **Layer 3: Intent Router** (Skill Discovery)
    * Uses Models (Phi/Mistral) to map complex input to Skills.
5. **Layer 4: Pure LLM** (Fallback)
    * Chat, summaries, weird questions.

## 👁️ Vision Pipeline

* **Engine:** YOLOv8 (ONNX Runtime)
* **Preprocessing:** Gamma Correction (1.2) + Scale
* **Logic:**
    1. Capture Frame
    2. Detect Objects (80 classes)
    3. Feed JSON tags to LLM for summary ("I see a person holding a cup").

## 🗣️ Voice Pipeline

* **Wake Word:** "Hey Max" (Porcupine/Energy-based fallback)
* **STT:** Faster-Whisper (Local)
* **TTS:** Browser Synthesis (Zero Latency)
