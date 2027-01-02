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
import json
import os
import re
import urllib.request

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
    ollama_status = {"available": False, "models": []}
    try:
        from services.ollama_service import probe_ollama_status
        ollama_status = probe_ollama_status(timeout_sec=0.4)
    except Exception:
        pass
    fw_avail = False
    try:
        from services.speech_recognition import is_faster_whisper_ready
        fw_avail = is_faster_whisper_ready()
    except Exception:
        pass
    piper_avail = False
    try:
        from services.speech_synthesis import is_piper_configured
        piper_avail = is_piper_configured()
    except Exception:
        pass
    pw_avail = False
    try:
        from automation.browser_controller import BrowserAutomationController
        pw_avail = BrowserAutomationController.is_runtime_available()
    except Exception:
        pass

    return {
        "groq_stt_configured": bool(read_env_secret("GROQ_API_KEY") and Groq is not None),
        "groq_whisper_model": read_env_secret("GROQ_WHISPER_MODEL", "whisper-large-v3-turbo"),
        "gemini_configured": bool(read_env_secret("GEMINI_API_KEY")),
        "gemini_model": read_env_secret("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        "elevenlabs_tts_configured": bool(read_env_secret("ELEVENLABS_API_KEY")),
        "elevenlabs_model": read_env_secret("ELEVENLABS_MODEL_ID", "eleven_multilingual_v2"),
        "edge_tts_available": bool(edge_tts is not None and read_env_secret("EDGE_TTS_ENABLED", "1") != "0"),
        "browser_fallback_available": True,
        "ollama_available": bool(ollama_status.get("available")),
        "ollama_models": ollama_status.get("models") or [],
        "faster_whisper_available": fw_avail,
        "piper_tts_available": piper_avail,
        "playwright_available": pw_avail,
    }


def _whisper_lang_hint(lang_code):
    low = str(lang_code or "").strip().lower()
    if low in ("", "auto", "detect"):
        return None
    if low.startswith("te"):
        return "te"
    if low.startswith("hi"):
        return "hi"
    if low.startswith("en"):
        return "en"
    return None


def _normalize_whisper_detected_lang(raw_lang, fallback_lang="en-IN"):
    low = str(raw_lang or "").strip().lower()
    if low in ("te", "telugu"):
        return "te-IN"
    if low in ("hi", "hindi"):
        return "hi-IN"
    if low in ("en", "english"):
        return "en-IN"
    return fallback_lang


_WHISPER_HALLUCINATION_EXACT = {
    "thank you", "thank you.", "thanks for watching", "thanks for watching.",
    "you", "bye", "bye.", ".", "...", "mbc", "subscribe",
}


def transcribe_audio_groq(audio_bytes, filename="speech.webm", language="en-IN", stt_client=None):
    """
    Transcribes recorded microphone audio using Groq Whisper when configured.
    - Supports English (including Indian English accents), Telugu, Hindi, or auto-detection.
    - Filters Whisper silence hallucinations via `verbose_json` segments & no_speech_prob.
    - Returns `transcript`, `detected_language`, and explicit `fallback` hint on error/silence.
    """
    if not audio_bytes or len(audio_bytes) < 128:
        return {
            "success": False,
            "fallback": "browser_speech",
            "error": "No speech audio captured — speak clearly into the mic or type below.",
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
        client = stt_client or Groq(api_key=api_key, timeout=20.0)
        buf = io.BytesIO(audio_bytes)
        buf.name = filename or "speech.webm"
        ext = os.path.splitext(buf.name)[1].lower()
        mime_map = {
            ".webm": "audio/webm",
            ".m4a": "audio/mp4",
            ".mp4": "audio/mp4",
            ".ogg": "audio/ogg",
            ".wav": "audio/wav",
            ".mp3": "audio/mpeg",
        }
        mime_type = mime_map.get(ext, "audio/webm")
        kwargs = {
            "file": (buf.name, buf.getvalue(), mime_type),
            "model": model,
            "response_format": "verbose_json",
            "temperature": 0.0,
            "prompt": (
                "TripTics AI travel assistant conversation in Indian English, Telugu, and Hindi. "
                "Common words: Trip Tics, Goa, Visakhapatnam, Vizag, Rajahmundry, Araku, Hyderabad, Bengaluru, Tirupati, "
                "rupees, budget, three days, four friends, travellers, affordable hotels, restaurants, trip diary, "
                "add expense for food, how much money have I spent so far, tell me about this website."
            ),
        }
        if hint:
            kwargs["language"] = hint
        resp = client.audio.transcriptions.create(**kwargs)
        text = (getattr(resp, "text", None) or (resp.get("text") if isinstance(resp, dict) else "") or "").strip()
        resp_lang = getattr(resp, "language", None) or (resp.get("language") if isinstance(resp, dict) else None)
        segments = getattr(resp, "segments", None) or (resp.get("segments") if isinstance(resp, dict) else None) or []

        # Reject obvious silence hallucinations when Groq reports high no_speech_prob on short generic phrases
        if text:
            low_t = text.strip().lower()
            if low_t in _WHISPER_HALLUCINATION_EXACT or low_t.startswith("www."):
                return {
                    "success": False,
                    "fallback": "browser_speech",
                    "error": "Only silence or background noise was heard — please tap Mic and speak clearly, or type below.",
                }
            if segments and all(float((s.get("no_speech_prob") if isinstance(s, dict) else getattr(s, "no_speech_prob", 0.0)) or 0.0) > 0.85 for s in segments):
                return {
                    "success": False,
                    "fallback": "browser_speech",
                    "error": "Background noise detected instead of clear speech — please speak closer to the mic or type below.",
                }

        if not text:
            return {
                "success": False,
                "fallback": "browser_speech",
                "error": "Could not hear clear speech — tap Mic and try again or type below.",
            }
        detected_lang = _normalize_whisper_detected_lang(resp_lang, fallback_lang=language or "en-IN")
        return {
            "success": True,
            "provider": "groq_whisper",
            "model": model,
            "transcript": text,
            "detected_language": detected_lang,
            "confidence": 0.94,
        }
    except Exception as exc:
        print(f"[Groq STT fallback] {type(exc).__name__} (file={filename}, bytes={len(audio_bytes)})")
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


def synthesize_speech_elevenlabs(text, language="en-IN", timeout_sec=8.0, api_opener=None):
    """
    Synthesizes realistic multilingual voice audio via ElevenLabs REST API when
    ELEVENLABS_API_KEY is set in `.env`. Automatically falls back cleanly on errors/timeouts.
    Never exposes or logs the API key.
    """
    clean = re.sub(r"\s+", " ", str(text or "").strip())
    if not clean:
        return None, {"fallback": "edge_tts", "error": "Empty text."}
    if read_env_secret("ELEVENLABS_ENABLED", "1") == "0":
        return None, {"fallback": "edge_tts", "error": "ElevenLabs TTS disabled."}
    api_key = read_env_secret("ELEVENLABS_API_KEY")
    if not api_key:
        return None, {"fallback": "edge_tts", "error": "ELEVENLABS_API_KEY not configured."}

    voice_id = read_env_secret("ELEVENLABS_VOICE_ID", "EXAVITQu4vr4xnSDxMaL") or "EXAVITQu4vr4xnSDxMaL"
    model_id = read_env_secret("ELEVENLABS_MODEL_ID", "eleven_multilingual_v2") or "eleven_multilingual_v2"
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
    payload = {
        "text": clean[:600],
        "model_id": model_id,
        "voice_settings": {
            "stability": 0.5,
            "similarity_boost": 0.75,
        },
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "xi-api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
        },
        method="POST",
    )
    opener = api_opener or urllib.request.urlopen
    try:
        with opener(req, timeout=timeout_sec) as resp:
            audio = resp.read()
        if audio and len(audio) > 64:
            return audio, {
                "provider": "elevenlabs",
                "voice": voice_id,
                "model": model_id,
                "language": str(language or "en-IN"),
                "mime_type": "audio/mpeg",
            }
    except Exception as exc:
        print(f"[ElevenLabs TTS fallback] {type(exc).__name__}")
    return None, {"fallback": "edge_tts", "error": "ElevenLabs TTS unavailable; falling back to Edge Neural TTS."}
