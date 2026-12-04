# VoiFlow — Real-Time Voice AI & IVR Engine (Phase 2 · v0.2.0)

**VoiFlow** is a low-latency, bidirectional Voice AI and Telecom Interactive Voice Response (IVR) engine built with **FastAPI**, **WebSockets**, **React (`AudioWorklet`)**, **Groq Whisper / Qwen**, **SQLite**, and **`edge-tts`**.

- **Phase 1 (`v0.1.0`):** Core real-time streaming voice pipeline (`AudioWorklet` → WebSocket → VAD → Whisper STT → decimal-safe sentence-chunked LLM → TTS) + 6-state DTMF IVR.
- **Phase 2 (`v0.2.0`):** Adaptive EWMA noise-floor VAD with pre-roll, concurrent `asyncio` task **barge-in** interruption, persistent **SQLite Telco Store + Groq tool calling** (balance, plan details, recharges, support tickets), REST endpoints, `pytest` suite, and GitHub Actions CI.

---

## Architecture

```mermaid
flowchart LR
    Mic["Browser Mic (16kHz Mono)"] -->|AudioWorklet 4096 Int16 PCM| WS["WebSocket (/ws/call)"]
    WS -->|Adaptive EWMA VAD + Pre-roll| STT["STT (Groq Whisper verbose_json)"]
    WS -->|Barge-In / Interrupt| Cancel["Cancel Active asyncio.Task"]
    STT --> LLM["LLM Streaming (Groq qwen/qwen3.8-27b)"]
    LLM <-->|Function Calling| DB["SQLite TelcoStore (Accounts, Recharges, Tickets)"]
    IVR["IVR State Machine (0-5, *)"] <-->|Live Account Prompts| DB
    IVR -->|Active Menu Context| LLM
    LLM -->|Decimal-Safe Sentence Split| TTS["TTS (edge-tts + Browser Fallback)"]
    TTS -->|Base64 MP3 Chunks| Play["Web Audio API Playback Queue"]
```

---

## What's New in Phase 2 (`v0.2.0`)

- **Adaptive Noise-Floor VAD (`services/vad.py`):** Dynamically calibrates ambient room noise via EWMA (`alpha = 0.08`) during silence, keeps a pre-roll buffer (`PRE_ROLL_FRAMES = 2`) so leading consonants aren't clipped, and exposes `is_speech_frame()` for mid-speech interruption detection.
- **Concurrent Barge-In & Task Cancellation (`main.py`, `App.jsx`):** Active voice turns run inside a cancellable `asyncio.Task`. Pressing **Interrupt AI**, pressing any **DTMF** key mid-speech, or speaking with **Barge-In Mode** enabled immediately cancels downstream LLM/TTS work and flushes the browser audio queue.
- **Persistent SQLite Store + Groq Streaming Tool Calling (`services/telco_store.py`, `services/llm.py`):**
  - Replaces static Phase 1 prompts with real SQLite persistence (`accounts`, `recharges`, `tickets`).
  - Supports native OpenAI-compatible function calling (`get_account_balance`, `get_plan_details`, `apply_recharge`, `create_support_ticket`) during streamed conversations, emitting live `[DB]` tool cards in the UI transcript.
  - Dynamically hydrates IVR Levels `4` and `5` from live database values.
- **Automated Testing & CI (`voiflow-backend/tests/`, `.github/workflows/ci.yml`):** Offline `pytest` coverage across VAD, SQLite store/tools, IVR transitions, sentence splitting, REST endpoints, and WebSocket barge-in, plus Vite production build checks.

---

## Tech Stack

| Layer | Technology |
| :--- | :--- |
| **Backend** | Python 3.11+, FastAPI, Uvicorn, WebSockets, `httpx`, NumPy, SQLite |
| **STT** | Groq Audio Transcriptions (`whisper-large-v3`, `verbose_json`) |
| **LLM & Tools** | Groq Chat Completions Streaming (`qwen/qwen3.8-27b` + function calling) |
| **TTS** | `edge-tts` (`>=7.3.1`, `en-US-JennyNeural`) + Browser Web Speech API fallback |
| **Frontend** | React 19, Vite 6, Web Audio API (`AudioWorklet`, `AnalyserNode`, `OscillatorNode`) |
| **Testing & CI** | `pytest`, FastAPI `TestClient`, GitHub Actions |

---

## Project Structure

```text
voiflow/
├── .github/workflows/ci.yml    # Backend pytest + Frontend build CI
├── .gitignore
├── LICENSE
├── README.md
├── voiflow-backend/
│   ├── main.py                 # FastAPI app, REST APIs, concurrent /ws/call handler
│   ├── config.py               # Environment config, adaptive VAD & DB settings
│   ├── requirements.txt        # Python dependencies
│   ├── .env.example            # Backend environment template
│   ├── ivr/
│   │   └── state_machine.py    # 6-state IVR menu tree backed by TelcoStore
│   ├── services/
│   │   ├── vad.py              # Adaptive EWMA VAD + pre-roll + barge-in onset
│   │   ├── stt.py              # Groq Whisper STT + no_speech_prob filtering
│   │   ├── llm.py              # Streaming LLM + tool calling + decimal-safe splitter
│   │   ├── tts.py              # edge-tts synthesis with voice fallback
│   │   └── telco_store.py      # SQLite subscriber, recharge & ticket store + tools
│   └── tests/
│       └── test_phase2.py      # Unit & WebSocket integration tests
└── voiflow-ui/
    ├── index.html
    ├── package.json
    ├── vite.config.js
    ├── .env.example            # Frontend WebSocket URL template
    ├── public/
    │   └── audio-processor.js  # AudioWorklet PCM capture processor
    └── src/
        ├── App.jsx             # Call UI, barge-in toggle, interrupt, tool badges, DTMF
        ├── index.css           # Monospace light UI theme
        └── main.jsx
```

---

## Quickstart

### 1. Start the Backend
```bash
cd voiflow-backend
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Edit .env and set GROQ_API_KEY=your_key_here

uvicorn main:app --host 0.0.0.0 --port 8000
```

### 2. Start the Frontend
```bash
cd voiflow-ui
npm install
npm run dev
```
Open **http://localhost:5173**, allow microphone permissions, and click **Start Call**.

### 3. Run Automated Tests
```bash
cd voiflow-backend
pytest -v
```

---

## HTTP & WebSocket Reference

### REST Endpoints
- `GET /health` — Server status, model config, and Phase 2 feature flags (`version: "0.2.0"`).
- `GET /api/account/{phone}` — Inspect subscriber balance, plan, and remaining daily data.
- `GET /api/tickets` — List support tickets created via voice tool calls.

### `WS /ws/call`

#### Client → Server
| Frame / Payload | Description |
| :--- | :--- |
| `binary` | Raw 16-bit signed integer PCM audio (16 kHz, mono) |
| `{"type": "start"}` | Starts call session, resets VAD/IVR, plays greeting |
| `{"type": "end"}` | Cancels active tasks and ends call session |
| `{"type": "dtmf", "key": "1"}` | Cancels active speech and navigates IVR state machine |
| `{"type": "mute", "muted": true}` | Mutes/unmutes microphone processing |
| `{"type": "interrupt"}` | Barge-in cancel for active LLM/TTS turn |
| `{"type": "config", "barge_in": true}` | Enables/disables mid-speech voice barge-in |

#### Server → Client
| Payload | Description |
| :--- | :--- |
| `{"type": "state", "state": "listening\|thinking\|speaking"}` | Current pipeline state |
| `{"type": "transcript", "role": "user\|ai", "text": "...", "final": bool}` | Streaming or final transcript entry |
| `{"type": "tool_call", "name": "...", "args": {...}, "result": {...}}` | Live SQLite tool execution summary |
| `{"type": "audio", "data": "<base64-mp3>"}` | Synthesized MP3 audio chunk |
| `{"type": "tts_fallback", "text": "..."}` | Trigger browser Web Speech API if backend TTS fails |
| `{"type": "interrupted"}` | Confirms active turn was cancelled |
| `{"type": "stats", "latency": "...ms", "stt": "...ms", "tokens": N}` | Live pipeline telemetry |
| `{"type": "ivr", "level": N, "label": "..."}` | Active IVR menu level and label |
| `{"type": "error", "message": "..."}` | Pipeline error notification |

---

## Phase 3 Roadmap

- **ML-Based VAD:** Optional Silero VAD ONNX backend for heavy background noise.
- **Production Telephony Transport:** WebRTC / SIP trunk media streams (LiveKit / Twilio) for UDP audio transport.
- **Containerized Deployment:** Multi-service Docker Compose + Redis session state + TTFA/P95 latency dashboards.

---

## License

Licensed under the [MIT License](LICENSE).
