"""Speech-to-Text service — transcribes audio using Groq Whisper API."""

import io
import time
import httpx
import numpy as np
import wave
from config import GROQ_API_KEY, GROQ_STT_MODEL, SAMPLE_RATE


def pcm_to_wav_bytes(audio: np.ndarray, sample_rate: int = SAMPLE_RATE) -> bytes:
    """Convert float32 PCM array to WAV bytes for API upload."""
    int16_audio = np.clip(audio, -32768, 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)  # 16-bit
        wf.setframerate(sample_rate)
        wf.writeframes(int16_audio.tobytes())
    return buf.getvalue()


async def transcribe(audio: np.ndarray) -> tuple[str, float]:
    """Send audio to Groq Whisper API. Returns (transcript_text, elapsed_ms)."""

    wav_bytes = pcm_to_wav_bytes(audio)
    start = time.time()

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
            files={"file": ("audio.wav", wav_bytes, "audio/wav")},
            data={
                "model": GROQ_STT_MODEL,
                "response_format": "verbose_json",
                "language": "en",
            },
        )
        resp.raise_for_status()

    elapsed_ms = (time.time() - start) * 1000
    result = resp.json()
    text = result.get("text", "").strip()

    segments = result.get("segments") or []
    if segments:
        max_no_speech = max(seg.get("no_speech_prob", 0.0) for seg in segments)
        if all(seg.get("no_speech_prob", 0.0) > 0.75 for seg in segments):
            return "", elapsed_ms
        if max_no_speech > 0.4 and text.strip(" .,!?").lower() in {
            "you", "thank you", "thanks for watching", "bye", "mbc",
        }:
            return "", elapsed_ms

    return text, elapsed_ms
