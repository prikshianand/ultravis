"""Real Gemini AI chat, microphone listening (sounddevice), and voice replies."""
from __future__ import annotations

import io
import os
import subprocess
import threading
import time
import wave

from PyQt6.QtCore import QObject, pyqtSignal

from popups import load_saved_api_key

try:
    import numpy as np
    import sounddevice as sd
except Exception:
    np = None  # type: ignore[assignment]
    sd = None  # type: ignore[assignment]

try:
    from google import genai
    from google.genai import types as genai_types
except Exception:
    genai = None  # type: ignore[assignment]
    genai_types = None  # type: ignore[assignment]


_SAMPLE_RATE = 16000
# The text/audio model for every request. gemini-2.5-flash is retired for new
# keys (404 NOT_FOUND), so the app uses Gemini 3 Flash Preview.
_MODEL = "gemini-3-flash-preview"
_CHUNK_MS = 100
_CHUNK_SAMPLES = int(_SAMPLE_RATE * _CHUNK_MS / 1000)


class UltravisAssistant(QObject):
    """Background voice + Gemini text assistant communicating via Qt signals."""

    transcript_ready = pyqtSignal(str)     # user speech transcribed
    reply_ready = pyqtSignal(str)          # assistant reply text
    status_changed = pyqtSignal(str)       # short status / error message
    audio_level = pyqtSignal(float)        # 0.0..1.0 live mic level
    command_detected = pyqtSignal(str)     # local UI command detected from speech
    speaking_changed = pyqtSignal(bool)    # True while ULTRAVIS voice output plays

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._client = None
        self._api_key = ""
        self._spider_mode = False
        self._mic_enabled = True
        self._standby = False
        self._running = True
        self._history: list[dict[str, str]] = []
        self._speaking_lock = threading.Lock()
        self._reload_client()

        # Start non-blocking microphone listener thread
        self._mic_thread = threading.Thread(target=self._mic_loop, daemon=True)
        self._mic_thread.start()

    # ── Public controls ──────────────────────────────────────────────────────
    def reload_api_key(self) -> bool:
        return self._reload_client()

    def set_spider_mode(self, enabled: bool) -> None:
        self._spider_mode = bool(enabled)

    def set_mic_enabled(self, enabled: bool) -> None:
        self._mic_enabled = bool(enabled)

    def set_standby(self, standby: bool) -> None:
        self._standby = bool(standby)

    def stop(self) -> None:
        self._running = False

    def ask_text(self, text: str) -> None:
        """Send a typed message to Gemini on a background thread."""
        clean = (text or "").strip()
        if not clean:
            return
        threading.Thread(target=self._handle_text, args=(clean,), daemon=True).start()

    # ── Gemini client ────────────────────────────────────────────────────────
    def _reload_client(self) -> bool:
        key = load_saved_api_key() or os.environ.get("GEMINI_API_KEY", "").strip()
        if not key or genai is None:
            self._client = None
            self._api_key = ""
            return False
        if key == self._api_key and self._client is not None:
            return True
        try:
            self._client = genai.Client(api_key=key)
            self._api_key = key
            return True
        except Exception as e:
            self._client = None
            self.status_changed.emit(f"Gemini init error: {e}")
            return False

    def _system_instruction(self) -> str:
        name = "SPIDERVIS" if self._spider_mode else "ULTRAVIS"
        return (
            f"You are {name}, a sharp, helpful desktop voice assistant. "
            "Keep replies concise, natural, and direct (1–3 sentences unless asked for detail)."
        )

    def _handle_text(self, text: str) -> None:
        if not self._reload_client():
            self.reply_ready.emit(
                "No Gemini API key configured. Type 'api' to add your key for live AI replies."
            )
            return
        try:
            contents = []
            for turn in self._history[-8:]:
                contents.append(turn["role"] + ": " + turn["text"])
            contents.append("user: " + text)
            prompt = "\n".join(contents)
            resp = self._client.models.generate_content(
                model=_MODEL,
                contents=prompt,
                config=genai_types.GenerateContentConfig(
                    system_instruction=self._system_instruction(),
                    temperature=0.7,
                ),
            )
            reply = (getattr(resp, "text", "") or "").strip()
            if not reply:
                reply = "I heard you, but received an empty response."
            self._history.append({"role": "user", "text": text})
            self._history.append({"role": "assistant", "text": reply})
            self.reply_ready.emit(reply)
            self._speak_async(reply)
        except Exception as e:
            msg = str(e)
            if "API_KEY" in msg.upper() or "401" in msg or "403" in msg:
                self.status_changed.emit("Invalid or restricted Gemini API key — type 'api' to update it.")
            else:
                self.status_changed.emit(f"AI error: {msg[:140]}")

    def _handle_audio_wav(self, wav_bytes: bytes) -> None:
        if not self._reload_client():
            return
        try:
            part = genai_types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav")
            resp = self._client.models.generate_content(
                model=_MODEL,
                contents=[
                    "Listen carefully to this short voice clip. "
                    "If there is no clear human speech, reply ONLY with: [SILENCE]\n"
                    "Otherwise respond in this exact two-line format:\n"
                    "HEARD: <exact words the user said>\n"
                    "REPLY: <your brief natural assistant reply>",
                    part,
                ],
                config=genai_types.GenerateContentConfig(
                    system_instruction=self._system_instruction(),
                    temperature=0.5,
                ),
            )
            raw = (getattr(resp, "text", "") or "").strip()
            if not raw or "[SILENCE]" in raw.upper():
                return

            heard = ""
            reply = ""
            for line in raw.splitlines():
                up = line.upper()
                if up.startswith("HEARD:"):
                    heard = line.split(":", 1)[1].strip()
                elif up.startswith("REPLY:"):
                    reply = line.split(":", 1)[1].strip()

            if heard:
                self.transcript_ready.emit(heard)
                low = heard.lower()
                if any(k in low for k in ("switch to spidervis", "spidervis", "spider mode")):
                    self.command_detected.emit("spider_on")
                    return
                if any(k in low for k in ("switch to ultravis", "normal mode", "ultravis mode")):
                    self.command_detected.emit("spider_off")
                    return
                if "standby" in low:
                    self.command_detected.emit("standby")
                    return
                if "resume" in low or "wake up" in low:
                    self.command_detected.emit("resume")
                    return
            if reply:
                self.reply_ready.emit(reply)
                self._speak_async(reply)
        except Exception as e:
            self.status_changed.emit(f"Voice processing error: {str(e)[:120]}")

    # ── Windows TTS via built-in SAPI (non-blocking, zero extra installs) ────
    def _speak_async(self, text: str) -> None:
        if os.name != "nt":
            return
        safe = text.replace("'", " ").replace('"', " ")[:400]

        def _run():
            if not self._speaking_lock.acquire(blocking=False):
                return
            self.speaking_changed.emit(True)
            try:
                cmd = (
                    "Add-Type -AssemblyName System.Speech; "
                    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                    "$s.Rate = 1; "
                    f"$s.Speak('{safe}')"
                )
                subprocess.run(
                    ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", cmd],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=20,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except Exception:
                pass
            finally:
                self._speaking_lock.release()
                self.speaking_changed.emit(False)

        threading.Thread(target=_run, daemon=True).start()

    # ── Real-time microphone listener loop (sounddevice + simple VAD) ────────
    def _mic_loop(self) -> None:
        if sd is None or np is None:
            self.status_changed.emit("Microphone listener unavailable (install sounddevice & numpy).")
            return

        threshold = 0.018
        silence_chunks_needed = 9   # ~0.9s silence ends utterance
        min_speech_chunks = 4       # ignore tiny clicks < 0.4s
        max_speech_chunks = 80      # cap at 8s per utterance

        speech_buf: list = []
        silence_count = 0
        recording = False

        while self._running:
            if not self._mic_enabled or self._standby:
                speech_buf.clear()
                recording = False
                silence_count = 0
                self.audio_level.emit(0.0)
                time.sleep(0.15)
                continue

            try:
                with sd.InputStream(
                    samplerate=_SAMPLE_RATE,
                    channels=1,
                    dtype="int16",
                    blocksize=_CHUNK_SAMPLES,
                ) as stream:
                    while self._running and self._mic_enabled and not self._standby:
                        data, _overflow = stream.read(_CHUNK_SAMPLES)
                        if data is None or len(data) == 0:
                            continue
                        f = data.astype(np.float32) / 32768.0
                        rms = float(np.sqrt(np.mean(f * f)))
                        self.audio_level.emit(min(1.0, rms * 14.0))

                        if rms > threshold:
                            if not recording:
                                recording = True
                                speech_buf = []
                            speech_buf.append(data.copy())
                            silence_count = 0
                            if len(speech_buf) >= max_speech_chunks:
                                self._dispatch_buffer(speech_buf)
                                speech_buf = []
                                recording = False
                        elif recording:
                            speech_buf.append(data.copy())
                            silence_count += 1
                            if silence_count >= silence_chunks_needed:
                                if len(speech_buf) >= min_speech_chunks:
                                    self._dispatch_buffer(speech_buf)
                                speech_buf = []
                                recording = False
                                silence_count = 0
            except Exception as e:
                self.status_changed.emit(f"Mic stream paused: {str(e)[:100]}")
                time.sleep(1.2)

    def _dispatch_buffer(self, chunks: list) -> None:
        try:
            pcm = np.concatenate(chunks, axis=0)
            bio = io.BytesIO()
            with wave.open(bio, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(_SAMPLE_RATE)
                wf.writeframes(pcm.tobytes())
            wav_bytes = bio.getvalue()
            threading.Thread(target=self._handle_audio_wav, args=(wav_bytes,), daemon=True).start()
        except Exception:
            pass
