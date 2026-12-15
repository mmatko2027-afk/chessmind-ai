# Конфігурація для бекенду
from __future__ import annotations

import os
import json
import math
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = Path(os.environ.get("CHESSMIND_DB_PATH") or (DATA_DIR / "chessmind.db"))

PYTHON_BACKEND_HOST = "127.0.0.1"
PYTHON_BACKEND_PORT = int(os.environ.get("PYTHON_BACKEND_PORT", "8001"))
INTERNAL_BRIDGE_SECRET = os.environ.get("INTERNAL_BRIDGE_SECRET", "").strip()

PRIMARY_TEXT_MODEL = (
    os.environ.get("GEMINI_PRIMARY_MODEL", "")
    or os.environ.get("GEMINI_MODEL", "")
).strip() or "gemini-3.1-flash-lite"
FALLBACK_TEXT_MODEL = (
    os.environ.get("GEMINI_FALLBACK_MODEL", "gemini-4-neon").strip()
    or "gemini-4-neon"
)
SECONDARY_TEXT_MODEL = os.environ.get("GEMINI_SECONDARY_MODEL", "").strip()
GEMINI_VOICE_MODEL = (
    os.environ.get("GEMINI_LIVE_MODEL", "")
    or os.environ.get("GEMINI_VOICE_MODEL", "")
).strip() or "gemini-4-live"
GEMINI_STT_MODEL = (
    os.environ.get("GEMINI_STT_MODEL", "gemini-3.5-transcribe").strip()
    or "gemini-3.5-transcribe"
)
GEMINI_TTS_MODEL = (
    os.environ.get("GEMINI_TTS_MODEL", "gemini-3.8-flash-lite-tts").strip()
    or "gemini-3.8-flash-lite-tts"
)
MAX_LIVE_SESSION_SECONDS = 180
AI_RESERVATION_TTL_SECONDS = max(MAX_LIVE_SESSION_SECONDS + 30, int(os.environ.get("AI_RESERVATION_TTL_SECONDS", "300")))
AI_RESERVATION_CLEANUP_INTERVAL_SECONDS = max(30, int(os.environ.get("AI_RESERVATION_CLEANUP_INTERVAL_SECONDS", "60")))
TELEMETRY_RETENTION_DAYS = max(1, int(os.environ.get("TELEMETRY_RETENTION_DAYS", "30")))
AUDIT_RETENTION_DAYS = max(30, int(os.environ.get("AUDIT_RETENTION_DAYS", "365")))

OPENAI_DEFAULT_MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini"
ANTHROPIC_DEFAULT_MODEL = (
    os.environ.get("ANTHROPIC_MODEL", "claude-3-5-haiku-latest").strip()
    or "claude-3-5-haiku-latest"
)

PRIMARY_ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "").strip().lower()
PRIMARY_ADMIN_NAME = (os.environ.get("ADMIN_NAME", "Марина").strip() or "Марина")

# Ephemeral JWT secret is allowed only outside production
_EPHEMERAL_JWT_SECRET = secrets.token_hex(32)


def get_jwt_secret() -> str:
    env_secret = os.environ.get("JWT_SECRET", "").strip()

    if len(env_secret) >= 32:
        return env_secret

    if os.environ.get("NODE_ENV", "").strip().lower() == "production":
        return ""

    return _EPHEMERAL_JWT_SECRET

def get_admin_login_secret() -> str:
    return os.environ.get("ADMIN_LOGIN_SECRET", "").strip()


def get_gemini_api_key() -> str:
    return os.environ.get("GEMINI_API_KEY", "").strip()


def get_openai_api_key() -> str:
    return os.environ.get("OPENAI_API_KEY", "").strip()


def get_anthropic_api_key() -> str:
    return os.environ.get("ANTHROPIC_API_KEY", "").strip()


def get_google_oauth_config() -> dict[str, str]:
    return {
        "client_id": os.environ.get("GOOGLE_CLIENT_ID", "").strip(),
        "client_secret": os.environ.get("GOOGLE_CLIENT_SECRET", "").strip(),
        "app_url": os.environ.get("APP_URL", "").strip().rstrip("/"),
    }


MODEL_PRICING_PER_1M: dict[str, dict[str, Any]] = {
    # Gemini entries below reflect the published Standard paid-tier schedule
    # as checked 2026-12-15; account tier/discounts may change actual charges.
    "gemini-4-hydrogen": {"input": 1.50, "output": 7.50},
    "gemini-3.1-flash-lite": {"input": 0.25, "output": 1.50, "input_audio": 0.50},
    "gemini-4-neon": {"input": 3.00, "output": 15.00},
    "gemini-4-live": {"input": 0.75, "output": 4.50, "input_audio": 3.00, "output_audio": 12.00},
    "gemini-3.8-flash": {"input": 0.75, "output": 3.75, "future_input": 1.50, "future_output": 7.50, "future_on": "2027-01-01"},
    "gemini-3.5-flash-lite": {"input": 0.30, "output": 2.50},
    "gemini-3.5-transcribe": {"input": 0.0, "output": 0.0, "input_audio": 2.00, "output_text": 12.00},
    "gemini-3.8-flash-lite-tts": {"input": 0.50, "output": 0.0, "input_text": 0.50, "output_audio": 6.00, "future_input_text": 1.00, "future_output_audio": 12.00, "future_on": "2027-01-01"},
    "gpt-4o-mini": {"input": 0.15, "output": 0.60},
    "claude-3-5-haiku-latest": {"input": 0.80, "output": 4.00},
    "chessmind-mock": {"input": 0.0, "output": 0.0},
}

try:
    _pricing_overrides = json.loads(os.environ.get("AI_MODEL_PRICING_JSON", "{}"))
except json.JSONDecodeError as exc:
    raise RuntimeError("AI_MODEL_PRICING_JSON must be valid JSON.") from exc
if not isinstance(_pricing_overrides, dict):
    raise RuntimeError("AI_MODEL_PRICING_JSON must be a JSON object keyed by model name.")
for _model_name, _rates in _pricing_overrides.items():
    if not isinstance(_model_name, str) or not re.fullmatch(r"[A-Za-z0-9._:-]+", _model_name):
        raise RuntimeError("AI_MODEL_PRICING_JSON contains an invalid model name.")
    allowed_rates = {"input", "output", "input_audio", "input_text", "output_audio", "output_text"}
    if not isinstance(_rates, dict) or not {"input", "output"}.issubset(_rates) or set(_rates) - allowed_rates:
        raise RuntimeError(f"AI_MODEL_PRICING_JSON entry for {_model_name} needs input/output and optional modality rates.")
    try:
        _parsed_rates = {key: float(value) for key, value in _rates.items()}
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"AI_MODEL_PRICING_JSON entry for {_model_name} has invalid rates.") from exc
    if any(not math.isfinite(value) or value < 0 for value in _parsed_rates.values()):
        raise RuntimeError(f"AI_MODEL_PRICING_JSON entry for {_model_name} must use finite, non-negative rates.")
    # Explicit operator configuration supersedes all published schedule values.
    MODEL_PRICING_PER_1M[_model_name] = _parsed_rates


def validate_model_configuration(model_names: list[str]) -> list[str]:
    """Local syntax/pricing checks only; this does not query provider availability."""
    warnings: list[str] = []
    for name in model_names:
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9._:-]+", name):
            warnings.append("A configured model name has invalid syntax.")
        elif name not in MODEL_PRICING_PER_1M:
            warnings.append(f"No configured pricing entry exists for model {name}.")
    return warnings


def compute_token_cost(model: str, input_tokens: int, output_tokens: int, task_type: str = "text") -> float:
    rates = MODEL_PRICING_PER_1M.get(model)
    if rates is None:
        raise ValueError(f"No configured pricing entry exists for model {model}.")
    if input_tokens < 0 or output_tokens < 0:
        raise ValueError("Token counts cannot be negative.")
    if rates.get("future_on") and datetime.now(timezone.utc).date().isoformat() >= rates["future_on"]:
        input_rate = rates.get("future_input", rates["input"])
        output_rate = rates.get("future_output", rates["output"])
        input_text_rate = rates.get("future_input_text", rates.get("input_text", input_rate))
        output_audio_rate = rates.get("future_output_audio", rates.get("output_audio", output_rate))
    else:
        input_rate, output_rate = rates["input"], rates["output"]
        input_text_rate = rates.get("input_text", input_rate)
        output_audio_rate = rates.get("output_audio", output_rate)
    input_rate = rates.get("input_audio", input_rate) if task_type in ("stt", "voice") else input_text_rate if task_type == "tts" else input_rate
    output_rate = rates.get("output_audio", output_rate) if task_type in ("tts", "voice") else rates.get("output_text", output_rate) if task_type == "stt" else output_rate
    cost = (input_tokens / 1_000_000.0) * input_rate + (output_tokens / 1_000_000.0) * output_rate
    return round(cost, 9)


def compute_live_voice_cost(model: str, *, input_audio_tokens: int, input_text_tokens: int, output_audio_tokens: int, output_text_tokens: int) -> float:
    rates = MODEL_PRICING_PER_1M.get(model)
    if rates is None:
        raise ValueError(f"No configured pricing entry exists for model {model}.")
    return round(sum((count / 1_000_000.0) * rate for count, rate in (
        (input_audio_tokens, rates.get("input_audio", rates["input"])),
        (input_text_tokens, rates.get("input_text", rates["input"])),
        (output_audio_tokens, rates.get("output_audio", rates["output"])),
        (output_text_tokens, rates.get("output_text", rates["output"])),
    )), 9)


DEFAULT_ROUTING_CONFIG: dict[str, Any] = {
    "primary_provider": "gemini",
    "primary_model": PRIMARY_TEXT_MODEL,
    "fallback_provider": "gemini",
    "fallback_model": FALLBACK_TEXT_MODEL,
    "secondary_fallbacks": [
        *(
            [{"provider": "gemini", "model": SECONDARY_TEXT_MODEL}]
            if SECONDARY_TEXT_MODEL
            else []
        ),
        {"provider": "openai", "model": OPENAI_DEFAULT_MODEL},
        {"provider": "anthropic", "model": ANTHROPIC_DEFAULT_MODEL},
    ],
    "fallback_enabled": True,
    "allow_local_fallback": True,
    "max_retries": 1,
    "timeout_ms": 14000,
    "circuit_breaker_threshold": 3,
    "circuit_breaker_cooldown_ms": 45000,
}

DEFAULT_QUOTAS: dict[str, Any] = {
    "daily_request_limit": int(os.environ.get("DAILY_AI_REQUEST_LIMIT", "500")),
    "daily_budget_usd": float(os.environ.get("DAILY_AI_BUDGET_USD", "10.0")),
    "monthly_request_limit": int(os.environ.get("MONTHLY_AI_REQUEST_LIMIT", "10000")),
    "monthly_budget_usd": float(os.environ.get("MONTHLY_AI_BUDGET_USD", "150.0")),
    "model_token_limit": int(os.environ.get("MODEL_TOKEN_LIMIT", "200000")),
    "per_user_daily_request_limit": int(os.environ.get("PER_USER_DAILY_REQUEST_LIMIT", "40")),
    "per_user_daily_budget_usd": float(os.environ.get("PER_USER_DAILY_BUDGET_USD", "0.50")),
}

ACCESS_TOKEN_TTL_SEC = 15 * 60
REFRESH_TOKEN_TTL_SEC = 7 * 24 * 60 * 60
ACCESS_COOKIE_NAME = "chessmind_access"
REFRESH_COOKIE_NAME = "chessmind_refresh"
OAUTH_STATE_COOKIE_NAME = "chessmind_oauth_state"
