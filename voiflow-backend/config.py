import os
from dotenv import load_dotenv

load_dotenv()

# ── Groq API (STT + LLM) ──
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_STT_MODEL = os.getenv("GROQ_STT_MODEL", "whisper-large-v3")
GROQ_LLM_MODEL = os.getenv("GROQ_LLM_MODEL", "qwen/qwen3.8-27b")

# ── Audio settings ──
SAMPLE_RATE = 16000
CHANNELS = 1
CHUNK_DURATION_MS = 256       # size of each PCM buffer from frontend (ms)
SILENCE_THRESHOLD = 1200      # RMS amplitude below which = silence (noise gate)
SILENCE_DURATION_MS = 750     # ms of continuous silence to trigger end-of-speech

# ── TTS ──
TTS_VOICE = os.getenv("TTS_VOICE", "en-US-JennyNeural")

# ── IVR system prompt ──
SYSTEM_PROMPT = """You are EVA, an ultra-fast AI voice assistant for a telecom mobile operator.
You assist callers with real-time balance checks, data plans, recharge packs, and network troubleshooting.
Rules:
- For balance checks, simulate a realistic response (e.g. "Your current balance is 245 rupees and 50 paise, with 1.4 GB of high-speed data remaining for today.").
- Keep responses short, concise, and conversational (1-2 sentences maximum).
- Do not explain your thought process. Respond directly to the user as if speaking on a live phone call."""
