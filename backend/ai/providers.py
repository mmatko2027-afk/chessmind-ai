import json
from typing import Any
import urllib.error
import urllib.request
from backend.ai.circuit_breaker import CircuitBreakerRegistry
from backend.ai.prompts import (
    COACH_RESPONSE_SCHEMA,
    build_coach_system_instruction,
    build_coach_user_prompt,
    parse_structured_coach_json,
)
from backend.config import (
    PRIMARY_TEXT_MODEL,
    get_gemini_api_key,
    get_openai_api_key,
    get_anthropic_api_key,
)
from backend.ai.errors import ProviderError

class AIProviderManager:
    def __init__(self) -> None:
        self.circuits = CircuitBreakerRegistry()

    def list_capabilities(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "gemini",
                "configured": bool(get_gemini_api_key()),
                "default_model": PRIMARY_TEXT_MODEL,
                "supported_tasks": ["text", "voice", "stt", "tts", "analysis"],
            },
            {
                "name": "openai",
                "configured": bool(get_openai_api_key()),
                "default_model": "gpt-4o-mini",
                "supported_tasks": ["text", "analysis"],
            },
            {
                "name": "anthropic",
                "configured": bool(get_anthropic_api_key()),
                "default_model": "claude-3-5-haiku-latest",
                "supported_tasks": ["text", "analysis"],
            },
            {
                "name": "mock",
                "configured": True,
                "default_model": "chessmind-mock",
                "supported_tasks": ["text", "stt", "tts", "analysis"],
            },
        ]

    def _call_gemini(self, model: str, ctx: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        api_key = get_gemini_api_key()
        if not api_key:
            raise ProviderError("auth_error", "GEMINI_API_KEY не задано.", 401, False)

        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        body = {
            "systemInstruction": {"parts": [{"text": build_coach_system_instruction(ctx["level"], ctx["mode"], ctx.get("evaluation_source", "unknown"))}]},
            "contents": [{"role": "user", "parts": [{"text": build_coach_user_prompt(ctx)}]}],
            "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": COACH_RESPONSE_SCHEMA,
            "temperature": 0.3,
            "maxOutputTokens": 600,
        },
        }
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
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            detail = err.read().decode("utf-8", errors="ignore")[:240]
            if err.code == 429:
                raise ProviderError("rate_limit", f"Gemini 429 rate limit: {detail}", 429, True)
            if err.code in (401, 403):
                raise ProviderError("auth_error", f"Gemini auth error ({err.code}): {detail}", 401, False)
            raise ProviderError("provider_unavailable", f"Gemini HTTP {err.code}: {detail}", 503, True)
        except TimeoutError:
            raise ProviderError("timeout", "Таймаут відповіді Gemini API.", 504, True)
        except Exception as exc:
            raise ProviderError("provider_unavailable", f"Збій з'єднання з Gemini: {exc}", 503, True)

        candidates = data.get("candidates") or []
        parts = (((candidates[0] if candidates else {}).get("content") or {}).get("parts")) or []
        raw_text = "".join(str(p.get("text") or "") for p in parts)
        parsed = parse_structured_coach_json(raw_text)
        usage = data.get("usageMetadata") or {}
        has_usage = usage.get("promptTokenCount") is not None and usage.get("candidatesTokenCount") is not None
        in_tok = int(usage.get("promptTokenCount") or 0)
        out_tok = int(usage.get("candidatesTokenCount") or 0)
        return {**parsed, "input_tokens": in_tok, "output_tokens": out_tok, "tokens_reported": has_usage}

    def _call_openai(self, model: str, ctx: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        api_key = get_openai_api_key()
        if not api_key:
            raise ProviderError("auth_error", "OPENAI_API_KEY не задано.", 401, False)
        body = {
            "model": model,
            "response_format": {"type": "json_object"},
            "temperature": 0.3,
            "max_tokens": 600,
            "messages": [
                {"role": "system", "content": build_coach_system_instruction(ctx["level"], ctx["mode"], ctx.get("evaluation_source", "unknown"))},
                {"role": "user", "content": build_coach_user_prompt(ctx)},
            ],
        }
        req = urllib.request.Request(
            "https://api.openai.com/v1/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            if err.code == 429:
                raise ProviderError("rate_limit", "OpenAI rate limit", 429, True)
            raise ProviderError("provider_unavailable", f"OpenAI HTTP {err.code}", 503, True)
        except Exception as exc:
            raise ProviderError("provider_unavailable", f"OpenAI error: {exc}", 503, True)
        choices = data.get("choices") or []
        raw_text = str((((choices[0] if choices else {}).get("message") or {}).get("content")) or "")
        parsed = parse_structured_coach_json(raw_text)
        
        usage = data.get("usage") or {}
        has_usage = (
            usage.get("prompt_tokens") is not None
            and usage.get("completion_tokens") is not None
        )

        in_tok = int(usage.get("prompt_tokens") or 0)
        out_tok = int(usage.get("completion_tokens") or 0)

        return {
            **parsed,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "tokens_reported": has_usage,
        }

    def _call_anthropic(self, model: str, ctx: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        api_key = get_anthropic_api_key()
        if not api_key:
            raise ProviderError("auth_error", "ANTHROPIC_API_KEY не задано.", 401, False)
        body = {
            "model": model,
            "max_tokens": 500,
            "temperature": 0.3,
            "system": build_coach_system_instruction(ctx["level"], ctx["mode"], ctx.get("evaluation_source", "unknown")),
            "messages": [{"role": "user", "content": build_coach_user_prompt(ctx)}],
        }
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages",
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            if err.code == 429:
                raise ProviderError("rate_limit", "Anthropic rate limit", 429, True)
            raise ProviderError("provider_unavailable", f"Anthropic HTTP {err.code}", 503, True)
        except Exception as exc:
            raise ProviderError("provider_unavailable", f"Anthropic error: {exc}", 503, True)
        raw_text = "".join(str(b.get("text") or "") for b in (data.get("content") or []))
        parsed = parse_structured_coach_json(raw_text)
        usage = data.get("usage") or {}

        has_usage = (
            usage.get("input_tokens") is not None
            and usage.get("output_tokens") is not None
        )

        in_tok = int(usage.get("input_tokens") or 0)
        out_tok = int(usage.get("output_tokens") or 0)

        return {
            **parsed,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "tokens_reported": has_usage,
        }

    def _call_mock(self, ctx: dict[str, Any]) -> dict[str, Any]:
        best_san = ctx.get("bestmove_san") or ctx.get("bestmove_uci") or "розвиток фігур"
        eval_cp = ctx.get("eval_cp")
        eval_txt = f" ({eval_cp / 100.0:+.2f} п.)" if eval_cp is not None else ""
        if ctx["mode"] == "hint":
            answer = (
                f"Локальний рушій Stockfish 19{eval_txt} рекомендує звернути увагу на хід {best_san}. "
                "Він покращує координацію ваших фігур і створює практичний тиск у позиції."
            )
            suggestion = f"Розгляньте хід {best_san} як найсильніше продовження."
        else:
            answer = (
                f"У поточній позиції за даними Stockfish 19{eval_txt} провідною ідеєю є {best_san}. "
                "Тримайте під контролем центральні поля та перевіряйте незахищені фігури перед тактичними розмінами."
            )
            suggestion = f"Пріоритетний кандидат: {best_san}."
        if ctx.get("evaluation_source") != "stockfish":
            source_label = {
                "cloud": "cloud engine",
                "heuristic": "heuristic estimate",
            }.get(ctx.get("evaluation_source"), "unverified evaluation")
            answer = answer.replace("Stockfish 19", source_label).replace("Stockfish", source_label)
            suggestion = suggestion.replace("Stockfish", source_label)
        return {
            "answer": answer,
            "suggestion": suggestion,
            "suggested_move": ctx.get("bestmove_san") or "",
            "has_enough_data": True,
            "missing_information": [],
            "input_tokens": 0,
            "output_tokens": 0,
        }

    def call_provider(self, provider: str, model: str, ctx: dict[str, Any], timeout_ms: int) -> dict[str, Any]:
        sim = ctx.get("simulate_error") or "none"
        if sim == "timeout" and provider != "mock":
            raise ProviderError("timeout", "Симульований таймаут провайдера.", 504, True)
        if sim == "rate_limit" and provider != "mock":
            raise ProviderError("rate_limit", "Симульоване перевищення ліміту запитів (429).", 429, True)
        if sim == "unavailable" and provider != "mock":
            raise ProviderError("provider_unavailable", "Симульована недоступність провайдера (503).", 503, True)

        timeout_s = max(2.0, timeout_ms / 1000.0)
        if provider == "gemini":
            return self._call_gemini(model, ctx, timeout_s)
        if provider == "openai":
            return self._call_openai(model, ctx, timeout_s)
        if provider == "anthropic":
            return self._call_anthropic(model, ctx, timeout_s)
        return self._call_mock(ctx)


provider_manager = AIProviderManager()
