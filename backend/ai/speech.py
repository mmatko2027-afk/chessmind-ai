from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any
from .gateway import ai_gateway
from ..config import GEMINI_STT_MODEL, GEMINI_TTS_MODEL, get_gemini_api_key, compute_token_cost
from ..database import db
from .errors import ProviderError


def _post_gemini(model: str, body: dict[str, Any], api_key: str) -> dict[str, Any]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
            "User-Agent": "aistudio-build",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:240]
        raise ProviderError("provider_unavailable", f"Gemini speech HTTP {exc.code}: {detail}", 502, exc.code >= 500)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError, ValueError) as exc:
        raise ProviderError("provider_unavailable", f"Gemini speech request failed: {exc}", 503, True)
    if not isinstance(data, dict):
        raise ProviderError("invalid_response", "Gemini повернув неочікувану відповідь для мовного запиту.", 502, True)
    return data


def transcribe_audio(
    *, audio_base64: str, mime_type: str, user: dict[str, Any], request_id: str
) -> dict[str, Any]:

    available, msg = ai_gateway.ensure_quota_available(
        user["user_id"],
        allow_fallback=False,
    )

    if not available:
        raise ProviderError("budget_exceeded", msg or "AI-квоту вичерпано.", 429, False)

    t0 = time.monotonic()
    api_key = get_gemini_api_key()
    if not api_key:
        raise ProviderError("auth_error", "GEMINI_API_KEY не налаштовано для STT.", 401, False)

    data = _post_gemini(
        GEMINI_STT_MODEL,
        {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": "Транскрибуй голосове запитання шахіста українською мовою. Поверни лише текст."},
                        {"inlineData": {"mimeType": mime_type or "audio/webm", "data": audio_base64}},
                    ],
                }
            ]
        },
        api_key,
    )
    parts = (((data.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
    text = "".join(str(part.get("text") or "") for part in parts).strip()
    latency_ms = int((time.monotonic() - t0) * 1000)
    usage = data.get("usageMetadata") or {}
    input_tokens = int(usage.get("promptTokenCount") or 0)
    output_tokens = int(usage.get("candidatesTokenCount") or 0)
    db.record_ai_usage(
        {
            "user_id": user["user_id"],
            "user_email": user["email"],
            "username": user["username"],
            "provider": "gemini",
            "model": GEMINI_STT_MODEL,
            "task_type": "stt",
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
            "cost": compute_token_cost(GEMINI_STT_MODEL, input_tokens, output_tokens),
            "latency_ms": latency_ms,
            "success": True,
            "request_id": request_id,
        }
    )
    return {
        "text": text,
        "request_id": request_id,
        "provider": "gemini",
        "model": GEMINI_STT_MODEL,
        "latency_ms": latency_ms,
    }


def speak_text(*, text: str, user: dict[str, Any], request_id: str) -> dict[str, Any]:

    available, msg = ai_gateway.ensure_quota_available(
        user["user_id"],
        allow_fallback=False,
    )

    if not available:
        raise ProviderError("budget_exceeded", msg or "AI-квоту вичерпано.", 429, False)

    t0 = time.monotonic()
    api_key = get_gemini_api_key()
    if not api_key:
        return {
            "audio_base64": None,
            "mime_type": "audio/pcm",
            "fallback_tts": True,
            "text": text,
            "request_id": request_id,
            "provider": "browser",
            "model": GEMINI_TTS_MODEL,
            "latency_ms": int((time.monotonic() - t0) * 1000),
        }

    data = _post_gemini(
        GEMINI_TTS_MODEL,
        {
            "contents": [{"role": "user", "parts": [{"text": text}]}],
            "generationConfig": {"responseModalities": ["AUDIO"]},
        },
        api_key,
    )
    usage = data.get("usageMetadata") or {}
    input_tokens = int(usage.get("promptTokenCount") or 0)
    output_tokens = int(usage.get("candidatesTokenCount") or 0)

    parts = (((data.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []

    for part in parts:
        inline = part.get("inlineData")

        if inline and inline.get("data"):
            latency_ms = int((time.monotonic() - t0) * 1000)

            db.record_ai_usage(
                {
                    "user_id": user["user_id"],
                    "user_email": user["email"],
                    "username": user["username"],
                    "provider": "gemini",
                    "model": GEMINI_TTS_MODEL,
                    "task_type": "tts",
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "total_tokens": input_tokens + output_tokens,
                    "cost": compute_token_cost(
                        GEMINI_TTS_MODEL,
                        input_tokens,
                        output_tokens,
                    ),
                    "latency_ms": latency_ms,
                    "success": True,
                    "request_id": request_id,
                }
            )

            return {
                "audio_base64": inline["data"],
                "mime_type": inline.get("mimeType") or "audio/wav",
                "fallback_tts": False,
                "text": text,
                "request_id": request_id,
                "provider": "gemini",
                "model": GEMINI_TTS_MODEL,
                "latency_ms": latency_ms,
            }

    raise ProviderError("invalid_response", "Gemini TTS не повернув аудіодані.", 502, True)
