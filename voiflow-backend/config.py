import os
from dotenv import load_dotenv

load_dotenv()

# ── Groq API (STT + LLM) ──
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_STT_MODEL = os.getenv("GROQ_STT_MODEL", "whisper-large-v3")
GROQ_LLM_MODEL = os.getenv("GROQ_LLM_MODEL", "qwen/qwen3.8-27b")

# ── Audio & Adaptive VAD settings ──
SAMPLE_RATE = 16000
CHANNELS = 1
CHUNK_DURATION_MS = 256         # size of each PCM buffer from frontend (ms)
SILENCE_THRESHOLD = 1200        # minimum RMS floor below which = silence
SILENCE_DURATION_MS = 750       # ms of continuous silence to trigger end-of-speech
ADAPTIVE_VAD = os.getenv("ADAPTIVE_VAD", "true").lower() == "true"
NOISE_FLOOR_MULTIPLIER = 2.2    # speech threshold = max(SILENCE_THRESHOLD, noise_floor * multiplier)
PRE_ROLL_FRAMES = 2             # preserve leading frames before speech threshold triggers

# ── TTS ──
TTS_VOICE = os.getenv("TTS_VOICE", "en-US-JennyNeural")

# ── Persistence (Phase 2 SQLite Telco Store) ──
DB_PATH = os.getenv("VOIFLOW_DB_PATH", os.path.join(os.path.dirname(__file__), "voiflow.db"))
DEFAULT_CALLER_PHONE = os.getenv("DEFAULT_CALLER_PHONE", "9876543210")

# ── IVR system prompt ──
SYSTEM_PROMPT = """You are EVA, an ultra-fast AI voice assistant for a telecom mobile operator.
You assist callers with real-time balance checks, data plans, recharge packs, and network troubleshooting.
Rules:
- Use the provided tools whenever the caller asks about their balance, plan details, wants to recharge, or reports a network/SIM issue requiring a support ticket.
- Keep responses short, concise, and conversational (1-2 sentences maximum).
- Do not explain your thought process. Respond directly to the user as if speaking on a live phone call."""
