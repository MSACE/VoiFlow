"""Voice Activity Detection — detects when a user stops speaking
by monitoring RMS energy of incoming PCM audio frames."""

import numpy as np
import time
from config import SILENCE_THRESHOLD, SILENCE_DURATION_MS, SAMPLE_RATE


class VADStream:
    """Buffers incoming PCM audio and detects speech boundaries using
    a simple energy-based approach (RMS threshold + silence duration)."""

    def __init__(self):
        self.audio_buffer: list[np.ndarray] = []
        self.silence_start: float | None = None
        self.has_speech = False

    def reset(self):
        self.audio_buffer.clear()
        self.silence_start = None
        self.has_speech = False

    def feed(self, pcm_int16: bytes) -> tuple[bool, np.ndarray | None]:
        """Feed raw PCM Int16 bytes. Returns (speech_ended, full_audio_array).

        - speech_ended=True when user finished speaking → returns accumulated audio.
        - speech_ended=False → returns None, keep feeding.
        """
        samples = np.frombuffer(pcm_int16, dtype=np.int16).astype(np.float32)
        rms = np.sqrt(np.mean(samples ** 2))

        if rms > SILENCE_THRESHOLD:
            # speech detected
            self.has_speech = True
            self.silence_start = None
            self.audio_buffer.append(samples)
            return False, None

        # silence frame
        self.audio_buffer.append(samples)

        if not self.has_speech:
            # no speech yet, just accumulating silence — keep buffer small
            if len(self.audio_buffer) > 10:
                self.audio_buffer = self.audio_buffer[-5:]
            return False, None

        # speech was happening, silence started
        if self.silence_start is None:
            self.silence_start = time.time()

        elapsed_ms = (time.time() - self.silence_start) * 1000

        if elapsed_ms >= SILENCE_DURATION_MS:
            # end of speech detected
            full_audio = np.concatenate(self.audio_buffer)
            self.reset()
            return True, full_audio

        return False, None

    def get_buffered_audio(self) -> np.ndarray | None:
        """Force-flush whatever audio is buffered (for call end)."""
        if not self.audio_buffer or not self.has_speech:
            return None
        full_audio = np.concatenate(self.audio_buffer)
        self.reset()
        return full_audio
