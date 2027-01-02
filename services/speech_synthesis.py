# services/speech_synthesis.py
"""
Unified Text-to-Speech Facade.
Supports:
1. Optional local Piper TTS (`PIPER_BIN_PATH` + `PIPER_VOICE_MODEL`) - free, offline
2. Microsoft Edge TTS (`edge_tts` neural voices) - free, multilingual EN/TE/HI
3. Browser SpeechSynthesis API fallback
"""

import os
import shutil
import subprocess
import tempfile
from typing import Any, Dict, Optional, Tuple

from utils.speech_services import (
    read_env_secret,
    synthesize_speech_edge_tts,
    synthesize_speech_elevenlabs,
)


def is_piper_configured() -> bool:
    bin_path = read_env_secret("PIPER_BIN_PATH") or shutil.which("piper") or ""
    model_path = read_env_secret("PIPER_VOICE_MODEL")
    return bool(bin_path and model_path and os.path.exists(model_path))


def _synthesize_piper(text: str) -> Optional[bytes]:
    if not is_piper_configured() or not text.strip():
        return None
    bin_path = read_env_secret("PIPER_BIN_PATH") or shutil.which("piper")
    model_path = read_env_secret("PIPER_VOICE_MODEL")
    tmp_wav = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            tmp_wav = tf.name
        proc = subprocess.run(
            [bin_path, "--model", model_path, "--output_file", tmp_wav],
            input=text[:500].encode("utf-8"),
            capture_output=True,
            timeout=10,
            check=False,
        )
        if proc.returncode == 0 and tmp_wav and os.path.exists(tmp_wav):
            with open(tmp_wav, "rb") as f:
                data = f.read()
            if len(data) > 64:
                return data
    except Exception:
        return None
    finally:
        if tmp_wav and os.path.exists(tmp_wav):
            try:
                os.remove(tmp_wav)
            except OSError:
                pass
    return None


def synthesize_speech(text: str, language: str = "en-IN", prefer_local: bool = False) -> Tuple[Optional[bytes], Dict[str, Any]]:
    """Returns `(audio_bytes, meta)` trying Piper (if prefer_local), ElevenLabs, Edge TTS, then browser fallback."""
    if prefer_local or read_env_secret("PREFER_LOCAL_TTS", "0") == "1":
        wav_bytes = _synthesize_piper(text)
        if wav_bytes:
            return wav_bytes, {"provider": "piper_local", "mime_type": "audio/wav"}

    el_bytes, el_meta = synthesize_speech_elevenlabs(text, language=language)
    if el_bytes:
        out_el = dict(el_meta or {})
        out_el.setdefault("mime_type", "audio/mpeg")
        return el_bytes, out_el

    mp3_bytes, meta = synthesize_speech_edge_tts(text, language=language)
    if mp3_bytes:
        out_meta = dict(meta or {})
        out_meta.setdefault("mime_type", "audio/mpeg")
        return mp3_bytes, out_meta

    wav_bytes = _synthesize_piper(text)
    if wav_bytes:
        return wav_bytes, {"provider": "piper_local", "mime_type": "audio/wav"}

    return None, meta
