# Maya AI - Privacy-First Local AI Assistant

<div align="center">
  <h3>🧠 Zero Cloud. Zero APIs. Zero Billing. Forever Free.</h3>
  <img src="https://img.shields.io/badge/LLM-Ollama-blue?style=for-the-badge" alt="Ollama"/>
  <img src="https://img.shields.io/badge/Backend-FastAPI-green?style=for-the-badge" alt="FastAPI"/>
  <img src="https://img.shields.io/badge/Frontend-React-cyan?style=for-the-badge" alt="React"/>
</div>

---

## 🎯 Product Vision

Maya is a **next-generation personal AI assistant** inspired by Siri, Alexa, and Google Assistant — but built for privacy-conscious users. It runs **entirely on your local machine**, with no cloud dependencies, no API keys, and no usage fees.

**Persona:** Calm, intelligent, friendly, human-like.

---

## 🏛️ Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        FRONTEND (React)                         │
│  ┌───────────┐ ┌───────────┐ ┌───────────┐ ┌───────────────────┐│
│  │ Orb/Wave  │ │ Chat UI   │ │ Mic Btn   │ │ Settings Modal    ││
│  └─────┬─────┘ └─────┬─────┘ └─────┬─────┘ └─────────┬─────────┘│
│        │             │             │                 │          │
│        └─────────────┴─────────────┴─────────────────┘          │
│                             ↓ HTTP                              │
└─────────────────────────────────────────────────────────────────┘
                              │
┌─────────────────────────────────────────────────────────────────┐
│                      BACKEND (FastAPI)                          │
│  ┌────────────────┐  ┌────────────────┐  ┌────────────────────┐ │
│  │ Intent Router  │─▶│ Skill Manager  │  │  Memory Manager    │ │
│  └───────┬────────┘  └───────┬────────┘  └──────────┬─────────┘ │
│          │                   │                      │           │
│          ▼                   ▼                      ▼           │
│  ┌────────────────────────────────────────────────────────────┐ │
│  │                    Ollama Client                           │ │
│  └───────────────────────────┬────────────────────────────────┘ │
└──────────────────────────────┼──────────────────────────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────────┐
│                  OLLAMA (Local LLM Server)                      │
│                     mistral / llama3 / phi                      │
└─────────────────────────────────────────────────────────────────┘
```

---

## 🚀 Getting Started

### Prerequisites

1. **Install Ollama:** [https://ollama.com/](https://ollama.com/)
2. **Pull a Model:**

    ```bash
    ollama pull mistral  # Recommended default
    # OR
    ollama pull llama3
    ollama pull phi
    ```

3. **Ensure Ollama is Running:**

    ```bash
    ollama serve
    ```

### Backend Setup

```bash
cd backend
python3 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
pip install -r ../requirements.txt
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

### Frontend Setup

```bash
cd frontend
npm install
npm run dev
```

### Configuration (`.env`)

```env
OLLAMA_URL=http://localhost:11434/api/chat
OLLAMA_MODEL=mistral
```

---

## 📁 Folder Structure

```
maya-assistant/
├── backend/
│   ├── main.py              # FastAPI entry point
│   ├── ollama_client.py     # LLM adapter
│   ├── intent_router.py     # Smart request routing
│   ├── skills/              # Plug-and-play skill modules
│   │   ├── base.py
│   │   ├── system_skill.py
│   │   ├── knowledge_skill.py
│   │   ├── notes_skill.py
│   │   ├── small_talk_skill.py
│   │   └── system_info_skill.py
│   └── memory/
│       └── memory_manager.py  # Short/Long-term memory
├── frontend/
│   ├── src/
│   │   ├── components/      # AssistantOrb, MicButton, etc.
│   │   ├── pages/           # Home.jsx
│   │   └── hooks/           # useVoice, useTheme, useAssistantState
│   └── App.jsx
├── .env
├── requirements.txt
└── README.md
```

---

## 🧩 Skills

| Skill Name    | Description                              | Intents                                       |
| :------------ | :--------------------------------------- | :-------------------------------------------- |
| `system`      | Time, date, calculations                 | `get_time`, `get_date`, `calculate`           |
| `knowledge`   | Wikipedia search, identity               | `wikipedia_search`, `identity_query`          |
| `notes`       | Manage quick notes                       | `add_note`, `list_notes`, `delete_note`       |
| `small_talk`  | Greetings, jokes, casual chat            | `greeting`, `tell_joke`, `farewell`           |
| `system_info` | CPU, memory, disk usage                  | `get_cpu_usage`, `get_memory_usage`           |
| `smart_home`  | Control lights/thermostat (mocked)       | `turn_on`, `turn_off`, `set_temperature`      |

---

## 🧠 Memory System

* **Short-Term:** Stores the last 20 conversation turns for LLM context.
* **Long-Term:** Persists facts and notes locally in JSON files (`memory_data/`).
* **User-Controlled:** Memory can be toggled on/off and purged from the Settings panel.

---

## 🎙️ Voice System

* **STT (Speech-to-Text):** Web Speech API (browser-based, free).
* **TTS (Text-to-Speech):** Browser's `SpeechSynthesis` API (free, offline).

---

## 🔐 Privacy & Security

* ✅ **Zero external API calls.** Your data never leaves your machine.
* ✅ **No API keys required.** No OpenAI, no Gemini, no billing.
* ✅ **All data stored locally.** Memory in `memory_data/`, models via Ollama.
* ✅ **Full transparency.** Maya explains her actions.

---

## 🗺️ Future Roadmap

| Phase   | Feature                                    |
| :------ | :----------------------------------------- |
| **v1.1**| Persistent reminders & timers              |
| **v1.2**| Calendar integration (local iCal parsing)  |
| **v2.0**| Agentic mode (multi-step task execution)   |
| **v2.1**| RAG with local document indexing           |
| **v3.0**| Vision capabilities (local image models)   |

---

<div align="center">
  <p><strong>Maya</strong> — Built for the age of private AI.</p>
  <p><em>"The best interface is the one that feels like magic."</em></p>
</div>
