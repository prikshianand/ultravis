"""
enroll_voice.py — One-time CLI voice enrollment for ULTRAVIS (Mark LV).

No GUI changes required. Records 3 short clips from your microphone, creates a
local Resemblyzer voiceprint at `config/voiceprint.npy`, and enables speaker
verification in `config/api_keys.json`.

Usage:
    python enroll_voice.py                  # record & enroll your voice (3 x 5s)
    python enroll_voice.py --install        # install resemblyzer first if missing
    python enroll_voice.py --threshold 0.72 # set similarity threshold (0.30–0.95)
    python enroll_voice.py --test           # live 4s test against saved voiceprint
    python enroll_voice.py --disable        # turn off voice-only gating
    python enroll_voice.py --enable         # turn on voice-only gating
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import audio_devices
from core.speaker_verify import (
    SAMPLE_RATE,
    VOICEPRINT_PATH,
    cosine_similarity,
    is_installed,
    load_voiceprint,
    save_voiceprint,
)
from memory.config_manager import (
    get_input_device,
    get_voice_verify_threshold,
    save_voice_verify_enabled,
    save_voice_verify_threshold,
)


def _record_clip(seconds: float, device) -> np.ndarray:
    import sounddevice as sd
    frames = int(seconds * SAMPLE_RATE)
    audio = sd.rec(frames, samplerate=SAMPLE_RATE, channels=1, dtype="int16", device=device)
    sd.wait()
    return audio.reshape(-1).astype(np.float32) / 32768.0


def _ensure_resemblyzer(auto_install: bool) -> bool:
    if is_installed():
        return True
    if not auto_install:
        print("[ERROR] `resemblyzer` is not installed.")
        print("        Run:  pip install resemblyzer")
        print("        Or:   python enroll_voice.py --install")
        return False
    print("[SETUP] Installing resemblyzer (one-time download)…")
    r = subprocess.run([sys.executable, "-m", "pip", "install", "resemblyzer"])
    return r.returncode == 0 and is_installed()


def main() -> int:
    parser = argparse.ArgumentParser(description="Enroll your voice for ULTRAVIS voice-only recognition.")
    parser.add_argument("--clips", type=int, default=3, help="Number of clips to record (default: 3)")
    parser.add_argument("--seconds", type=float, default=5.0, help="Length of each clip in seconds (default: 5)")
    parser.add_argument("--threshold", type=float, default=None, help="Set cosine similarity threshold (0.30-0.95)")
    parser.add_argument("--install", action="store_true", help="Install resemblyzer if missing")
    parser.add_argument("--test", action="store_true", help="Test your voice against the saved voiceprint")
    parser.add_argument("--enable", action="store_true", help="Enable voice verification in config")
    parser.add_argument("--disable", action="store_true", help="Disable voice verification in config")
    args = parser.parse_args()

    if args.threshold is not None:
        save_voice_verify_threshold(args.threshold)
        print(f"[OK] Saved voice_verify_threshold = {get_voice_verify_threshold():.2f}")

    if args.disable:
        save_voice_verify_enabled(False)
        print("[OK] Voice-only recognition DISABLED in config/api_keys.json.")
        return 0

    if args.enable and not args.test and args.threshold is None:
        if not VOICEPRINT_PATH.is_file():
            print("[WARN] No voiceprint found yet — run `python enroll_voice.py` first.")
        save_voice_verify_enabled(True)
        print("[OK] Voice-only recognition ENABLED in config/api_keys.json.")
        return 0

    if not _ensure_resemblyzer(args.install):
        return 1

    from resemblyzer import VoiceEncoder, preprocess_wav

    mic_name = get_input_device()
    mic_dev = audio_devices.resolve(mic_name, "input")
    print(f"[MIC] Using: {mic_name or 'System default'}")

    encoder = VoiceEncoder()

    if args.test:
        vp = load_voiceprint()
        if vp is None:
            print("[ERROR] No saved voiceprint found. Run `python enroll_voice.py` first.")
            return 1
        thr = get_voice_verify_threshold()
        print("\nSpeak normally for 4 seconds after the prompt…")
        input("Press Enter to start test recording: ")
        print("● Recording (4s)…")
        wav = preprocess_wav(_record_clip(4.0, mic_dev), source_sr=SAMPLE_RATE)
        emb = encoder.embed_utterance(wav)
        score = cosine_similarity(emb, vp)
        verdict = "MATCH (you)" if score >= thr else "NO MATCH (rejected)"
        print(f"[RESULT] Similarity: {score:.3f} | Threshold: {thr:.2f} -> {verdict}")
        return 0

    prompts = [
        "Speak naturally: e.g. 'Hey Ultravis, check my system status and open the browser.'",
        "Speak naturally: e.g. 'What is the weather today and remind me to take a break.'",
        "Speak naturally: e.g. 'Stop, pause the music, turn the volume down, and listen.'",
    ]
    embeddings = []
    for i in range(max(1, args.clips)):
        hint = prompts[i % len(prompts)]
        print(f"\n--- Clip {i + 1}/{args.clips} ({args.seconds:.0f}s) ---")
        print(hint)
        input("Press Enter when ready to record: ")
        print(f"● Recording for {args.seconds:.0f}s…")
        raw = _record_clip(args.seconds, mic_dev)
        wav = preprocess_wav(raw, source_sr=SAMPLE_RATE)
        if wav.size < int(SAMPLE_RATE * 1.0):
            print("[WARN] Very little speech detected — try speaking louder/closer.")
        emb = encoder.embed_utterance(wav)
        embeddings.append(emb)
        print("✓ Captured.")
        time.sleep(0.2)

    avg = np.mean(np.stack(embeddings, axis=0), axis=0)
    out_path = save_voiceprint(avg)
    save_voice_verify_enabled(True)
    thr = get_voice_verify_threshold()
    print(f"\n[DONE] Saved voiceprint to: {out_path}")
    print(f"[DONE] Enabled voice_verify_enabled = true (threshold = {thr:.2f})")
    print("       Restart ULTRAVIS to activate voice-only recognition.")
    print("       Test anytime with: python enroll_voice.py --test")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
