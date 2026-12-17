"""DataChat v3 Konfiguration — Multi-Provider LLM Settings, Pfade, Limits und Sicherheit."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent

load_dotenv(BACKEND_DIR / ".env")
load_dotenv(PROJECT_ROOT / ".env", override=False)

# Persistenter Daten- & Session-Speicher
DATA_DIR = Path(
    os.environ.get("DATACHAT_DATA_DIR", str(BACKEND_DIR / "data" / "sessions"))
).resolve()
SETTINGS_FILE = DATA_DIR.parent / "settings.json"

# Default-Modelle (Stand 2026)
GEMINI_FAST_MODEL = os.environ.get("GEMINI_FAST_MODEL", "gemini-3.8-flash")
GEMINI_DEEP_MODEL = os.environ.get("GEMINI_DEEP_MODEL", "gemini-4-hydrogen")
GEMINI_FALLBACK_MODEL = os.environ.get("GEMINI_FALLBACK_MODEL", "gemini-3.1-flash-lite").strip()

# Limits & Timeouts
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "100"))
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
SQL_TIMEOUT_SECONDS = float(os.environ.get("SQL_TIMEOUT_SECONDS", "12.0"))
PYTHON_TIMEOUT_SECONDS = float(os.environ.get("PYTHON_TIMEOUT_SECONDS", "15.0"))
MAX_TABLE_ROWS = int(os.environ.get("MAX_TABLE_ROWS", "500"))
MAX_EXPORT_ROWS = int(os.environ.get("MAX_EXPORT_ROWS", "100000"))
MAX_ROWS_FOR_LLM = int(os.environ.get("MAX_ROWS_FOR_LLM", "40"))
MAX_AGENT_TOOL_STEPS = int(os.environ.get("MAX_AGENT_TOOL_STEPS", "8"))
# Obergrenze je Modellantwort. Ohne Angabe reserviert OpenRouter die volle Ausgabelänge des Modells (bis 131.072
# Tokens) und lehnt Anfragen ab, sobald das Guthaben dafür nicht reicht, auch wenn die Antwort viel kürzer wäre.
MAX_OUTPUT_TOKENS = int(os.environ.get("MAX_OUTPUT_TOKENS", "16000"))

# CORS Origins
_DEFAULT_ORIGINS = "http://localhost:5173,http://localhost:5174,http://127.0.0.1:5173,http://127.0.0.1:5174"
ALLOWED_ORIGINS = [
    o.strip()
    for o in os.environ.get("ALLOWED_ORIGINS", _DEFAULT_ORIGINS).split(",")
    if o.strip()
]

_settings_lock = threading.Lock()


def _settings_path() -> Path:
    return DATA_DIR.parent / "settings.json"


def _load_persisted_settings() -> dict[str, Any]:
    path = _settings_path()
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def get_llm_settings() -> dict[str, Any]:
    """
    Liefert die effektiven LLM-Einstellungen (persisted settings.json überschreibt Env-Defaults).
    Provider: 'gemini' | 'ollama' | 'openai_compatible'
    """
    saved = _load_persisted_settings()
    provider = saved.get("provider") or os.environ.get("LLM_PROVIDER", "gemini")
    if provider not in ("gemini", "ollama", "openai_compatible"):
        provider = "gemini"

    gemini_key = (saved.get("gemini_api_key") or os.environ.get("GEMINI_API_KEY", "")).strip()
    openrouter_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    openai_key = (saved.get("openai_api_key") or os.environ.get("OPENAI_API_KEY", "") or openrouter_key).strip()

    ollama_url = (saved.get("ollama_base_url") or os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1")).strip()
    default_url = "https://openrouter.ai/api/v1" if openrouter_key and openai_key == openrouter_key else "https://api.openai.com/v1"
    openai_url = (saved.get("openai_base_url") or os.environ.get("OPENAI_BASE_URL", default_url)).strip()

    fast_model = (saved.get("fast_model") or "").strip()
    deep_model = (saved.get("deep_model") or "").strip()
    fallback_model = (saved.get("fallback_model") or "").strip()

    if provider == "gemini":
        fast_model = fast_model or GEMINI_FAST_MODEL
        deep_model = deep_model or GEMINI_DEEP_MODEL
        fallback_model = fallback_model or GEMINI_FALLBACK_MODEL
        configured = bool(gemini_key)
    elif provider == "ollama":
        fast_model = fast_model or os.environ.get("OLLAMA_MODEL", "qwen2.5:14b")
        deep_model = deep_model or fast_model
        configured = bool(ollama_url and fast_model)
    else:
        fast_model = fast_model or os.environ.get("OPENAI_FAST_MODEL", "gpt-4.1-mini")
        deep_model = deep_model or os.environ.get("OPENAI_DEEP_MODEL", "gpt-4.1")
        fallback_model = fallback_model or os.environ.get("OPENAI_FALLBACK_MODEL", "").strip()
        configured = bool(openai_url and (openai_key or "localhost" in openai_url or "127.0.0.1" in openai_url))

    return {
        "provider": provider,
        "configured": configured,
        "fast_model": fast_model,
        "deep_model": deep_model,
        "fallback_model": fallback_model,
        "gemini_api_key": gemini_key,
        "openai_api_key": openai_key,
        "ollama_base_url": ollama_url,
        "openai_base_url": openai_url,
    }


def mask_secret(secret: str) -> str:
    if not secret:
        return ""
    if len(secret) <= 8:
        return "•" * len(secret)
    return f"{secret[:4]}…{secret[-4:]}"


def get_public_llm_settings() -> dict[str, Any]:
    """Öffentliche, maskierte Sicht auf die LLM-Settings (niemals Klartext-API-Keys!)."""
    s = get_llm_settings()
    return {
        "provider": s["provider"],
        "configured": s["configured"],
        "fast_model": s["fast_model"],
        "deep_model": s["deep_model"],
        "fallback_model": s["fallback_model"],
        "gemini_fallback_model": GEMINI_FALLBACK_MODEL,
        "gemini_api_key_set": bool(s["gemini_api_key"]),
        "gemini_api_key_masked": mask_secret(s["gemini_api_key"]),
        "openai_api_key_set": bool(s["openai_api_key"]),
        "openai_api_key_masked": mask_secret(s["openai_api_key"]),
        "ollama_base_url": s["ollama_base_url"],
        "openai_base_url": s["openai_base_url"],
    }


def save_llm_settings(updates: dict[str, Any]) -> dict[str, Any]:
    """Aktualisiert persistente LLM-Einstellungen sicher auf Disk."""
    allowed_fields = {
        "provider",
        "fast_model",
        "deep_model",
        "fallback_model",
        "gemini_api_key",
        "openai_api_key",
        "ollama_base_url",
        "openai_base_url",
    }
    with _settings_lock:
        current = _load_persisted_settings()
        for k, v in updates.items():
            if k not in allowed_fields or v is None:
                continue
            if isinstance(v, str):
                current[k] = v.strip()
        path = _settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    return get_public_llm_settings()


def get_gemini_api_key() -> str:
    return get_llm_settings()["gemini_api_key"]
