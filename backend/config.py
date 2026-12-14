# Конфігурація для бекенду
from __future__ import annotations

import os
import secrets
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


MODEL_PRICING_PER_1M: dict[str, dict[str, float]] = {
    "gemini-4-hydrogen": {"input": 1.50, "output": 7.50},
    "gemini-3.1-flash-lite": {"input": 0.25, "output": 1.50},
    "gemini-4-neon": {"input": 3.00, "output": 15.00},
    "gemini-4-live": {"input": 0.50, "output": 2.00},
    "gemini-3.8-flash": {"input": 0.25, "output": 1.50},
    "gemini-3.5-flash-lite": {"input": 0.25, "output": 1.50},
    "gemini-3.5-transcribe": {"input": 0.10, "output": 0.40},
    "gemini-3.8-flash-lite-tts": {"input": 0.10, "output": 0.40},
    "gpt-4o-mini": {"input": 0.15, "output": 0.60},
    "claude-3-5-haiku-latest": {"input": 0.80, "output": 4.00},
    "chessmind-mock": {"input": 0.0, "output": 0.0},
}


def compute_token_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    rates = MODEL_PRICING_PER_1M.get(model, {"input": 0.15, "output": 0.60})
    cost = (input_tokens / 1_000_000.0) * rates["input"] + (
        output_tokens / 1_000_000.0
    ) * rates["output"]
    return round(cost, 6)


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
