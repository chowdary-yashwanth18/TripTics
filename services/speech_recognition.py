# services/speech_recognition.py
"""
Unified Speech-to-Text Facade.
Priority (configured cleanly without paid lock-in):
1. Optional local Faster-Whisper (free, offline CPU int8) if installed & enabled
2. Configured Groq Whisper (`GROQ_API_KEY`) via existing `utils/speech_services.py`
3. Browser Web Speech Recognition fallback
"""

import os
import tempfile
from typing import Any, Dict, Optional

from utils.speech_services import read_env_secret, transcribe_audio_groq

try:
    from faster_whisper import WhisperModel
    FASTER_WHISPER_INSTALLED = True
except ImportError:
    WhisperModel = None
    FASTER_WHISPER_INSTALLED = False

_FW_MODEL_INSTANCE: Any = None


def is_faster_whisper_ready() -> bool:
    return bool(FASTER_WHISPER_INSTALLED and read_env_secret("FASTER_WHISPER_ENABLED", "1") != "0")


def _transcribe_local_faster_whisper(audio_bytes: bytes, filename: str, language: str) -> Optional[Dict[str, Any]]:
    global _FW_MODEL_INSTANCE
    if not is_faster_whisper_ready() or not audio_bytes or len(audio_bytes) < 128:
        return None

    model_size = read_env_secret("FASTER_WHISPER_MODEL", "base") or "base"
    lang_hint = None
    low = str(language or "").lower()
    if low.startswith("te"):
        lang_hint = "te"
    elif low.startswith("hi"):
        lang_hint = "hi"
    elif low.startswith("en"):
        lang_hint = "en"

    ext = os.path.splitext(filename or "speech.webm")[1] or ".webm"
    tmp_path = None
    try:
        if _FW_MODEL_INSTANCE is None:
            _FW_MODEL_INSTANCE = WhisperModel(model_size, device="cpu", compute_type="int8")
        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tf:
            tf.write(audio_bytes)
            tmp_path = tf.name
        segments, info = _FW_MODEL_INSTANCE.transcribe(tmp_path, language=lang_hint, beam_size=1)
        text = " ".join((s.text or "").strip() for s in segments).strip()
        if not text:
            return None
        det = getattr(info, "language", None) or lang_hint or "en"
        det_norm = {"te": "te-IN", "hi": "hi-IN"}.get(det, "en-IN")
        return {
            "success": True,
            "provider": "faster_whisper_local",
            "model": model_size,
            "transcript": text,
            "detected_language": det_norm,
            "confidence": 0.90,
        }
    except Exception:
        return None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def transcribe_speech(
    audio_bytes: bytes,
    filename: str = "speech.webm",
    language: str = "en-IN",
    prefer_local: Optional[bool] = None,
    stt_client: Any = None,
) -> Dict[str, Any]:
    """Transcribes audio using Faster-Whisper (local/free) when preferred, Groq Whisper, or signals browser fallback."""
    use_local = (read_env_secret("PREFER_LOCAL_STT", "0") == "1") if prefer_local is None else bool(prefer_local)
    if use_local and stt_client is None:
        fw_res = _transcribe_local_faster_whisper(audio_bytes, filename, language)
        if fw_res and fw_res.get("success"):
            return fw_res

    groq_res = transcribe_audio_groq(audio_bytes, filename=filename, language=language, stt_client=stt_client)
    if groq_res.get("success"):
        return groq_res

    if not use_local and stt_client is None:
        fw_res = _transcribe_local_faster_whisper(audio_bytes, filename, language)
        if fw_res and fw_res.get("success"):
            return fw_res

    return groq_res
