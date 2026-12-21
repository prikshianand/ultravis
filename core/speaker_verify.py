"""
core/speaker_verify.py — Local speaker verification (voice-only recognition) for ULTRAVIS (Mark LV).

Design goals (mirrors core/wake_word.py):
  • ZERO cost when off or not enrolled — `resemblyzer` is imported lazily ONLY
    when enabled AND `config/voiceprint.npy` exists on disk.
  • ZERO blocking on the real-time microphone thread — `allows(indata)` only
    checks a cached boolean/timestamp and pushes frames into a bounded queue;
    all embedding inference runs on a dedicated background daemon thread.
  • Graceful fallback — if disabled, not enrolled, or `resemblyzer` is not yet
    installed, audio passes through untouched and a single clear log is emitted.
  • Fully local & offline — voice embeddings never leave the machine.
"""
from __future__ import annotations

import importlib.util
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np

if getattr(sys, "frozen", False):
    _BASE = Path(sys.executable).parent
else:
    _BASE = Path(__file__).resolve().parent.parent

VOICEPRINT_PATH = _BASE / "config" / "voiceprint.npy"
SAMPLE_RATE = 16000
DEFAULT_THRESHOLD = 0.70
DEFAULT_GRACE_SECONDS = 12.0   # keep unlocked after a verified match for short replies
MIN_WINDOW_SECONDS = 1.2       # minimum audio buffered before scoring
WINDOW_SECONDS = 1.8           # rolling window scored by Resemblyzer
SPEECH_RMS_MIN = 0.012         # skip silence frames (float32 scale)


def is_installed() -> bool:
    """True if the `resemblyzer` package is importable (no model load)."""
    try:
        return importlib.util.find_spec("resemblyzer") is not None
    except Exception:
        return False


def is_enrolled(path: Path = VOICEPRINT_PATH) -> bool:
    """True if a saved voiceprint embedding exists on disk."""
    try:
        return path.is_file() and path.stat().st_size > 0
    except Exception:
        return False


def load_voiceprint(path: Path = VOICEPRINT_PATH) -> np.ndarray | None:
    """Load and L2-normalize the stored speaker embedding."""
    if not is_enrolled(path):
        return None
    try:
        vec = np.asarray(np.load(str(path)), dtype=np.float32).reshape(-1)
        norm = float(np.linalg.norm(vec))
        if norm <= 1e-8:
            return None
        return vec / norm
    except Exception:
        return None


def save_voiceprint(embedding: np.ndarray, path: Path = VOICEPRINT_PATH) -> Path:
    """L2-normalize and save a speaker embedding to disk."""
    vec = np.asarray(embedding, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(vec))
    if norm <= 1e-8:
        raise ValueError("Voice embedding is empty / zero-norm.")
    vec = vec / norm
    path.parent.mkdir(parents=True, exist_ok=True)
    np.save(str(path), vec)
    return path


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    """Cosine similarity in [-1, 1] between two 1-D vectors."""
    a = np.asarray(a, dtype=np.float32).reshape(-1)
    b = np.asarray(b, dtype=np.float32).reshape(-1)
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if na <= 1e-8 or nb <= 1e-8 or a.shape != b.shape:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


class SpeakerVerifier:
    """
    Non-blocking background speaker verifier backed by Resemblyzer.

    Usage in the audio callback:
        if self._speaker_verifier is not None:
            if not self._speaker_verifier.allows(indata):
                return
    """

    def __init__(
        self,
        threshold: float = DEFAULT_THRESHOLD,
        grace_seconds: float = DEFAULT_GRACE_SECONDS,
        sample_rate: int = SAMPLE_RATE,
        voiceprint_path: Path = VOICEPRINT_PATH,
        logger: Callable[[str], None] = print,
    ):
        self.threshold = max(0.30, min(0.95, float(threshold)))
        self.grace_seconds = max(2.0, float(grace_seconds))
        self.sample_rate = int(sample_rate)
        self.voiceprint_path = Path(voiceprint_path)
        self._log = logger

        self._queue: queue.Queue[np.ndarray | None] = queue.Queue(maxsize=48)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._encoder = None
        self._voiceprint: np.ndarray | None = None

        self._ready = False
        self._failed_reason: str | None = None
        self._verified_until = 0.0
        self._last_score = 0.0
        self._last_check_t = 0.0

    @property
    def active(self) -> bool:
        return self._ready and self._voiceprint is not None

    @property
    def last_score(self) -> float:
        return self._last_score

    def start(self) -> bool:
        """Load voiceprint & start background verification thread. Safe if unavailable."""
        if self._thread and self._thread.is_alive():
            return self._ready

        vp = load_voiceprint(self.voiceprint_path)
        if vp is None:
            self._failed_reason = f"no voiceprint at {self.voiceprint_path.name}"
            self._log(
                f"[VOICE-ID] Disabled ({self._failed_reason}). "
                "Run `python enroll_voice.py` to enroll your voice."
            )
            return False

        if not is_installed():
            self._failed_reason = "resemblyzer not installed"
            self._log(
                "[VOICE-ID] Disabled (resemblyzer is not installed). "
                "Run `pip install resemblyzer` and `python enroll_voice.py`."
            )
            return False

        self._voiceprint = vp
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._worker,
            name="SpeakerVerifier",
            daemon=True,
        )
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._ready = False

    def allows(self, indata: np.ndarray) -> bool:
        """
        Non-blocking gate called from the real-time microphone callback.

        Returns True when:
          • verifier is not active yet (still loading or unavailable) — never deadlocks mic
          • current time is within the verified grace window (user spoke recently)
        Always queues speech frames so background verification keeps refreshing the window.
        """
        if not self._ready or self._voiceprint is None:
            return True

        # Non-blocking enqueue for background scoring
        try:
            frame = np.asarray(indata).reshape(-1).copy()
            self._queue.put_nowait(frame)
        except queue.Full:
            pass

        return time.monotonic() < self._verified_until

    def _worker(self) -> None:
        try:
            from resemblyzer import VoiceEncoder, preprocess_wav
            self._log("[VOICE-ID] Loading Resemblyzer VoiceEncoder…")
            self._encoder = VoiceEncoder()
            self._ready = True
            self._log(
                f"[VOICE-ID] Active — listening for enrolled voice "
                f"(threshold={self.threshold:.2f}, grace={self.grace_seconds:.0f}s)."
            )
        except Exception as e:
            self._failed_reason = str(e)
            self._ready = False
            self._log(f"[VOICE-ID] Failed to load encoder — mic left ungated: {e}")
            return

        max_samples = int(self.sample_rate * WINDOW_SECONDS)
        min_samples = int(self.sample_rate * MIN_WINDOW_SECONDS)
        buf = np.zeros(0, dtype=np.float32)

        while not self._stop.is_set():
            try:
                item = self._queue.get(timeout=0.25)
            except queue.Empty:
                continue
            if item is None:
                break

            # Convert int16 PCM -> float32 in [-1, 1]
            if item.dtype == np.int16:
                f = item.astype(np.float32) / 32768.0
            else:
                f = item.astype(np.float32)

            rms = float(np.sqrt(np.mean(f * f))) if f.size else 0.0
            if rms < SPEECH_RMS_MIN:
                continue

            buf = np.concatenate((buf, f))
            if buf.size > max_samples:
                buf = buf[-max_samples:]

            now = time.monotonic()
            if buf.size < min_samples or (now - self._last_check_t) < 0.35:
                continue
            self._last_check_t = now

            try:
                wav = preprocess_wav(buf, source_sr=self.sample_rate)
                if wav.size < int(self.sample_rate * 0.4):
                    continue
                emb = self._encoder.embed_utterance(wav)
                score = cosine_similarity(emb, self._voiceprint)
                self._last_score = score
                if score >= self.threshold:
                    was_locked = now >= self._verified_until
                    self._verified_until = now + self.grace_seconds
                    if was_locked:
                        self._log(f"[VOICE-ID] Voice verified (score={score:.2f}) — unlocked.")
                else:
                    # Keep brief debug trace only when actively locked
                    if now >= self._verified_until:
                        self._log(f"[VOICE-ID] Rejected non-matching voice (score={score:.2f}).")
            except Exception as e:
                self._log(f"[VOICE-ID] Scoring error: {e}")
