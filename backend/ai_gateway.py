# Функції для взаємодії з AI-провайдерами (Gemini, OpenAI, Anthropic) та локальним рушієм Stockfish.
from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from .chess_core import ChessBoard
from .config import (
    FALLBACK_TEXT_MODEL,
    GEMINI_STT_MODEL,
    GEMINI_TTS_MODEL,
    GEMINI_VOICE_MODEL,
    PRIMARY_TEXT_MODEL,
    compute_token_cost,
    get_anthropic_api_key,
    get_gemini_api_key,
    get_openai_api_key,
)
from .database import db
from .stockfish_engine import evaluate_position
from .telemetry import emit_telemetry, update_active_models


class ProviderError(Exception):
    def __init__(self, kind: str, message: str, status_code: int = 502, retryable: bool = True) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.status_code = status_code
        self.retryable = retryable


LEVEL_TONES = {
    "beginner": "Початківець: пояснюй просто, дружньо і без складної термінології; акцентуй на безпеці фігур і базових ідеях.",
    "intermediate": "Середній: поєднуй зрозумілі тактичні мотиви (вилка, зв'язка, відкритий шах) із базовим позиційним планом.",
    "advanced": "Високий: давай чіткі стратегічні та тактичні аргументи (структура пішаків, слабкі поля, ініціатива, темп).",
    "expert": "Експерт: аналізуй стисло й професійно, спирайся на конкретні варіанти, профілактику та динамічну компенсацію.",
}

COACH_RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "answer": {"type": "STRING", "description": "Пряма відповідь українською мовою (2-4 речення)."},
        "suggestion": {"type": "STRING", "description": "Конкретний рекомендований наступний хід або план дій."},
        "has_enough_data": {"type": "BOOLEAN"},
        "missing_information": {"type": "ARRAY", "items": {"type": "STRING"}},
    },
    "required": ["answer", "suggestion", "has_enough_data", "missing_information"],
}


def build_coach_system_instruction(level: str, mode: str) -> str:
    tone = LEVEL_TONES.get(level, LEVEL_TONES["intermediate"])
    task_hint = (
        "Ти надаєш гравцю підказку для поточного ходу, пояснюючи ЧОМУ хід хороший, а не просто називаючи клітинку."
        if mode == "hint"
        else "Ти відповідаєш на запитання шахіста щодо поточної позиції на дошці."
    )
    return (
        "Ти — ChessMind AI, досвідчений українськомовний шаховий тренер. "
        f"{task_hint}\n"
        f"Профіль учня: {tone}\n"
        "Опирайся на оцінку Stockfish і контекст останніх ходів, не вигадуй нелегальних ходів.\n"
        "Відповідай ТІЛЬКИ валідним JSON з ключами: answer, suggestion, has_enough_data, missing_information."
    )


def build_coach_user_prompt(ctx: dict[str, Any]) -> str:
    parts = [
        f"Поточний FEN: {ctx['fen']}",
        f"Черга ходу: {ctx['side_to_move']}",
        f"Режим: {ctx['mode']}",
    ]
    if ctx.get("bestmove_san"):
        parts.append(f"Найкращий хід за Stockfish: {ctx['bestmove_san']} ({ctx.get('bestmove_uci')})")
    if ctx.get("eval_cp") is not None:
        parts.append(f"Оцінка Stockfish (з боку Білих): {ctx['eval_cp'] / 100.0:+.2f} пішаків")
    if ctx.get("mate") is not None:
        parts.append(f"Форсований мат у {ctx['mate']} ходів")
    if ctx.get("move_history"):
        parts.append(f"Останні півходи партії: {', '.join(ctx['move_history'])}")
    if ctx.get("legal_sample"):
        parts.append(f"Приклади легальних ходів: {', '.join(ctx['legal_sample'])}")
    parts.append(f"Запит гравця: {ctx['question']}")
    return "\n".join(parts)


def parse_structured_coach_json(raw_text: str) -> dict[str, Any]:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        data = json.loads(cleaned)
    except Exception as exc:
        raise ProviderError("invalid_response", f"Невалідний JSON від AI-провайдера: {exc}", 502, True)
    if not isinstance(data, dict) or not data.get("answer"):
        raise ProviderError("invalid_response", "Відповідь AI не містить обов'язкового поля answer.", 502, True)
    return {
        "answer": str(data.get("answer") or "").strip(),
        "suggestion": str(data.get("suggestion") or "").strip(),
        "has_enough_data": bool(data.get("has_enough_data", True)),
        "missing_information": [str(x) for x in (data.get("missing_information") or []) if x],
    }


@dataclass
class CircuitState:
    key: str
    state: str = "closed"
    failure_count: int = 0
    last_error: str | None = None
    opened_at: int | None = None
    next_attempt_at: int | None = None


class CircuitBreakerRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._circuits: dict[str, CircuitState] = {}

    def can_attempt(self, key: str) -> bool:
        with self._lock:
            c = self._circuits.get(key)
            if not c or c.state == "closed":
                return True
            now_ms = int(time.time() * 1000)
            if c.state == "open" and c.next_attempt_at and now_ms >= c.next_attempt_at:
                c.state = "half-open"
                return True
            return c.state == "half-open"

    def record_success(self, key: str) -> None:
        with self._lock:
            self._circuits[key] = CircuitState(key=key, state="closed", failure_count=0)

    def record_failure(self, key: str, error_msg: str, threshold: int, cooldown_ms: int) -> None:
        with self._lock:
            c = self._circuits.setdefault(key, CircuitState(key=key))
            c.failure_count += 1
            c.last_error = error_msg[:240]
            if c.failure_count >= max(1, threshold):
                now_ms = int(time.time() * 1000)
                c.state = "open"
                c.opened_at = now_ms
                c.next_attempt_at = now_ms + max(5000, cooldown_ms)

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            if key:
                self._circuits.pop(key, None)
            else:
                self._circuits.clear()

    def list_statuses(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    "key": c.key,
                    "state": c.state,
                    "failureCount": c.failure_count,
                    "lastError": c.last_error,
                    "openedAt": c.opened_at,
                    "nextAttemptAt": c.next_attempt_at,
                }
                for c in self._circuits.values()
            ]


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
            "systemInstruction": {"parts": [{"text": build_coach_system_instruction(ctx["level"], ctx["mode"])}]},
            "contents": [{"role": "user", "parts": [{"text": build_coach_user_prompt(ctx)}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseSchema": COACH_RESPONSE_SCHEMA,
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
        in_tok = int(usage.get("promptTokenCount") or max(120, len(build_coach_user_prompt(ctx)) // 4))
        out_tok = int(usage.get("candidatesTokenCount") or max(60, len(raw_text) // 4))
        return {**parsed, "input_tokens": in_tok, "output_tokens": out_tok}

    def _call_openai(self, model: str, ctx: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        api_key = get_openai_api_key()
        if not api_key:
            raise ProviderError("auth_error", "OPENAI_API_KEY не задано.", 401, False)
        body = {
            "model": model,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": build_coach_system_instruction(ctx["level"], ctx["mode"])},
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
        raw_text = data["choices"][0]["message"]["content"]
        parsed = parse_structured_coach_json(raw_text)
        usage = data.get("usage") or {}
        return {
            **parsed,
            "input_tokens": int(usage.get("prompt_tokens") or 180),
            "output_tokens": int(usage.get("completion_tokens") or 90),
        }

    def _call_anthropic(self, model: str, ctx: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        api_key = get_anthropic_api_key()
        if not api_key:
            raise ProviderError("auth_error", "ANTHROPIC_API_KEY не задано.", 401, False)
        body = {
            "model": model,
            "max_tokens": 500,
            "system": build_coach_system_instruction(ctx["level"], ctx["mode"]),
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
        return {
            **parsed,
            "input_tokens": int(usage.get("input_tokens") or 180),
            "output_tokens": int(usage.get("output_tokens") or 90),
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
        return {
            "answer": answer,
            "suggestion": suggestion,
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


class AIGateway:
    
    def generate_coach_response(
        self,
        ctx: dict[str, Any],
        *,
        user: dict[str, Any],
        auto_fallback: bool = True,
        request_id: str = "-",
    ) -> dict[str, Any]:
        quotas = db.get_quotas()
        q_status = db.get_quota_status()

        daily_exhausted = (
            q_status["daily_requests_remaining"] <= 0
            or q_status["daily_budget_remaining"] <= 0
        )

        monthly_exhausted = (
            q_status["monthly_requests_remaining"] <= 0
            or q_status["monthly_budget_remaining"] <= 0
        )

        if daily_exhausted or monthly_exhausted:
            msg = (
                "Досягнуто денний ліміт AI-запитів або бюджету."
                if daily_exhausted
                else "Досягнуто місячний ліміт AI-запитів або бюджету."
            )

            if not auto_fallback:
                raise ProviderError("budget_exceeded", msg, 429, False)

            routing = db.get_routing_config()

            if not routing.get("allow_local_fallback", True):
                raise ProviderError("budget_exceeded", msg, 429, False)

            chain = [("mock", "chessmind-mock")]
            switched_from = routing["primary_model"]
            fallback_reason = msg

        else:
            primary = routing["primary_model"]
            fallback = routing["fallback_model"]

            skip_primary = False
            chain = []

            # Check whether the primary model has exhausted its daily token limit.
            primary_quota = db.get_model_quota_status(primary)

            if primary_quota.get("daily_tokens_remaining", 1) <= 0:
                skip_primary = True

            if not skip_primary:
                chain.append((routing["primary_provider"], primary))

            if auto_fallback and fallback:
                chain.append((routing["fallback_provider"], fallback))

            if routing.get("allow_local_fallback", True):
                chain.append(("mock", "chessmind-mock"))

            if not chain:
                raise ProviderError(
                    "provider_unavailable",
                    "Жодного активного AI-провайдера не налаштовано.",
                    503,
                    True,
                )

            switched_from = primary if skip_primary else None
            fallback_reason = (
                f"Добовий ліміт токенів {primary} вичерпано"
                if skip_primary
                else None
            )

        total_retries = 0
        last_err: ProviderError | None = None

        for idx, (prov, mod) in enumerate(chain):
            ckey = f"{prov}:{mod}"

            if prov != "mock" and not provider_manager.circuits.can_attempt(ckey):
                fallback_reason = fallback_reason or f"Circuit open для {ckey}"
                switched_from = switched_from or mod
                continue

            max_tries = 1 if prov == "mock" else 1 + int(routing.get("max_retries", 1))

            for attempt in range(max_tries):
                t0 = time.monotonic()

                try:
                    res = provider_manager.call_provider(
                        prov,
                        mod,
                        ctx,
                        int(routing.get("timeout_ms", 14000)),
                    )

                    latency_ms = int((time.monotonic() - t0) * 1000)
                    provider_manager.circuits.record_success(ckey)

                    in_tok = int(res.get("input_tokens", 0))
                    out_tok = int(res.get("output_tokens", 0))
                    cost = compute_token_cost(mod, in_tok, out_tok)

                    fb_used = idx > 0 or skip_primary or prov == "mock"

                    update_active_models(
                        active_model=mod,
                        primary_model=routing["primary_model"],
                        fallback_model=routing["fallback_model"],
                        increment_fallback=fb_used,
                    )

                    db.record_ai_usage(
                        {
                            "user_id": user["user_id"],
                            "user_email": user["email"],
                            "username": user["username"],
                            "provider": prov,
                            "model": mod,
                            "task_type": "text",
                            "input_tokens": in_tok,
                            "output_tokens": out_tok,
                            "total_tokens": in_tok + out_tok,
                            "cost": cost,
                            "latency_ms": latency_ms,
                            "success": True,
                            "retry_count": total_retries,
                            "switched_from_model": switched_from if fb_used else None,
                            "fallback_used": fb_used,
                            "request_id": request_id,
                        }
                    )

                    return {
                        "answer": res["answer"],
                        "suggestion": res["suggestion"],
                        "has_enough_data": res["has_enough_data"],
                        "missing_information": res["missing_information"],
                        "request_id": request_id,
                        "provider": prov,
                        "model": mod,
                        "fallback_used": fb_used,
                        "fallback_reason": fallback_reason if fb_used else None,
                        "latency_ms": latency_ms,
                        "input_tokens": in_tok,
                        "output_tokens": out_tok,
                        "cost": cost,
                        "stockfish_hint": ctx.get("bestmove_san") or ctx.get("bestmove_uci"),
                    }

                except ProviderError as err:
                    latency_ms = int((time.monotonic() - t0) * 1000)
                    last_err = err
                    fallback_reason = err.message
                    switched_from = switched_from or mod

                    db.record_ai_usage(
                        {
                            "user_id": user["user_id"],
                            "user_email": user["email"],
                            "username": user["username"],
                            "provider": prov,
                            "model": mod,
                            "task_type": "text",
                            "input_tokens": 0,
                            "output_tokens": 0,
                            "total_tokens": 0,
                            "cost": 0.0,
                            "latency_ms": latency_ms,
                            "success": False,
                            "error_kind": err.kind,
                            "retry_count": attempt,
                            "fallback_used": idx > 0,
                            "request_id": request_id,
                        }
                    )

                    provider_manager.circuits.record_failure(
                        ckey,
                        err.message,
                        int(routing.get("circuit_breaker_threshold", 3)),
                        int(routing.get("circuit_breaker_cooldown_ms", 45000)),
                    )

                    if err.kind in ("rate_limit", "provider_unavailable") or not err.retryable:
                        break

                    total_retries += 1

        if last_err:
            raise last_err

        raise ProviderError(
            "provider_unavailable",
            "Не вдалося отримати відповідь від AI.",
            503,
            True,
        )


ai_gateway = AIGateway()


class ChessOrchestrator:
    def prepare_context(
        self,
        *,
        fen: str,
        level: str,
        question: str,
        mode: str,
        moves: list[dict[str, Any]] | None = None,
        depth: int = 10,
        simulate_error: str = "none",
        request_id: str = "-",
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        board = ChessBoard(fen)
        eval_snap = evaluate_position(fen, depth=depth, multi_pv=1, request_id=request_id)
        best_uci = eval_snap.get("bestmove")
        best_san = board.uci_to_san(best_uci) if best_uci else None
        eval_cp = int(round(eval_snap["evaluation"] * 100)) if eval_snap.get("evaluation") is not None else None

        # Зберігаємо останні 12 ходів у SAN або UCI форматі для контексту підказки.
        move_history = [str(m.get("san") or m.get("uci")) for m in (moves or [])[-12:]]
        legal_sample = [board.move_to_san(m) for m in board.legal_moves()[:10]]

        ctx = {
            "fen": fen,
            "side_to_move": board.current_turn_name(),
            "level": level,
            "mode": mode,
            "question": question,
            "bestmove_uci": best_uci,
            "bestmove_san": best_san,
            "eval_cp": eval_cp,
            "mate": eval_snap.get("mate"),
            "move_history": move_history,
            "legal_sample": legal_sample,
            "simulate_error": simulate_error,
        }
        return ctx, eval_snap


orchestrator = ChessOrchestrator()


class ChessService:
    def generate_hint(
        self,
        game: dict[str, Any],
        *,
        request_id: str = "-",
    ) -> dict[str, Any]:
        ctx, eval_snap = orchestrator.prepare_context(
            fen=game["fen"],
            level=game.get("level", "intermediate"),
            question="Дай тактичну або позиційну підказку для поточного ходу і поясни, чому вона сильна.",
            mode="hint",
            moves=game.get("moves", []),
            depth=10,
            request_id=request_id,
        )
        if eval_snap.get("source") != "stockfish-19-local":
            raise ProviderError(
                "stockfish_unavailable",
                "Локальний Stockfish недоступний. Перевірте встановлення рушія та спробуйте ще раз.",
                503,
                True,
            )

        best_uci = eval_snap.get("bestmove")
        hint_move = None
        if best_uci and len(best_uci) >= 4:
            hint_move = {
                "from": best_uci[:2],
                "to": best_uci[2:4],
                "uci": best_uci,
                "san": ctx.get("bestmove_san"),
            }
        best_san = ctx.get("bestmove_san")
        evaluation = eval_snap.get("evaluation")
        mate = eval_snap.get("mate")
        if mate is not None:
            advantage = "білим" if mate > 0 else "чорним"
            eval_text = f"мат у {abs(mate)} на користь {advantage}"
        elif evaluation is not None:
            advantage = "білим" if evaluation > 0 else "чорним" if evaluation < 0 else "обом сторонам однаково"
            eval_text = f"{abs(evaluation):.2f} п. на користь {advantage}"
        else:
            eval_text = "оцінка недоступна"

        move_text = best_san or best_uci or "ходу не знайдено"
        coach = {
            "answer": (
                f"Stockfish 19 проаналізував позицію на глибині {eval_snap.get('depth') or 0}. "
                f"Оцінка: {eval_text}. Найкраще продовження за рушієм: {move_text}."
            ),
            "suggestion": f"Розгляньте хід {move_text}." if best_san or best_uci else "У цій позиції немає доступного ходу.",
            "request_id": request_id,
            "has_enough_data": True,
            "missing_information": [],
            "provider": "stockfish",
            "model": "Stockfish 19",
            "fallback_used": False,
            "latency_ms": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cost": 0.0,
            "stockfish_hint": best_san or best_uci,
        }
        return {
            "hint_move": hint_move,
            "engine_eval": {
                "evaluation": eval_snap.get("evaluation"),
                "mate": eval_snap.get("mate"),
                "bestmove": best_uci,
                "depth": eval_snap.get("depth"),
                "source": eval_snap.get("source"),
            },
            "coach": coach,
        }

    def explain_position(
        self,
        *,
        fen: str,
        level: str,
        question: str,
        moves: list[dict[str, Any]],
        user: dict[str, Any],
        auto_fallback: bool = True,
        simulate_error: str = "none",
        request_id: str = "-",
    ) -> dict[str, Any]:
        ctx, _ = orchestrator.prepare_context(
            fen=fen,
            level=level,
            question=question,
            mode="explain",
            moves=moves,
            depth=10,
            simulate_error=simulate_error,
            request_id=request_id,
        )
        return ai_gateway.generate_coach_response(ctx, user=user, auto_fallback=auto_fallback, request_id=request_id)

    def transcribe_audio(self, *, audio_base64: str, mime_type: str, user: dict[str, Any], request_id: str) -> dict[str, Any]:
        t0 = time.monotonic()
        api_key = get_gemini_api_key()
        if not api_key:
            raise ProviderError("auth_error", "GEMINI_API_KEY не налаштовано для STT.", 401, False)
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_STT_MODEL}:generateContent"
        body = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": "Транскрибуй голосове запитання шахіста українською мовою. Поверни лише текст."},
                        {"inlineData": {"mimeType": mime_type or "audio/webm", "data": audio_base64}},
                    ],
                }
            ]
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "x-goog-api-key": api_key, "User-Agent": "aistudio-build"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        parts = (((data.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
        text = "".join(str(p.get("text") or "") for p in parts).strip()
        lat = int((time.monotonic() - t0) * 1000)
        db.record_ai_usage(
            {
                "user_id": user["user_id"],
                "user_email": user["email"],
                "username": user["username"],
                "provider": "gemini",
                "model": GEMINI_STT_MODEL,
                "task_type": "stt",
                "input_tokens": 120,
                "output_tokens": max(10, len(text) // 4),
                "total_tokens": 120 + max(10, len(text) // 4),
                "cost": compute_token_cost(GEMINI_STT_MODEL, 120, max(10, len(text) // 4)),
                "latency_ms": lat,
                "success": True,
                "request_id": request_id,
            }
        )
        return {"text": text, "request_id": request_id, "provider": "gemini", "model": GEMINI_STT_MODEL, "latency_ms": lat}

    def speak_text(self, *, text: str, user: dict[str, Any], request_id: str) -> dict[str, Any]:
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
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_TTS_MODEL}:generateContent"
            body = {
                "contents": [{"role": "user", "parts": [{"text": text}]}],
                "generationConfig": {"responseModalities": ["AUDIO"]},
            }
            req = urllib.request.Request(
                url,
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json", "x-goog-api-key": api_key, "User-Agent": "aistudio-build"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            parts = (((data.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
            audio_b64 = None
            mime = "audio/wav"
            for p in parts:
                inline = p.get("inlineData")
                if inline and inline.get("data"):
                    audio_b64 = inline["data"]
                    mime = inline.get("mimeType") or mime
                    break
            lat = int((time.monotonic() - t0) * 1000)
            return {
                "audio_base64": audio_b64,
                "mime_type": mime,
                "fallback_tts": audio_b64 is None,
                "text": text,
                "request_id": request_id,
                "provider": "gemini" if audio_b64 else "browser",
                "model": GEMINI_TTS_MODEL,
                "latency_ms": lat,
            }
        except Exception:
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


chess_service = ChessService()
