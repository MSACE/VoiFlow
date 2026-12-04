"""Adaptive Voice Activity Detection — detects speech onset and end-of-speech
using RMS energy, EWMA ambient noise-floor calibration, and a pre-roll buffer."""

import time
from collections import deque
import numpy as np

from config import (
    ADAPTIVE_VAD,
    NOISE_FLOOR_MULTIPLIER,
    PRE_ROLL_FRAMES,
    SILENCE_DURATION_MS,
    SILENCE_THRESHOLD,
)


class VADStream:
    """Buffers incoming PCM audio and detects speech boundaries using an
    adaptive RMS threshold (EWMA ambient noise calibration + pre-roll buffer)."""

    def __init__(
        self,
        base_threshold: float = SILENCE_THRESHOLD,
        silence_duration_ms: float = SILENCE_DURATION_MS,
        adaptive: bool = ADAPTIVE_VAD,
    ):
        self.base_threshold = base_threshold
        self.silence_duration_ms = silence_duration_ms
        self.adaptive = adaptive

        self.audio_buffer: list[np.ndarray] = []
        self.pre_roll: deque[np.ndarray] = deque(maxlen=max(1, PRE_ROLL_FRAMES))
        self.silence_start: float | None = None
        self.has_speech = False
        self.speech_frames = 0
        self.noise_floor: float | None = None

    @property
    def current_threshold(self) -> float:
        if not self.adaptive or self.noise_floor is None:
            return float(self.base_threshold)
        return max(float(self.base_threshold), self.noise_floor * NOISE_FLOOR_MULTIPLIER)

    def reset(self) -> None:
        self.audio_buffer.clear()
        self.pre_roll.clear()
        self.silence_start = None
        self.has_speech = False
        self.speech_frames = 0

    def is_speech_frame(self, pcm_int16: bytes) -> bool:
        """Lightweight check used for mid-turn barge-in speech onset detection."""
        if not pcm_int16:
            return False
        samples = np.frombuffer(pcm_int16, dtype=np.int16).astype(np.float32)
        if samples.size == 0:
            return False
        rms = float(np.sqrt(np.mean(samples ** 2)))
        return rms > self.current_threshold

    def _update_noise_floor(self, rms: float) -> None:
        if not self.adaptive:
            return
        alpha = 0.08
        if self.noise_floor is None:
            self.noise_floor = rms
        else:
            self.noise_floor = (1.0 - alpha) * self.noise_floor + alpha * rms

    def feed(self, pcm_int16: bytes) -> tuple[bool, np.ndarray | None]:
        """Feed raw PCM Int16 bytes. Returns (speech_ended, full_audio_array).

        - speech_ended=True when user finished speaking → returns accumulated audio.
        - speech_ended=False → returns None, keep feeding.
        """
        samples = np.frombuffer(pcm_int16, dtype=np.int16).astype(np.float32)
        if samples.size == 0:
            return False, None

        rms = float(np.sqrt(np.mean(samples ** 2)))
        threshold = self.current_threshold

        if rms > threshold:
            if not self.has_speech and self.pre_roll:
                # Preserve leading consonant frames right before threshold crossing
                self.audio_buffer.extend(self.pre_roll)
                self.pre_roll.clear()
            self.has_speech = True
            self.speech_frames += 1
            self.silence_start = None
            self.audio_buffer.append(samples)
            return False, None

        # Silence frame
        if not self.has_speech:
            self._update_noise_floor(rms)
            self.pre_roll.append(samples)
            return False, None

        self.audio_buffer.append(samples)
        if self.silence_start is None:
            self.silence_start = time.time()

        elapsed_ms = (time.time() - self.silence_start) * 1000.0
        if elapsed_ms >= self.silence_duration_ms:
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
