# VoiFlow Backend — Real-Time Voice AI & IVR Engine

FastAPI + WebSocket backend orchestrating VAD, Groq Whisper STT, Groq streaming LLM (`qwen/qwen3.8-27b`), `edge-tts`, and the DTMF IVR state machine.

See the [root README](../README.md) for full architecture, protocol reference, and setup instructions.

## Quick Run

```bash
pip install -r requirements.txt
cp .env.example .env   # add your GROQ_API_KEY
uvicorn main:app --host 0.0.0.0 --port 8000
```

Health check: `GET http://localhost:8000/health`
