# services/ollama_service.py
"""
Free Local AI Service via Ollama (Qwen 2.5 / Qwen 3 / lightweight CPU models).
Official URL: https://ollama.com/
- No paid API key required.
- Detects whether local Ollama daemon is running (`OLLAMA_BASE_URL`, default http://127.0.0.1:11434)
  without blocking startup or failing when Ollama is offline.
"""

import json
import time
import urllib.request
from typing import Any, Dict, List, Optional

from utils.speech_services import read_env_secret


_OLLAMA_PROBE_CACHE: Dict[str, Any] = {"checked_at": 0.0, "available": False, "models": []}
_PROBE_TTL_SEC = 20.0


def get_ollama_base_url() -> str:
    return (read_env_secret("OLLAMA_BASE_URL", "http://127.0.0.1:11434") or "http://127.0.0.1:11434").rstrip("/")


def get_preferred_ollama_model() -> str:
    return read_env_secret("OLLAMA_MODEL", "qwen2.5:3b") or "qwen2.5:3b"


def probe_ollama_status(timeout_sec: float = 0.8) -> Dict[str, Any]:
    """Quick non-blocking probe of local Ollama server & installed models."""
    now = time.time()
    if (now - _OLLAMA_PROBE_CACHE["checked_at"]) < _PROBE_TTL_SEC:
        return dict(_OLLAMA_PROBE_CACHE)

    base = get_ollama_base_url()
    try:
        req = urllib.request.Request(f"{base}/api/tags", method="GET")
        data = json.loads(urllib.request.urlopen(req, timeout=timeout_sec).read().decode("utf-8"))
        models = [m.get("name") for m in (data.get("models") or []) if m.get("name")]
        status = {"checked_at": now, "available": True, "models": models, "base_url": base}
    except Exception:
        status = {"checked_at": now, "available": False, "models": [], "base_url": base}

    _OLLAMA_PROBE_CACHE.update(status)
    return dict(status)


def ollama_chat_json(
    prompt: str,
    system_instruction: str,
    model: Optional[str] = None,
    timeout_sec: float = 18.0,
) -> Optional[Dict[str, Any]]:
    """Queries local Ollama `/api/chat` requesting structured JSON output."""
    if read_env_secret("OLLAMA_ENABLED", "1") == "0":
        return None
    status = probe_ollama_status()
    if not status.get("available"):
        return None

    installed: List[str] = status.get("models") or []
    chosen_model = model or get_preferred_ollama_model()
    if installed and chosen_model not in installed:
        # Pick lightest matching Qwen or first installed local model
        qwen = next((m for m in installed if "qwen" in m.lower()), None)
        chosen_model = qwen or installed[0]

    payload = {
        "model": chosen_model,
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.1, "num_predict": 400},
        "messages": [
            {"role": "system", "content": system_instruction},
            {"role": "user", "content": prompt},
        ],
    }
    try:
        req = urllib.request.Request(
            f"{get_ollama_base_url()}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        resp = json.loads(urllib.request.urlopen(req, timeout=timeout_sec).read().decode("utf-8"))
        content = ((resp.get("message") or {}).get("content") or "").strip()
        if not content:
            return None
        parsed = json.loads(content)
        if isinstance(parsed, dict):
            parsed["_ollama_model"] = chosen_model
            return parsed
    except Exception:
        return None
    return None
