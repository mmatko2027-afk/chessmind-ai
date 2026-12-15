
from __future__ import annotations

import json
import base64
import math
import urllib.error
import urllib.request
from typing import Any

from ..config import GEMINI_STT_MODEL, GEMINI_TTS_MODEL, get_gemini_api_key
from .errors import ProviderError
from .gateway import ai_gateway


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
        raise ProviderError(
            "provider_unavailable",
            f"Gemini speech HTTP {exc.code}: {detail}",
            502,
            exc.code >= 500,
        )
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError, ValueError) as exc:
        raise ProviderError(
            "provider_unavailable",
            f"Gemini speech request failed: {exc}",
            503,
            True,
        )

    if not isinstance(data, dict):
        raise ProviderError(
            "invalid_response",
            "Gemini повернув неочікувану відповідь для мовного запиту.",
            502,
            True,
        )

    return data


def _get_usage_tokens(data: dict[str, Any]) -> tuple[int, int, bool]:
    usage = data.get("usageMetadata") or {}
    reliable = usage.get("promptTokenCount") is not None and usage.get("candidatesTokenCount") is not None
    return (
        int(usage.get("promptTokenCount") or 0),
        int(usage.get("candidatesTokenCount") or 0),
        reliable,
    )


def transcribe_audio(
    *,
    audio_base64: str,
    mime_type: str,
    user: dict[str, Any],
    request_id: str,
) -> dict[str, Any]:

    api_key = get_gemini_api_key()

    if not api_key:
        raise ProviderError(
            "auth_error",
            "GEMINI_API_KEY не налаштовано для STT.",
            401,
            False,
        )

    def call_fn() -> dict[str, Any]:
        data = _post_gemini(
            GEMINI_STT_MODEL,
            {
                "contents": [
                    {
                        "role": "user",
                        "parts": [
                            {
                                "text": (
                                    "Транскрибуй голосове запитання шахіста "
                                    "українською мовою. Поверни лише текст."
                                )
                            },
                            {
                                "inlineData": {
                                    "mimeType": mime_type or "audio/webm",
                                    "data": audio_base64,
                                }
                            },
                        ],
                    }
                ]
            },
            api_key,
        )

        parts = (
            ((data.get("candidates") or [{}])[0].get("content") or {}).get("parts")
            or []
        )

        text = "".join(
            str(part.get("text") or "") for part in parts
        ).strip()

        if not text:
            raise ProviderError(
                "invalid_response",
                "Gemini STT не повернув текст транскрипції.",
                502,
                True,
            )

        input_tokens, output_tokens, tokens_reported = _get_usage_tokens(data)
        usage_basis = "provider" if tokens_reported else "estimated"
        if not tokens_reported:
            try:
                audio_bytes = len(base64.b64decode(audio_base64, validate=True))
            except (ValueError, TypeError):
                audio_bytes = len(audio_base64)
            # Approximate audio usage from duration at ~32 tokens/sec for PCM;
            # this is a budgeting estimate, never an exact token count.
            input_tokens = max(1, math.ceil(audio_bytes / 1000))
            output_tokens = max(1, math.ceil(len(text) / 2))

        return {
            "text": text,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "tokens_reported": tokens_reported,
            "usage_basis": usage_basis,
        }

    result = ai_gateway.run_speech_task(
        user=user,
        task_type="stt",
        model=GEMINI_STT_MODEL,
        request_id=request_id,
        call_fn=call_fn,
    )

    return {
        "text": result["text"],
        "request_id": request_id,
        "provider": "gemini",
        "model": GEMINI_STT_MODEL,
        "latency_ms": result["latency_ms"],
        "usage_basis": result["usage_basis"],
    }


def speak_text(
    *,
    text: str,
    user: dict[str, Any],
    request_id: str,
) -> dict[str, Any]:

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
            "latency_ms": 0,
        }

    def call_fn() -> dict[str, Any]:
        data = _post_gemini(
            GEMINI_TTS_MODEL,
            {
                "contents": [
                    {
                        "role": "user",
                        "parts": [{"text": text}],
                    }
                ],
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                },
            },
            api_key,
        )

        parts = (
            ((data.get("candidates") or [{}])[0].get("content") or {}).get("parts")
            or []
        )

        input_tokens, output_tokens, tokens_reported = _get_usage_tokens(data)

        for part in parts:
            inline = part.get("inlineData")

            if inline and inline.get("data"):
                audio_data = str(inline["data"])
                if not tokens_reported:
                    input_tokens = max(1, math.ceil(len(text) / 2))
                    try:
                        output_bytes = len(base64.b64decode(audio_data, validate=True))
                    except (ValueError, TypeError):
                        output_bytes = len(audio_data)
                    # Audio tokenization is provider-specific; use a clearly
                    # approximate duration proxy instead of bytes-as-tokens.
                    output_tokens = max(1, math.ceil(output_bytes / 1000))
                return {
                    "audio_base64": audio_data,
                    "mime_type": inline.get("mimeType") or "audio/wav",
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "tokens_reported": tokens_reported,
                    "usage_basis": "provider" if tokens_reported else "estimated",
                }

        raise ProviderError(
            "invalid_response",
            "Gemini TTS не повернув аудіодані.",
            502,
            True,
        )

    result = ai_gateway.run_speech_task(
        user=user,
        task_type="tts",
        model=GEMINI_TTS_MODEL,
        request_id=request_id,
        call_fn=call_fn,
    )

    return {
        "audio_base64": result["audio_base64"],
        "mime_type": result["mime_type"],
        "fallback_tts": False,
        "text": text,
        "request_id": request_id,
        "provider": "gemini",
        "model": GEMINI_TTS_MODEL,
        "latency_ms": result["latency_ms"],
        "usage_basis": result["usage_basis"],
    }
