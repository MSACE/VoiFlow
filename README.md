# VoiFlow — Real-Time Voice AI & IVR Engine (Phase 1)

**VoiFlow** is a low-latency, bidirectional Voice AI and Telecom Interactive Voice Response (IVR) engine built with **FastAPI**, **WebSockets**, **React (`AudioWorklet`)**, **Groq Whisper / Qwen**, and **`edge-tts`**.

Phase 1 delivers the complete real-time streaming voice pipeline, hybrid DTMF dialpad state machine, noise/hallucination filtering, and browser echo gating.

---

## Architecture

```mermaid
flowchart LR
    Mic["Browser Mic (16kHz Mono)"] -->|AudioWorklet 4096 Int16 PCM| WS["WebSocket (/ws/call)"]
    WS --> VAD["VAD (RMS Threshold + 750ms Silence)"]
    VAD --> STT["STT (Groq Whisper verbose_json)"]
    STT --> LLM["LLM Streaming (Groq qwen/qwen3.8-27b)"]
    IVR["IVR State Machine (DTMF 0-5, *)"] -->|Active Menu Context| LLM
    LLM -->|Decimal-Safe Sentence Split| TTS["TTS (edge-tts + Browser Fallback)"]
    TTS -->|Base64 MP3 Chunks| Play["Web Audio API Playback Queue"]
```

### Why Sentence-Boundary Pipelining Matters
Instead of waiting for the entire LLM response before generating audio, VoiFlow streams tokens over Server-Sent Events (SSE) and flushes each complete sentence directly to TTS while preserving decimal values (such as `2.1 GB` or `245.50`). Audio playback begins on the first sentence while subsequent sentences continue streaming.

---

## Key Features (Phase 1)

- **Off-Main-Thread Audio Capture:** Uses a dedicated `AudioWorkletProcessor` (`pcm-capture`) to buffer 4096-sample frames at 16 kHz and stream raw Int16 PCM over WebSockets.
- **Energy-Based VAD & Hallucination Guard:**
  - `VADStream` (`services/vad.py`) detects speech boundaries via RMS amplitude (`SILENCE_THRESHOLD = 1200`) and `750ms` continuous silence.
  - `transcribe()` (`services/stt.py`) uses Groq Whisper `verbose_json` to reject high `no_speech_prob` noise hallucinations and punctuation-only transcripts.
- **Decimal-Safe Streaming Sentence Chunking:** `stream_response()` (`services/llm.py`) strips `<think>` blocks and splits only on sentence-ending punctuation followed by whitespace (avoiding splits inside currency or data figures).
- **Hybrid Voice + DTMF IVR State Machine:** `IVRStateMachine` (`ivr/state_machine.py`) tracks menu state (`Main Menu`, `Account Services`, `Recharge`, `AI Support`, `Balance Inquiry`, `Plan Details`), injects active menu context into LLM prompts, and plays authentic dual-tone DTMF oscillator beeps in the browser.
- **Echo-Protected Call UI & Resilient TTS:**
  - Gates outbound microphone frames during active TTS playback (`+350ms` cooldown) to prevent speaker-to-mic feedback loops.
  - Supports **Mute**, **Hold**, **Keypad** toggle, live frequency waveform, auto-scrolling streaming transcript, and live telemetry (`latency`, `stt`, `tokens`, `state`).
  - Falls back across multiple `edge-tts` neural voices and browser `window.speechSynthesis` if external TTS is unavailable.

---

## Tech Stack

| Layer | Technology |
| :--- | :--- |
| **Backend** | Python 3.11+, FastAPI, Uvicorn, WebSockets, `httpx`, NumPy |
| **STT** | Groq Audio Transcriptions (`whisper-large-v3`) |
| **LLM** | Groq Chat Completions Streaming (`qwen/qwen3.8-27b`) |
| **TTS** | `edge-tts` (`>=7.3.1`, `en-US-JennyNeural`) + Browser Web Speech API fallback |
| **Frontend** | React 19, Vite 6, Web Audio API (`AudioWorklet`, `AnalyserNode`, `OscillatorNode`) |

---

## Project Structure

```text
voiflow/
├── .gitignore
├── LICENSE
├── README.md
├── voiflow-backend/
│   ├── main.py                 # FastAPI app, /health endpoint, /ws/call pipeline
│   ├── config.py               # Environment config, audio & VAD parameters
│   ├── requirements.txt        # Python dependencies
│   ├── .env.example            # Backend environment template
│   ├── ivr/
│   │   └── state_machine.py    # 6-state IVR menu tree & DTMF routing
│   └── services/
│       ├── vad.py              # RMS energy Voice Activity Detection
│       ├── stt.py              # Groq Whisper STT + no_speech_prob filtering
│       ├── llm.py              # Streaming LLM + decimal-safe sentence splitter
│       └── tts.py              # edge-tts synthesis with voice fallback
└── voiflow-ui/
    ├── index.html
    ├── package.json
    ├── vite.config.js
    ├── .env.example            # Frontend WebSocket URL template
    ├── public/
    │   └── audio-processor.js  # AudioWorklet PCM capture processor
    └── src/
        ├── App.jsx             # Call UI, WebSocket client, audio queue, DTMF tones
        ├── index.css           # Monospace light UI theme
        └── main.jsx            # React entrypoint
```

---

## Quickstart

### Prerequisites
- Python **3.11+**
- Node.js **18+**
- A free Groq API key from [console.groq.com](https://console.groq.com)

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
Verify the server is healthy at `http://localhost:8000/health`.

### 2. Start the Frontend
```bash
cd voiflow-ui
npm install
npm run dev
```
Open **http://localhost:5173**, allow microphone permissions, and click **Start Call**.

---

## HTTP & WebSocket Reference

### `GET /health`
Returns server status and active model/voice configuration:
```json
{
  "status": "ok",
  "stt_model": "whisper-large-v3",
  "llm_model": "qwen/qwen3.8-27b",
  "tts_voice": "en-US-JennyNeural"
}
```

### `WS /ws/call`

#### Client → Server
| Frame / Payload | Description |
| :--- | :--- |
| `binary` | Raw 16-bit signed integer PCM audio (16 kHz, mono) |
| `{"type": "start"}` | Starts call session, resets VAD/IVR, plays greeting |
| `{"type": "end"}` | Ends call session |
| `{"type": "dtmf", "key": "1"}` | Sends dialpad keypress to IVR state machine |
| `{"type": "mute", "muted": true}` | Mutes/unmutes microphone processing |

#### Server → Client
| Payload | Description |
| :--- | :--- |
| `{"type": "state", "state": "listening\|thinking\|speaking"}` | Current pipeline state |
| `{"type": "transcript", "role": "user\|ai", "text": "...", "final": bool}` | Streaming or final transcript entry |
| `{"type": "audio", "data": "<base64-mp3>"}` | Synthesized MP3 audio chunk |
| `{"type": "tts_fallback", "text": "..."}` | Trigger browser Web Speech API if backend TTS fails |
| `{"type": "stats", "latency": "...ms", "stt": "...ms", "tokens": N}` | Live pipeline telemetry |
| `{"type": "ivr", "level": N, "label": "..."}` | Active IVR menu level and label |
| `{"type": "error", "message": "..."}` | Pipeline error notification |

---

## IVR Menu Map

| Level | Label | Trigger Keys |
| :---: | :--- | :--- |
| `0` | `main menu` | `1` → Account Services, `2` → Recharge, `3` → AI Support |
| `1` | `account services` | `1` → Balance Inquiry, `2` → Plan Details, `0` / `*` → Main Menu |
| `2` | `recharge` | `0` / `*` → Main Menu |
| `3` | `ai support` | `0` / `*` → Main Menu |
| `4` | `balance inquiry` | `*` → Account Services, `0` → Main Menu |
| `5` | `plan details` | `*` → Account Services, `0` → Main Menu |

---

## Known Limitations & Phase 2 Roadmap

Phase 1 intentionally keeps the architecture lightweight and easy to inspect. Planned Phase 2 upgrades:
- **ML-Based VAD:** Replace RMS energy thresholding with Silero VAD / WebRTC VAD for noisy environments.
- **True Barge-In (Interruption):** Decouple `ws.receive()` into a concurrent `asyncio.Task` to cancel active LLM/TTS streams immediately on new speech onset.
- **Persistent Telco Backend & Tool Calling:** Replace simulated account prompts with LLM function calling backed by PostgreSQL and Redis session storage.
- **Production Telephony Transport:** Support WebRTC / SIP trunking for loss-tolerant media streaming and Dockerized deployment.

---

## License

Licensed under the [MIT License](LICENSE).
