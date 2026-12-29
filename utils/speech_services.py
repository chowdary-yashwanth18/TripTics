# ============================================================
# utils/speech_services.py  -  Groq Whisper STT & Edge TTS
# ============================================================
"""
Secure, timeout-safe Speech-to-Text (Groq Whisper) and Text-to-Speech (Edge TTS)
integrations with transparent fallback signaling when API credentials or network
connectivity are unavailable.
- Never exposes API keys in return payloads or frontend code.
- Defaults cleanly to browser Web Speech Recognition / SpeechSynthesis fallback.
"""

import asyncio
import concurrent.futures
import io
import os
import re

try:
    from groq import Groq
except ImportError:
    Groq = None

try:
    import edge_tts
except ImportError:
    edge_tts = None


_EDGE_VOICES = {
    "en-IN": "en-IN-NeerjaNeural",
    "te-IN": "te-IN-ShrutiNeural",
    "hi-IN": "hi-IN-SwaraNeural",
    "tenglish": "en-IN-NeerjaNeural",
}


def read_env_secret(name, default=""):
    """Reads config/secrets from process env first, then local TripTics/.env."""
    val = os.environ.get(name, "").strip()
    if val:
        return val
    app_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for env_path in (
        os.path.join(app_root, ".env"),
        os.path.join(os.path.dirname(app_root), ".env"),
    ):
        if os.path.exists(env_path):
            try:
                with open(env_path, "r", encoding="utf-8") as f:
                    for line in f:
                        s = line.strip()
                        if not s or s.startswith("#") or "=" not in s:
                            continue
                        k, v = s.split("=", 1)
                        if k.strip() == name:
                            return v.strip().strip('"').strip("'")
            except Exception:
                pass
    return default


def get_speech_and_ai_capabilities():
    """Returns safe non-secret readiness flags for frontend UI state."""
    return {
        "groq_stt_configured": bool(read_env_secret("GROQ_API_KEY") and Groq is not None),
        "groq_whisper_model": read_env_secret("GROQ_WHISPER_MODEL", "whisper-large-v3-turbo"),
        "gemini_configured": bool(read_env_secret("GEMINI_API_KEY")),
        "gemini_model": read_env_secret("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        "edge_tts_available": bool(edge_tts is not None and read_env_secret("EDGE_TTS_ENABLED", "1") != "0"),
        "browser_fallback_available": True,
    }


def _whisper_lang_hint(lang_code):
    low = str(lang_code or "").strip().lower()
    if low.startswith("te"):
        return "te"
    if low.startswith("hi"):
        return "hi"
    if low.startswith("en"):
        return "en"
    return None


def transcribe_audio_groq(audio_bytes, filename="speech.webm", language="en-IN", stt_client=None):
    """
    Transcribes recorded microphone audio using Groq Whisper when configured.
    Returns a clean dict with explicit `fallback` hint on missing key or error.
    """
    if not audio_bytes or len(audio_bytes) < 64:
        return {
            "success": False,
            "fallback": "browser_speech",
            "error": "No speech audio captured.",
        }

    api_key = read_env_secret("GROQ_API_KEY")
    if not api_key and stt_client is None:
        return {
            "success": False,
            "fallback": "browser_speech",
            "error": "GROQ_API_KEY not configured; falling back to browser speech recognition.",
        }
    if Groq is None and stt_client is None:
        return {
            "success": False,
            "fallback": "browser_speech",
            "error": "groq package is unavailable; falling back to browser speech recognition.",
        }

    model = read_env_secret("GROQ_WHISPER_MODEL", "whisper-large-v3-turbo") or "whisper-large-v3-turbo"
    hint = _whisper_lang_hint(language)

    try:
        client = stt_client or Groq(api_key=api_key, timeout=12.0)
        buf = io.BytesIO(audio_bytes)
        buf.name = filename or "speech.webm"
        kwargs = {
            "file": (buf.name, buf.getvalue()),
            "model": model,
            "response_format": "verbose_json",
            "temperature": 0.0,
            "prompt": "TripTics travel planning in English, Telugu, Tenglish, and Hindi: Visakhapatnam, Vizag, Araku, Hyderabad, Goa, Rapido, Uber, Ola, budget rupees.",
        }
        if hint and hint != "en":
            kwargs["language"] = hint
        resp = client.audio.transcriptions.create(**kwargs)
        text = (getattr(resp, "text", None) or (resp.get("text") if isinstance(resp, dict) else "") or "").strip()
        if not text:
            return {
                "success": False,
                "fallback": "browser_speech",
                "error": "Groq Whisper returned an empty transcript.",
            }
        return {
            "success": True,
            "provider": "groq_whisper",
            "model": model,
            "transcript": text,
            "confidence": 0.94,
        }
    except Exception:
        return {
            "success": False,
            "fallback": "browser_speech",
            "error": "Groq Whisper transcription failed or timed out; falling back to browser speech recognition.",
        }


def _select_edge_voice(text, language="en-IN"):
    msg = str(text or "")
    if re.search(r"[\u0C00-\u0C7F]", msg):
        return _EDGE_VOICES["te-IN"]
    if re.search(r"[\u0900-\u097F]", msg):
        return _EDGE_VOICES["hi-IN"]
    lang = str(language or "en-IN")
    if lang == "te-IN" and not re.search(r"[\u0C00-\u0C7F]", msg):
        # Romanized Tenglish sounds much cleaner via Indian English neural voice than Telugu Unicode voice
        return _EDGE_VOICES["en-IN"]
    return _EDGE_VOICES.get(lang, _EDGE_VOICES["en-IN"])


async def _collect_edge_tts_bytes(clean_text, voice_name, rate="+0%", communicator_cls=None):
    cls = communicator_cls or edge_tts.Communicate
    comm = cls(clean_text, voice_name, rate=rate)
    chunks = []
    async for chunk in comm.stream():
        if isinstance(chunk, dict) and chunk.get("type") == "audio" and chunk.get("data"):
            chunks.append(chunk["data"])
    return b"".join(chunks)


def synthesize_speech_edge_tts(text, language="en-IN", timeout_sec=6.0, communicator_cls=None):
    """
    Synthesizes crisp MP3 audio via Microsoft Edge TTS with strict timeout & safe browser fallback.
    Returns (audio_bytes, meta_dict) — audio_bytes is None if unavailable/failed.
    """
    clean = re.sub(r"\s+", " ", str(text or "").strip())
    if not clean:
        return None, {"fallback": "browser_tts", "error": "Empty text."}
    if read_env_secret("EDGE_TTS_ENABLED", "1") == "0":
        return None, {"fallback": "browser_tts", "error": "Edge TTS disabled."}
    if edge_tts is None and communicator_cls is None:
        return None, {"fallback": "browser_tts", "error": "edge-tts package not installed."}

    voice = _select_edge_voice(clean, language)

    def _run_coro():
        return asyncio.run(_collect_edge_tts_bytes(clean[:600], voice, communicator_cls=communicator_cls))

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(_run_coro)
            audio = fut.result(timeout=timeout_sec)
        if audio and len(audio) > 64:
            return audio, {"provider": "edge-tts", "voice": voice, "mime_type": "audio/mpeg"}
    except Exception:
        pass
    return None, {"fallback": "browser_tts", "error": "Edge TTS unavailable or timed out; using browser SpeechSynthesis fallback."}
