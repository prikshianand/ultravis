"""
core/speaker_verify.py — Machine-Bound Local Speaker Verification for ULTRAVIS

Design goals:
  • PC-specific binding: every saved voiceprint is paired with a SHA-256 machine
    fingerprint in `config/voice_profile.json`. If the app is downloaded/copied
    onto another PC, the old owner's voiceprint is ignored and the app prompts
    the new PC owner with the Voice Recognition Box.
  • Works out-of-the-box with ZERO extra heavy installs:
      - Uses Resemblyzer (neural d-vector) if `resemblyzer` is installed.
      - Otherwise uses a built-in NumPy/SciPy Spectral + MFCC + Pitch acoustic
        voiceprint engine so speaker verification works immediately on Python 3.13+.
  • Non-blocking on the real-time microphone thread: `allows(indata)` only checks
    a cached timestamp and enqueues audio to a background daemon thread.
  • Bystander rejection: stays LOCKED until the incoming voice matches the
    enrolled owner above threshold, with a tight grace window.
  • Fully local & offline: voice embeddings never leave the machine.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import importlib.util
import json
import os
import platform
import queue
import shutil
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Callable, Optional

import numpy as np

try:
    from scipy.fftpack import dct as _scipy_dct
    _HAVE_SCIPY = True
except Exception:
    _scipy_dct = None
    _HAVE_SCIPY = False

if getattr(sys, "frozen", False):
    _BASE = Path(sys.executable).parent
else:
    _BASE = Path(__file__).resolve().parent.parent

_LEGACY_CONFIG_DIR = _BASE / "config"


def _data_config_dir() -> Path:
    """Return a per-user folder that survives app updates and reinstalls.

    Windows: %LOCALAPPDATA%\\ULTRAVIS\\config
    Other:   ~/.ultravis/config
    """
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or ""
    d = (Path(base) / "ULTRAVIS" / "config") if base else (Path.home() / ".ultravis" / "config")
    try:
        d.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return d


VOICEPRINT_PATH = _data_config_dir() / "voiceprint.npy"
VOICE_PROFILE_PATH = _data_config_dir() / "voice_profile.json"


def _migrate_legacy_voiceprint() -> None:
    """Move a voiceprint saved by an older version (inside the app folder)
    into the new per-user folder, so the user is not asked to enroll again."""
    try:
        legacy_vp = _LEGACY_CONFIG_DIR / "voiceprint.npy"
        legacy_pr = _LEGACY_CONFIG_DIR / "voice_profile.json"
        if legacy_vp.is_file() and not VOICEPRINT_PATH.is_file():
            VOICEPRINT_PATH.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(legacy_vp), str(VOICEPRINT_PATH))
            if legacy_pr.is_file():
                shutil.copy2(str(legacy_pr), str(VOICE_PROFILE_PATH))
    except Exception:
        pass


_migrate_legacy_voiceprint()

SAMPLE_RATE = 16000
DEFAULT_THRESHOLD_RESEMBLYZER = 0.72
DEFAULT_THRESHOLD_SPECTRAL = 0.75
DEFAULT_THRESHOLD = DEFAULT_THRESHOLD_SPECTRAL
DEFAULT_GRACE_SECONDS = 1.6    # tight single-utterance window; instantly relocks on mismatch
MIN_WINDOW_SECONDS = 0.75      # minimum speech buffered before scoring
WINDOW_SECONDS = 1.8           # rolling window scored by verifier
SPEECH_RMS_MIN = 0.0012        # very low floor so distant speech (2-5 m) is captured
# Spectral MFCC pitch-delta guard (indices 60:62 hold normalized median/mean F0)
PITCH_DIFF_MAX = 0.050


# ─────────────────────────────────────────────────────────────────────────────
# Machine Fingerprint & Profile Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _raw_os_machine_guid() -> str:
    """Return the persistent OS-level machine GUID if available."""
    raw_guid = ""
    if platform.system() == "Windows":
        try:
            import winreg
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Cryptography",
                0,
                winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
            ) as key:
                raw_guid = str(winreg.QueryValueEx(key, "MachineGuid")[0] or "").strip()
        except Exception:
            raw_guid = ""
    else:
        for p in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
            try:
                fp = Path(p)
                if fp.is_file():
                    raw_guid = fp.read_text(encoding="utf-8", errors="ignore").strip()
                    if raw_guid:
                        break
            except Exception:
                pass
    return raw_guid


def get_machine_id() -> str:
    """Return a stable SHA-256 fingerprint unique to this PC.

    Uses the persistent OS MachineGuid (never changes on reboot, Wi-Fi/VPN
    toggle, or adapter order). Falls back to `uuid.getnode()` only when no
    OS-level machine GUID is available.
    """
    parts: list[str] = [platform.system(), platform.machine()]
    raw_guid = _raw_os_machine_guid()
    if raw_guid:
        parts.append(raw_guid)
    else:
        parts.append(str(uuid.getnode()))
    parts.append(str(os.environ.get("COMPUTERNAME") or platform.node() or ""))

    digest = hashlib.sha256("|".join(parts).encode("utf-8", errors="ignore")).hexdigest()
    return digest


def _legacy_machine_id() -> str:
    """Previous machine ID formula that always mixed in `uuid.getnode()`.

    Used only to migrate an already-enrolled voice profile on this PC to the
    stable ID without asking the user to re-record samples.
    """
    parts: list[str] = [platform.system(), platform.machine()]
    raw_guid = _raw_os_machine_guid()
    if raw_guid:
        parts.append(raw_guid)
    parts.append(str(uuid.getnode()))
    parts.append(str(os.environ.get("COMPUTERNAME") or platform.node() or ""))
    return hashlib.sha256("|".join(parts).encode("utf-8", errors="ignore")).hexdigest()


def short_machine_id() -> str:
    return get_machine_id()[:10].upper()


def is_resemblyzer_installed() -> bool:
    try:
        return importlib.util.find_spec("resemblyzer") is not None
    except Exception:
        return False


def is_installed() -> bool:
    """Always True because built-in spectral_mfcc engine needs only numpy."""
    return True


def active_engine_name() -> str:
    return "resemblyzer" if is_resemblyzer_installed() else "spectral_mfcc"


def default_threshold_for_engine(engine: str | None = None) -> float:
    eng = (engine or active_engine_name()).lower()
    return DEFAULT_THRESHOLD_RESEMBLYZER if eng == "resemblyzer" else DEFAULT_THRESHOLD_SPECTRAL


def load_voice_profile(profile_path: Path = VOICE_PROFILE_PATH) -> dict | None:
    try:
        if not profile_path.is_file():
            return None
        data = json.loads(profile_path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def save_voice_profile(
    owner_name: str,
    engine: str,
    threshold: float,
    sample_count: int = 3,
    profile_path: Path = VOICE_PROFILE_PATH,
    machine_id: str | None = None,
) -> Path:
    profile = {
        "machine_id": machine_id or get_machine_id(),
        "owner_name": (owner_name or "Owner").strip()[:48] or "Owner",
        "engine": str(engine),
        "threshold": round(float(threshold), 3),
        "sample_count": int(sample_count),
        "enrolled_at": _dt.datetime.now().isoformat(timespec="seconds"),
    }
    profile_path.parent.mkdir(parents=True, exist_ok=True)
    profile_path.write_text(json.dumps(profile, indent=2), encoding="utf-8")
    return profile_path


def is_enrolled(path: Path = VOICEPRINT_PATH) -> bool:
    """True if any voiceprint file exists on disk."""
    try:
        return path.is_file() and path.stat().st_size > 0
    except Exception:
        return False


def is_enrolled_for_this_pc(
    path: Path = VOICEPRINT_PATH,
    profile_path: Path = VOICE_PROFILE_PATH,
) -> bool:
    """
    True ONLY when a valid voiceprint exists AND its profile machine_id matches
    this exact PC. Ensures downloading the app onto another PC never uses the
    previous owner's voiceprint.
    """
    if not is_enrolled(path):
        return False
    profile = load_voice_profile(profile_path)
    if not profile:
        return False
    stored_id = str(profile.get("machine_id", ""))
    stable_id = get_machine_id()
    if stored_id == stable_id:
        return True
    # Seamless migration for profiles created with the older MAC-dependent hash
    if stored_id and stored_id == _legacy_machine_id():
        try:
            profile["machine_id"] = stable_id
            profile_path.write_text(json.dumps(profile, indent=2), encoding="utf-8")
        except Exception:
            pass
        return True
    return False


def clear_voiceprint(
    path: Path = VOICEPRINT_PATH,
    profile_path: Path = VOICE_PROFILE_PATH,
) -> None:
    for p in (path, profile_path):
        try:
            if p.is_file():
                p.unlink()
        except Exception:
            pass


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


# ─────────────────────────────────────────────────────────────────────────────
# Pure NumPy/SciPy Acoustic Voiceprint Engine (MFCC + Spectral + Pitch)
# ─────────────────────────────────────────────────────────────────────────────

def _hz_to_mel(hz: np.ndarray | float) -> np.ndarray | float:
    return 2595.0 * np.log10(1.0 + np.asarray(hz, dtype=np.float64) / 700.0)


def _mel_to_hz(mel: np.ndarray | float) -> np.ndarray | float:
    return 700.0 * (10.0 ** (np.asarray(mel, dtype=np.float64) / 2595.0) - 1.0)


def _mel_filterbank(sr: int, n_fft: int, n_mels: int = 40, fmin: float = 80.0, fmax: float = 7600.0) -> np.ndarray:
    fmax = min(fmax, sr * 0.49)
    mel_pts = np.linspace(_hz_to_mel(fmin), _hz_to_mel(fmax), n_mels + 2)
    hz_pts = _mel_to_hz(mel_pts)
    bins = np.floor((n_fft + 1) * hz_pts / sr).astype(int)
    bins = np.clip(bins, 0, n_fft // 2)
    fb = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float64)
    for m in range(1, n_mels + 1):
        left, center, right = bins[m - 1], bins[m], bins[m + 1]
        if center > left:
            for k in range(left, center):
                fb[m - 1, k] = (k - left) / float(center - left)
        if right > center:
            for k in range(center, right):
                fb[m - 1, k] = (right - k) / float(right - center)
    return fb


def _dct_type2(x: np.ndarray, n_out: int) -> np.ndarray:
    if _scipy_dct is not None:
        return _scipy_dct(x, type=2, axis=-1, norm="ortho")[..., :n_out]
    # Pure NumPy fallback DCT-II
    n = x.shape[-1]
    k = np.arange(n_out)[:, None]
    i = np.arange(n)[None, :]
    basis = np.cos(np.pi * k * (2 * i + 1) / (2.0 * n))
    return (x @ basis.T) * np.sqrt(2.0 / n)


def _to_float32_mono(audio: np.ndarray) -> np.ndarray:
    arr = np.asarray(audio)
    if arr.ndim > 1:
        arr = np.mean(arr, axis=1)
    if arr.dtype == np.int16:
        arr = arr.astype(np.float32) / 32768.0
    else:
        arr = arr.astype(np.float32)
    return np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)


def _strip_silence(wav: np.ndarray, sr: int, frame_ms: int = 25, rms_floor: float = SPEECH_RMS_MIN) -> np.ndarray:
    win = max(160, int(sr * frame_ms / 1000))
    if wav.size < win * 2:
        return wav
    n_frames = wav.size // win
    trimmed = wav[: n_frames * win].reshape(n_frames, win)
    rms = np.sqrt(np.mean(trimmed * trimmed, axis=1))
    # Adaptive floor: keep frames above both fixed floor and 18% of active level
    # so softer syllables from a distance are preserved.
    peak = float(np.percentile(rms, 90)) if rms.size else 0.0
    thresh = max(rms_floor, peak * 0.18)
    mask = rms >= thresh
    if not np.any(mask):
        return np.zeros(0, dtype=np.float32)
    return trimmed[mask].reshape(-1).astype(np.float32)


def _estimate_pitch_stats(wav: np.ndarray, sr: int) -> np.ndarray:
    """Estimate voiced fundamental frequency (F0) statistics via autocorrelation."""
    frame_len = int(sr * 0.032)
    hop = int(sr * 0.016)
    min_lag = max(1, int(sr / 380.0))  # 380 Hz max
    max_lag = min(frame_len - 2, int(sr / 65.0))  # 65 Hz min
    if wav.size < frame_len + hop or max_lag <= min_lag:
        return np.zeros(4, dtype=np.float32)

    f0_vals: list[float] = []
    for start in range(0, wav.size - frame_len, hop):
        fr = wav[start : start + frame_len]
        fr = fr - np.mean(fr)
        energy = float(np.dot(fr, fr))
        if energy < 1e-4:
            continue
        spec = np.fft.rfft(fr, n=frame_len * 2)
        ac = np.fft.irfft(spec * np.conj(spec))[: max_lag + 1]
        if ac[0] <= 1e-8:
            continue
        seg = ac[min_lag : max_lag + 1] / ac[0]
        peak_i = int(np.argmax(seg))
        peak_val = float(seg[peak_i])
        if peak_val > 0.36:
            lag = min_lag + peak_i
            f0_vals.append(float(sr) / float(lag))

    if len(f0_vals) < 3:
        return np.zeros(4, dtype=np.float32)
    arr = np.asarray(f0_vals, dtype=np.float32)
    # Normalize around ~150 Hz so pitch contributes cleanly alongside MFCCs
    return np.asarray([
        (float(np.median(arr)) - 150.0) / 100.0,
        (float(np.mean(arr)) - 150.0) / 100.0,
        float(np.std(arr)) / 80.0,
        float(np.percentile(arr, 75) - np.percentile(arr, 25)) / 80.0,
    ], dtype=np.float32)


def extract_spectral_embedding(audio: np.ndarray, sr: int = SAMPLE_RATE) -> np.ndarray | None:
    """
    Compute a normalized speaker voiceprint vector using:
      - Pre-emphasis + RMS silence trimming
      - 40-band Log-Mel filterbank + 20 MFCCs (c1..c20, skipping energy c0)
      - MFCC mean, std, and delta-MFCC std
      - Voiced pitch (F0) statistics
      - Spectral centroid / bandwidth / rolloff
    """
    wav = _to_float32_mono(audio)
    wav = _strip_silence(wav, sr)
    if wav.size < int(sr * 0.35):
        return None

    # Normalize loudness so speaking distance matters less
    rms = float(np.sqrt(np.mean(wav * wav)))
    if rms > 1e-6:
        wav = wav / rms * 0.1

    # Pre-emphasis filter
    wav = np.append(wav[0], wav[1:] - 0.97 * wav[:-1])

    n_fft = 512
    win_len = int(sr * 0.025)
    hop = int(sr * 0.010)
    if wav.size < win_len + hop:
        return None

    n_frames = 1 + (wav.size - win_len) // hop
    idx = np.arange(win_len)[None, :] + np.arange(n_frames)[:, None] * hop
    frames = wav[idx] * np.hamming(win_len)[None, :]

    mag = np.abs(np.fft.rfft(frames, n=n_fft, axis=1))
    power = (mag ** 2) / float(n_fft)

    fb = _mel_filterbank(sr, n_fft, n_mels=40, fmin=80.0, fmax=min(7600.0, sr * 0.48))
    mel_spec = np.maximum(power @ fb.T, 1e-10)
    log_mel = np.log(mel_spec)

    mfcc = _dct_type2(log_mel, n_out=21)[:, 1:21]  # c1..c20 (vocal tract timbre)
    # Delta MFCCs capture cadence/articulation
    if mfcc.shape[0] >= 3:
        delta = np.diff(mfcc, axis=0)
        d_std = np.std(delta, axis=0)
    else:
        d_std = np.zeros(20, dtype=np.float64)

    mfcc_mean = np.mean(mfcc, axis=0)
    mfcc_std = np.std(mfcc, axis=0)

    # Spectral shape features (normalized)
    freqs = np.linspace(0.0, sr * 0.5, power.shape[1])
    p_sum = np.sum(power, axis=1, keepdims=True) + 1e-10
    centroid = np.sum(power * freqs[None, :], axis=1) / p_sum[:, 0]
    bandwidth = np.sqrt(np.sum(power * ((freqs[None, :] - centroid[:, None]) ** 2), axis=1) / p_sum[:, 0])
    cum = np.cumsum(power, axis=1) / p_sum
    rolloff_idx = np.argmax(cum >= 0.85, axis=1)
    rolloff = freqs[rolloff_idx]

    spec_stats = np.asarray([
        (float(np.mean(centroid)) - 1500.0) / 1000.0,
        float(np.std(centroid)) / 1000.0,
        (float(np.mean(bandwidth)) - 1200.0) / 800.0,
        (float(np.mean(rolloff)) - 3000.0) / 1500.0,
    ], dtype=np.float32)

    pitch_stats = _estimate_pitch_stats(wav, sr)

    # Combine with stronger weight on vocal tract MFCC mean + pitch
    vec = np.concatenate([
        (mfcc_mean * 1.45).astype(np.float32),
        (mfcc_std * 0.55).astype(np.float32),
        (d_std * 0.45).astype(np.float32),
        (pitch_stats * 2.20).astype(np.float32),
        (spec_stats * 0.85).astype(np.float32),
    ])
    norm = float(np.linalg.norm(vec))
    if norm <= 1e-8:
        return None
    return (vec / norm).astype(np.float32)


def extract_embedding(
    audio: np.ndarray,
    sr: int = SAMPLE_RATE,
    engine: str | None = None,
    encoder=None,
) -> np.ndarray | None:
    """Extract a normalized speaker embedding using the selected engine."""
    eng = (engine or active_engine_name()).lower()
    if eng == "resemblyzer" and is_resemblyzer_installed():
        from resemblyzer import VoiceEncoder, preprocess_wav
        enc = encoder or VoiceEncoder()
        wav = preprocess_wav(_to_float32_mono(audio), source_sr=sr)
        if wav.size < int(sr * 0.4):
            return None
        emb = np.asarray(enc.embed_utterance(wav), dtype=np.float32).reshape(-1)
        norm = float(np.linalg.norm(emb))
        return (emb / norm) if norm > 1e-8 else None
    return extract_spectral_embedding(audio, sr=sr)


def enroll_from_samples(
    samples: list[np.ndarray],
    owner_name: str = "Owner",
    sr: int = SAMPLE_RATE,
    threshold: float | None = None,
    voiceprint_path: Path = VOICEPRINT_PATH,
    profile_path: Path = VOICE_PROFILE_PATH,
) -> tuple[np.ndarray, dict]:
    """
    Build a machine-bound voiceprint from multiple recorded speech samples,
    saving both `voiceprint.npy` and `voice_profile.json`.
    """
    engine = active_engine_name()
    encoder = None
    if engine == "resemblyzer":
        from resemblyzer import VoiceEncoder
        encoder = VoiceEncoder()

    embeddings: list[np.ndarray] = []
    for sample in samples:
        emb = extract_embedding(sample, sr=sr, engine=engine, encoder=encoder)
        if emb is not None:
            embeddings.append(emb)

    if not embeddings:
        raise ValueError("No clear speech detected in the recorded samples. Please speak louder and try again.")

    avg = np.mean(np.stack(embeddings, axis=0), axis=0)
    norm = float(np.linalg.norm(avg))
    if norm <= 1e-8:
        raise ValueError("Computed voiceprint is invalid.")
    avg = (avg / norm).astype(np.float32)

    thr = float(threshold) if threshold is not None else default_threshold_for_engine(engine)
    thr = max(0.40, min(0.96, thr))

    save_voiceprint(avg, voiceprint_path)
    save_voice_profile(
        owner_name=owner_name,
        engine=engine,
        threshold=thr,
        sample_count=len(embeddings),
        profile_path=profile_path,
    )
    profile = load_voice_profile(profile_path) or {}
    return avg, profile


def score_embedding(
    emb: np.ndarray,
    voiceprint: np.ndarray,
    threshold: float,
    engine: str = "spectral_mfcc",
) -> tuple[bool, float, str]:
    """Compare a candidate embedding against the owner's voiceprint.

    For `spectral_mfcc` (68-dim), combines:
      1. Overall cosine similarity >= threshold
      2. Vocal-tract MFCC-mean cosine similarity (indices 0:20)
      3. Pitch (F0) consistency guard (indices 60:61) to reject different-pitch
         speakers (e.g., male vs. female / adult vs. child) even if spectral
         shape happens to overlap.
    Returns (matched, score, reason).
    """
    score = cosine_similarity(emb, voiceprint)
    if score < threshold:
        return False, score, "similarity below threshold"

    if engine == "spectral_mfcc" and emb.shape[0] >= 64 and voiceprint.shape[0] >= 64:
        mfcc_sim = cosine_similarity(emb[:20], voiceprint[:20])
        mfcc_min = max(0.68, threshold - 0.03)
        if mfcc_sim < mfcc_min:
            return False, min(score, mfcc_sim), f"vocal-tract mismatch ({mfcc_sim:.2f} < {mfcc_min:.2f})"

        ref_p0 = float(voiceprint[60])
        cand_p0 = float(emb[60])
        # Check pitch difference only when voiced pitch energy is present
        if (abs(ref_p0) > 0.005 or abs(cand_p0) > 0.005) and abs(cand_p0 - ref_p0) > PITCH_DIFF_MAX:
            return False, min(score, max(0.0, threshold - 0.10)), "pitch mismatch"

    return True, score, "matched"


def verify_sample(
    audio: np.ndarray,
    sr: int = SAMPLE_RATE,
    voiceprint_path: Path = VOICEPRINT_PATH,
    profile_path: Path = VOICE_PROFILE_PATH,
) -> tuple[bool, float, str]:
    """
    Score a single recorded sample against this PC's enrolled voiceprint.
    Returns (matched, score, message).
    """
    if not is_enrolled_for_this_pc(voiceprint_path, profile_path):
        return False, 0.0, "No voiceprint enrolled for this PC."

    profile = load_voice_profile(profile_path) or {}
    engine = str(profile.get("engine") or active_engine_name())
    threshold = float(profile.get("threshold") or default_threshold_for_engine(engine))
    vp = load_voiceprint(voiceprint_path)
    if vp is None:
        return False, 0.0, "Saved voiceprint could not be read."

    emb = extract_embedding(audio, sr=sr, engine=engine)
    if emb is None:
        return False, 0.0, "No clear speech detected — please speak up slightly and try again."
    if emb.shape != vp.shape:
        return False, 0.0, "Voiceprint format mismatch — please re-enroll."

    matched, score, reason = score_embedding(emb, vp, threshold, engine=engine)
    pct = int(round(max(0.0, min(1.0, score)) * 100))
    if matched:
        return True, score, f"VERIFIED ({pct}%) — Welcome, {profile.get('owner_name', 'Owner')}!"
    return False, score, f"REJECTED ({pct}%) — Voice does not match enrolled owner ({reason})."


# ─────────────────────────────────────────────────────────────────────────────
# Non-Blocking Live Microphone Speaker Verifier
# ─────────────────────────────────────────────────────────────────────────────

class SpeakerVerifier:
    """
    Non-blocking background speaker verifier.
    Only activates when a voiceprint bound to THIS PC exists!
    """

    def __init__(
        self,
        threshold: float | None = None,
        grace_seconds: float = DEFAULT_GRACE_SECONDS,
        sample_rate: int = SAMPLE_RATE,
        voiceprint_path: Path = VOICEPRINT_PATH,
        profile_path: Path = VOICE_PROFILE_PATH,
        logger: Callable[[str], None] = print,
        on_status: Optional[Callable[[str, float], None]] = None,
    ):
        self._explicit_threshold = threshold
        self.threshold = float(threshold) if threshold is not None else DEFAULT_THRESHOLD
        self.grace_seconds = max(1.5, float(grace_seconds))
        self.sample_rate = int(sample_rate)
        self.voiceprint_path = Path(voiceprint_path)
        self.profile_path = Path(profile_path)
        self._log = logger
        self._on_status = on_status

        self._queue: queue.Queue[np.ndarray | None] = queue.Queue(maxsize=48)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._encoder = None
        self._voiceprint: np.ndarray | None = None
        self._engine: str = active_engine_name()
        self._owner_name: str = "Owner"

        self._ready = False
        self._enabled = True
        self._failed_reason: str | None = None
        self._verified_until = 0.0
        self._last_score = 0.0
        self._last_check_t = 0.0
        self._session_verified = False

    def mark_verified(self, verified: bool = True, score: float = 1.0) -> None:
        """Manually update session verification state after an interactive Voice Test.

        NOTE: Does NOT open a blind pass-through grace window — live microphone
        audio is still verified continuously against the owner's voiceprint so a
        bystander speaking right after the Voice Test is immediately rejected.
        """
        self._session_verified = bool(verified)
        self._last_score = float(score) if verified else 0.0
        self._verified_until = 0.0
        if verified:
            self._emit_status("locked", 0.0)
        else:
            self._emit_status("rejected", 0.0)

    @property
    def session_verified(self) -> bool:
        return self._session_verified

    @property
    def active(self) -> bool:
        return self._ready and self._voiceprint is not None

    @property
    def last_score(self) -> float:
        return self._last_score

    @property
    def owner_name(self) -> str:
        return self._owner_name

    @property
    def engine_name(self) -> str:
        return self._engine

    def reload(self) -> bool:
        """Stop and reload the voiceprint for this PC without restarting the app."""
        self.stop()
        self._verified_until = 0.0
        self._last_score = 0.0
        return self.start()

    def start(self) -> bool:
        """Load voiceprint bound to THIS PC & start background verification thread."""
        if self._thread and self._thread.is_alive():
            return self._ready

        if not is_enrolled_for_this_pc(self.voiceprint_path, self.profile_path):
            self._failed_reason = "no voiceprint bound to this PC"
            self._log(
                "[VOICE-ID] Waiting for Voice Recognition Box enrollment on this PC "
                f"(PC ID: {short_machine_id()})."
            )
            return False

        profile = load_voice_profile(self.profile_path) or {}
        vp = load_voiceprint(self.voiceprint_path)
        if vp is None:
            self._failed_reason = "invalid voiceprint file"
            return False

        self._owner_name = str(profile.get("owner_name") or "Owner")
        self._engine = str(profile.get("engine") or active_engine_name())
        if self._explicit_threshold is not None:
            self.threshold = max(0.40, min(0.96, float(self._explicit_threshold)))
        else:
            self.threshold = max(
                0.40,
                min(0.96, float(profile.get("threshold") or default_threshold_for_engine(self._engine))),
            )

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
        if self._thread and self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=1.5)
        self._thread = None
        self._ready = False

    def set_enabled(self, enabled: bool) -> None:
        """Enable/disable live owner-voice enforcement without deleting the voiceprint."""
        self._enabled = bool(enabled)
        if not self._enabled:
            self._emit_status("open", 1.0)
        else:
            self._verified_until = 0.0
            self._emit_status("locked", 0.0)

    @property
    def enabled(self) -> bool:
        return self._enabled

    def allows(self, indata: np.ndarray) -> bool:
        """
        Non-blocking gate called from the real-time microphone callback.
        When Owner Lock is disabled (`_enabled=False`), all voices pass freely.
        Stays LOCKED while active until the enrolled owner's voice matches.
        """
        if not self._enabled or not self._ready or self._voiceprint is None:
            return True

        try:
            frame = np.asarray(indata).reshape(-1).copy()
            self._queue.put_nowait(frame)
        except queue.Full:
            pass

        return time.monotonic() < self._verified_until

    def _emit_status(self, status: str, score: float) -> None:
        if not self._enabled and status == "rejected":
            return
        if self._on_status:
            try:
                self._on_status(status, score)
            except Exception:
                pass

    def _worker(self) -> None:
        try:
            if self._engine == "resemblyzer" and is_resemblyzer_installed():
                from resemblyzer import VoiceEncoder
                self._log("[VOICE-ID] Loading Resemblyzer VoiceEncoder…")
                self._encoder = VoiceEncoder()
            else:
                self._engine = "spectral_mfcc"
                self._encoder = None
            self._ready = True
            self._log(
                f"[VOICE-ID] Active for '{self._owner_name}' on PC {short_machine_id()} "
                f"(engine={self._engine}, threshold={self.threshold:.2f}, grace={self.grace_seconds:.0f}s)."
            )
            self._emit_status("locked", 0.0)
        except Exception as e:
            self._failed_reason = str(e)
            self._ready = False
            self._log(f"[VOICE-ID] Failed to initialize — mic left ungated: {e}")
            return

        max_samples = int(self.sample_rate * WINDOW_SECONDS)
        min_samples = int(self.sample_rate * MIN_WINDOW_SECONDS)
        buf = np.zeros(0, dtype=np.float32)
        noise_floor = SPEECH_RMS_MIN * 0.5  # tracks ambient room noise
        reject_streak = 0

        while not self._stop.is_set():
            try:
                item = self._queue.get(timeout=0.25)
            except queue.Empty:
                continue
            if item is None:
                break

            f = _to_float32_mono(item)
            rms = float(np.sqrt(np.mean(f * f))) if f.size else 0.0
            speech_gate = max(SPEECH_RMS_MIN, noise_floor * 2.0)
            if rms < speech_gate:
                # Slowly adapt ambient noise floor so steady fan/AC hum is ignored
                # while quiet distant speech above the room floor still passes.
                noise_floor = min(0.015, max(0.0005, noise_floor * 0.92 + rms * 0.08))
                # Silence clears the transient reject streak so room noise never
                # builds up into a false "bystander" announcement.
                reject_streak = 0
                continue

            buf = np.concatenate((buf, f))
            if buf.size > max_samples:
                buf = buf[-max_samples:]

            now = time.monotonic()
            if buf.size < min_samples or (now - self._last_check_t) < 0.30:
                continue
            self._last_check_t = now

            try:
                emb = extract_embedding(
                    buf,
                    sr=self.sample_rate,
                    engine=self._engine,
                    encoder=self._encoder,
                )
                if emb is None or emb.shape != self._voiceprint.shape:
                    continue
                matched, score, reason = score_embedding(
                    emb,
                    self._voiceprint,
                    self.threshold,
                    engine=self._engine,
                )
                self._last_score = score
                if matched:
                    reject_streak = 0
                    was_locked = now >= self._verified_until
                    self._verified_until = now + self.grace_seconds
                    if was_locked:
                        self._log(f"[VOICE-ID] Verified '{self._owner_name}' (score={score:.2f}) — unlocked.")
                    self._emit_status("verified", score)
                else:
                    # IMMEDIATELY re-lock and clear buffer — never let a bystander
                    # ride the tail of the owner's grace window.
                    self._verified_until = 0.0
                    buf_rms = float(np.sqrt(np.mean(buf * buf))) if buf.size else 0.0
                    has_voiced_pitch = True
                    if self._engine == "spectral_mfcc" and emb.shape[0] >= 64:
                        has_voiced_pitch = (abs(float(emb[60])) > 0.004) or (float(emb[62]) > 0.008)
                    is_real_speech = (
                        buf_rms >= max(0.008, noise_floor * 3.0)
                        and has_voiced_pitch
                    )
                    buf = np.zeros(0, dtype=np.float32)
                    if not is_real_speech:
                        # Quiet room noise / fan / click — keep locked silently
                        # without announcing "I only respond to my owner's voice."
                        reject_streak = 0
                        continue
                    reject_streak += 1
                    self._log(
                        f"[VOICE-ID] Rejected bystander voice (score={score:.2f} < {self.threshold:.2f}, {reason}, streak={reject_streak})."
                    )
                    if reject_streak >= 2:
                        reject_streak = 0
                        self._emit_status("rejected", score)
            except Exception as e:
                self._log(f"[VOICE-ID] Scoring error: {e}")
