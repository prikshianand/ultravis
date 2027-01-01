import json
import sys
from pathlib import Path

def get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent

BASE_DIR    = get_base_dir()
CONFIG_DIR  = BASE_DIR / "config"
CONFIG_FILE = CONFIG_DIR / "api_keys.json"

def ensure_config_dir() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)

def config_exists() -> bool:
    return CONFIG_FILE.exists()

def save_api_keys(gemini_api_key: str) -> None:
    ensure_config_dir()

    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}

    data["gemini_api_key"] = gemini_api_key.strip()

    CONFIG_FILE.write_text(
        json.dumps(data, indent=2),
        encoding="utf-8"
    )

def load_api_keys() -> dict:
    if not CONFIG_FILE.exists():
        return {}
    try:
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"❌ Failed to load api_keys.json: {e}")
        return {}

def get_gemini_key() -> str | None:
    return load_api_keys().get("gemini_api_key")

def is_configured() -> bool:
    key = get_gemini_key()
    return bool(key and len(key) > 15)


def get_assistant_name() -> str:
    """Return the configured assistant name, or 'ULTRAVIS' if not set."""
    return load_api_keys().get("assistant_name", "ULTRAVIS") or "ULTRAVIS"


def get_user_name() -> str:
    """Return the configured user name for addressing."""
    return load_api_keys().get("user_name", "")


def save_assistant_config(assistant_name: str, user_name: str) -> None:
    """Persist assistant name and user name to config."""
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data["assistant_name"] = assistant_name.strip() or "ULTRAVIS"
    data["user_name"] = user_name.strip()
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


# ── Assistant voice ──────────────────────────────────────────────────────────
# Gemini Live prebuilt voices. Names are proper nouns — identical in every
# language, so this list is safe to show verbatim in any locale.
AVAILABLE_VOICES = ["Charon", "Puck", "Kore", "Fenrir", "Aoede"]
DEFAULT_VOICE    = "Charon"


def get_voice() -> str:
    """Return the configured Live voice, falling back to the default if unset
    or if the stored value is not a voice we recognise."""
    v = load_api_keys().get("voice_name", DEFAULT_VOICE) or DEFAULT_VOICE
    return v if v in AVAILABLE_VOICES else DEFAULT_VOICE


def save_voice(voice_name: str) -> None:
    """Persist the chosen Live voice. Unknown names collapse to the default so a
    bad value can never reach the API and break the session."""
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    v = (voice_name or "").strip()
    data["voice_name"] = v if v in AVAILABLE_VOICES else DEFAULT_VOICE
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


AVAILABLE_ENGINES = ["gemini_live", "elevenlabs", "fish_audio"]


def get_tts_engine() -> str:
    eng = load_api_keys().get("tts_engine", "gemini_live") or "gemini_live"
    return eng if eng in AVAILABLE_ENGINES else "gemini_live"


def save_tts_engine(engine_name: str) -> None:
    ensure_config_dir()
    data = load_api_keys()
    data["tts_engine"] = engine_name.strip()
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_elevenlabs_config() -> dict:
    cfg = load_api_keys()
    return {
        "api_key": cfg.get("elevenlabs_api_key", ""),
        "voice_id": cfg.get("elevenlabs_voice_id", "") or cfg.get("tts_voice", "pNInz6obpgDQGcFmaJgB"),
    }


def save_elevenlabs_config(api_key: str, voice_id: str) -> None:
    ensure_config_dir()
    data = load_api_keys()
    data["elevenlabs_api_key"] = api_key.strip()
    data["elevenlabs_voice_id"] = voice_id.strip()
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_fish_audio_config() -> dict:
    cfg = load_api_keys()
    return {
        "api_key": cfg.get("fish_audio_api_key", ""),
        "voice_id": cfg.get("fish_voice_id", ""),
    }


def save_fish_audio_config(api_key: str, voice_id: str) -> None:
    ensure_config_dir()
    data = load_api_keys()
    data["fish_audio_api_key"] = api_key.strip()
    data["fish_voice_id"] = voice_id.strip()
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_wake_word_enabled() -> bool:
    """Whether local wake-word gating is on (assistant sleeps until 'Hey Jarvis')."""
    return load_api_keys().get("wake_word_enabled", False)


def save_wake_word_enabled(enabled: bool) -> None:
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data["wake_word_enabled"] = bool(enabled)
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_push_to_talk_enabled() -> bool:
    """Hold-a-key-to-speak. When on, the mic is closed unless the chord is held."""
    return load_api_keys().get("push_to_talk_enabled", False)


def save_push_to_talk_enabled(enabled: bool) -> None:
    _save_flag("push_to_talk_enabled", enabled)


HUD_STYLES = ("face", "core")


def get_hud_style() -> str:
    """Which centrepiece the HUD draws: the reactor core or the animated head.

    Defaults to 'core' for the ULTRAVIS radial telemetry HUD; users can switch
    between 'core' and 'face' from the settings drawer or gestures.
    """
    v = str(load_api_keys().get("hud_style", "core")).strip().lower()
    return v if v in HUD_STYLES else "core"


def save_hud_style(style: str) -> None:
    s = str(style or "").strip().lower()
    _save_flag("hud_style", s if s in HUD_STYLES else "core")


# ── Live-session tuning ──────────────────────────────────────────────────────
# Everything here is optional and has a working default, so an untouched
# config behaves exactly like a configured one. Each value is also a way out:
# if a future model dislikes one of these, set it back and nothing else changes.

def get_thinking_enabled() -> bool:
    """Whether the Live model may spend tokens thinking before it answers.

    Off by default. A voice assistant is judged on how fast it starts talking,
    and the reasoning that actually needs deliberation in this app is delegated
    to the planning tools, which run on a separate non-Live model.
    """
    return bool(load_api_keys().get("thinking_enabled", False))


def save_thinking_enabled(enabled: bool) -> None:
    _save_flag("thinking_enabled", enabled)


def get_turn_tuning() -> dict:
    """How eagerly the server decides you have stopped speaking.

    OFF by default, and that default was earned. Cutting turns shorter looks
    like a free speed win and is not: proactive audio has to judge whether an
    utterance was even addressed to the assistant, and a turn clipped early
    gives it less to judge, so it stays quiet — and the reply to your first
    sentence only arrives once your second one has given it enough context.
    That reads as the assistant being a turn behind, which is far worse than
    the fraction of a second the tuning saves.

    Turn it on with "turn_tuning": {"enabled": true} if your own microphone and
    speaking pace suit it. `silence_ms` is the one that is felt: the pause the
    server sits through before accepting your turn is over.
    """
    cfg = load_api_keys().get("turn_tuning")
    cfg = cfg if isinstance(cfg, dict) else {}

    def _int(key, default, lo, hi):
        try:
            return max(lo, min(hi, int(cfg.get(key, default))))
        except (TypeError, ValueError):
            return default

    return {
        "enabled":    bool(cfg.get("enabled", True)),
        "silence_ms": _int("silence_ms", 350, 200, 3000),
        "prefix_ms":  _int("prefix_ms", 120, 0, 1000),
        # "high" = quickest to decide speech has started and ended.
        "end_sensitivity":   str(cfg.get("end_sensitivity", "high")).lower(),
        "start_sensitivity": str(cfg.get("start_sensitivity", "high")).lower(),
    }


def save_turn_tuning(values: dict) -> None:
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    cur = data.get("turn_tuning")
    cur = dict(cur) if isinstance(cur, dict) else {}
    cur.update(values or {})
    data["turn_tuning"] = cur
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_proactive_audio_enabled() -> bool:
    """Whether the model gets to decide an utterance was not aimed at it and
    stay quiet.

    On by default — it is what stops the assistant answering the room. But it
    is also the first thing to switch off if replies ever seem to arrive a turn
    late: what looks like lag is usually the model having judged your previous
    sentence as not addressed to it, and only changing its mind once the next
    one arrives.
    """
    return bool(load_api_keys().get("proactive_audio", False))


def save_proactive_audio_enabled(enabled: bool) -> None:
    _save_flag("proactive_audio", enabled)


MEDIA_RESOLUTIONS = ("default", "low", "medium", "high")


def get_media_resolution() -> str:
    """How finely the model tokenises the screenshots and camera frames it is
    sent. 'medium' keeps on-screen text readable at a fraction of the tokens a
    full-resolution frame costs; 'low' is cheaper still but starts losing small
    text, which is most of what screen captures are for."""
    v = str(load_api_keys().get("media_resolution", "medium")).strip().lower()
    return v if v in MEDIA_RESOLUTIONS else "medium"


def save_media_resolution(value: str) -> None:
    v = str(value or "").strip().lower()
    _save_flag("media_resolution", v if v in MEDIA_RESOLUTIONS else "medium")


def _save_flag(key: str, value) -> None:
    """Read-modify-write one key without disturbing the rest of the config."""
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data[key] = bool(value) if isinstance(value, bool) else value
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_brief_enabled() -> bool:
    return load_api_keys().get("morning_brief_enabled", True)


def save_brief_enabled(enabled: bool) -> None:
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data["morning_brief_enabled"] = enabled
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


# ── Audio devices ────────────────────────────────────────────────────────────
# Stored as device NAMES, not sounddevice indices. Indices shift every time a
# USB device is plugged in or removed, so a saved index silently starts pointing
# at a different microphone. The empty string means "system default", which is
# both the factory setting and what an unresolvable saved device falls back to —
# so unplugging a headset degrades to the built-in speakers instead of crashing.

def _patch_config(**fields) -> None:
    """Read-modify-write one or more keys in api_keys.json.

    Every setter in this file open-coded this. Collapsing it here means a new
    setting is one line, and there is one place where a corrupt config file is
    handled instead of nine."""
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data.update(fields)
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_input_device() -> str:
    """Microphone device name, or '' for the system default."""
    return (load_api_keys().get("input_device", "") or "").strip()


def save_input_device(name: str) -> None:
    _patch_config(input_device=(name or "").strip())


def get_output_device() -> str:
    """Speaker device name, or '' for the system default."""
    return (load_api_keys().get("output_device", "") or "").strip()


def save_output_device(name: str) -> None:
    _patch_config(output_device=(name or "").strip())


def get_plugin_enabled(plugin_name: str) -> bool:
    """Plugins are enabled by default the moment they're discovered (opt-out model)."""
    return load_api_keys().get("plugins_enabled", {}).get(plugin_name, True)


# ── Per-plugin settings ("tokens" / connection details) ───────────────────────
# Generic store so a plugin can declare its own config fields (PLUGIN_SETTINGS)
# and the settings UI renders + persists them WITHOUT any core edit — keeping the
# drop-in model intact. Values live under plugin_config[<namespace>][<key>].
# A namespace defaults to the plugin name, but a suite of plugins (e.g. the
# several printer plugins) can share ONE namespace.
def get_plugin_config(namespace: str) -> dict:
    """All stored values for a namespace (empty dict if none set yet)."""
    cfg = load_api_keys().get("plugin_config")
    val = cfg.get(namespace) if isinstance(cfg, dict) else None
    return dict(val) if isinstance(val, dict) else {}


def get_plugin_setting(namespace: str, key: str, default=None):
    """A single value from a namespace, or `default` if unset."""
    return get_plugin_config(namespace).get(key, default)


def save_plugin_config(namespace: str, values: dict) -> None:
    """Merge `values` into a namespace's stored config (read-modify-write, like
    every other helper here). Only the provided keys are touched."""
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    pc = data.get("plugin_config")
    if not isinstance(pc, dict):
        pc = {}
    cur = pc.get(namespace)
    if not isinstance(cur, dict):
        cur = {}
    cur.update(values)
    pc[namespace] = cur
    data["plugin_config"] = pc
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def save_plugin_enabled(plugin_name: str, enabled: bool) -> None:
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    plugins_cfg = data.get("plugins_enabled")
    if not isinstance(plugins_cfg, dict):
        plugins_cfg = {}
    plugins_cfg[plugin_name] = enabled
    data["plugins_enabled"] = plugins_cfg
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_hud_style() -> str:
    """Return HUD visual style ('core' or 'face'). Defaults to 'core'."""
    v = str(load_api_keys().get("hud_style", "core")).strip().lower()
    return v if v in HUD_STYLES else "core"


def save_hud_style(style: str) -> None:
    """Persist the selected HUD visual style ('core' or 'face')."""
    s = str(style or "").strip().lower()
    _patch_config(hud_style=s if s in HUD_STYLES else "core")


# ── Mark LV: Speaker verification (voice-only recognition) ────────────────────
def get_voice_verify_enabled() -> bool:
    """Return True if incoming mic audio should be gated to the enrolled voice."""
    return bool(load_api_keys().get("voice_verify_enabled", False))


def save_voice_verify_enabled(enabled: bool) -> None:
    _patch_config(voice_verify_enabled=bool(enabled))


def get_owner_lock_enabled() -> bool:
    """When True (default), only the enrolled owner's voice is accepted.
    When False, Ultravis accepts and responds to other people's voices too."""
    return bool(load_api_keys().get("owner_lock_enabled", True))


def save_owner_lock_enabled(enabled: bool) -> None:
    _patch_config(owner_lock_enabled=bool(enabled))


def get_voice_verify_threshold() -> float:
    """Cosine similarity threshold in [0.0, 1.0] for speaker verification."""
    try:
        v = float(load_api_keys().get("voice_verify_threshold", 0.70))
        return max(0.30, min(0.95, v))
    except Exception:
        return 0.70


def save_voice_verify_threshold(threshold: float) -> None:
    t = max(0.30, min(0.95, float(threshold)))
    _patch_config(voice_verify_threshold=round(t, 3))


# ── Mark LV: Voice barge-in (interrupt while speaking) ────────────────────────
def get_voice_barge_in_enabled() -> bool:
    """Return True if speaking over the assistant should interrupt playback."""
    return bool(load_api_keys().get("voice_barge_in_enabled", True))


def save_voice_barge_in_enabled(enabled: bool) -> None:
    _patch_config(voice_barge_in_enabled=bool(enabled))


# ── App-only Brightness Level (25..125%, default 100%) ────────────────────────
def get_app_brightness() -> int:
    """Return the saved in-app brightness level (25..125%)."""
    try:
        v = int(load_api_keys().get("app_brightness", 100))
        return max(25, min(125, v))
    except Exception:
        return 100


def save_app_brightness(level: int) -> None:
    """Persist the in-app brightness level (25..125%)."""
    lvl = max(25, min(125, int(level)))
    _patch_config(app_brightness=lvl)


# ── Gemini Model Selection ────────────────────────────────────────────────────
GEMINI_MODELS = [
    ("gemini-2.5-flash", "Gemini 2.5 Flash — Fast multimodal"),
    ("gemini-2.5-flash-lite", "Gemini 2.5 Flash-Lite — Ultra fast & light"),
    ("gemini-2.5-pro", "Gemini 2.5 Pro — Best reasoning"),
    ("gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite — Default fast"),
    ("gemini-3.5-flash", "Gemini 3.5 Flash — Balanced"),
    ("gemini-3.1-flash-lite", "Gemini 3.1 Flash-Lite — Fast lightweight"),
    ("gemini-3.1-flash-live-preview", "Gemini 3.1 Flash Live — Real-time voice"),
    ("gemini-3.6-flash", "Gemini 3.6 Flash — Preview"),
    ("gemini-3-flash-preview", "Gemini 3 Flash Preview"),
    ("gemini-flash-latest", "Gemini Flash Latest (Auto)"),
    ("gemini-flash-lite-latest", "Gemini Flash-Lite Latest (Auto)"),
]
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
DEFAULT_GEMINI_LIVE_MODEL = "models/gemini-3.1-flash-live-preview"


def get_gemini_model() -> str:
    """Return the user's preferred Gemini model ID."""
    v = str(load_api_keys().get("gemini_model", "") or "").strip()
    return v or DEFAULT_GEMINI_MODEL


def save_gemini_model(model_id: str) -> None:
    """Persist the user's preferred Gemini model ID."""
    m = str(model_id or "").strip().removeprefix("models/")
    _patch_config(gemini_model=m or DEFAULT_GEMINI_MODEL)


def get_gemini_live_model() -> str:
    """Return the user's preferred Gemini Live voice model ID."""
    v = str(load_api_keys().get("gemini_live_model", "") or "").strip()
    if not v:
        return DEFAULT_GEMINI_LIVE_MODEL
    return v if v.startswith("models/") else f"models/{v}"


def save_gemini_live_model(model_id: str) -> None:
    """Persist the user's preferred Gemini Live voice model ID."""
    m = str(model_id or "").strip()
    if m and not m.startswith("models/"):
        m = f"models/{m}"
    _patch_config(gemini_live_model=m or DEFAULT_GEMINI_LIVE_MODEL)