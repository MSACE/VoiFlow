# VoiFlow Backend — Real-Time Voice AI & IVR Engine (v0.2.0)

FastAPI + WebSocket backend orchestrating adaptive EWMA VAD, Groq Whisper STT, Groq streaming LLM (`qwen/qwen3.8-27b`) with tool calling, SQLite persistence (`TelcoStore`), `edge-tts`, and concurrent barge-in cancellation.

See the [root README](../README.md) for full architecture, protocol reference, and setup instructions.

## Quick Run & Tests

```bash
pip install -r requirements.txt
cp .env.example .env   # add your GROQ_API_KEY
uvicorn main:app --host 0.0.0.0 --port 8000
```

Run tests:
```bash
pytest -v
```
