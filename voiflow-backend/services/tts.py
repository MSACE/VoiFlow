"""Text-to-Speech service — converts text sentences to audio using edge-tts
and returns base64-encoded MP3 chunks for browser playback."""

import io
import base64
import logging
import edge_tts
from config import TTS_VOICE

log = logging.getLogger("voiflow.tts")

FALLBACK_VOICES = [TTS_VOICE, "en-US-AriaNeural", "en-US-GuyNeural"]

async def synthesize(text: str) -> str | None:
    """Convert text to speech audio. Returns base64-encoded MP3 string."""
    if not text or not text.strip():
        return None

    # Clean text from any markdown/symbols
    clean_text = text.replace("*", "").replace("#", "").strip()

    for voice in FALLBACK_VOICES:
        try:
            communicate = edge_tts.Communicate(clean_text, voice)
            audio_buffer = io.BytesIO()

            async for chunk in communicate.stream():
                if chunk.get("type") == "audio":
                    audio_buffer.write(chunk["data"])

            audio_bytes = audio_buffer.getvalue()
            if audio_bytes:
                return base64.b64encode(audio_bytes).decode("ascii")
        except Exception as e:
            log.warning(f"TTS failed for voice {voice}: {e}")
            continue

    return None
