from __future__ import annotations

import re
import time
from typing import Any

from ..config import compute_token_cost
from ..database import db
from ..telemetry import update_active_models
from .errors import ProviderError
from .prompts import PROMPT_VERSION
from .providers import provider_manager


MOVE_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9])"
    r"([KQRBN]?[a-h]?[1-8]?x?[a-h][1-8](?:=[QRBN])?[+#]?"
    r"|O-O-O|O-O|0-0-0|0-0"
    r"|[a-h][1-8][a-h][1-8][qrbn]?)"
    r"(?![A-Za-z0-9])"
)

def validate_coach_suggestion(res: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    legal_san = set(ctx.get("legal_moves_san") or [])
    legal_uci = set(ctx.get("legal_moves_uci") or [])

    best_move = ctx.get("bestmove_san") or ctx.get("bestmove_uci") or ""
    suggestion_text = str(res.get("suggestion") or "").strip()

    candidates = MOVE_TOKEN_RE.findall(suggestion_text)

    normalized_candidates = []

    for candidate in candidates:
        candidate = candidate.replace("0-0-0", "O-O-O")
        candidate = candidate.replace("0-0", "O-O")
        normalized_candidates.append(candidate)

    candidates = normalized_candidates

    legal_found = [
        move for move in candidates
        if move in legal_san or move in legal_uci
    ]

    invalid_found = [
        move for move in candidates
        if move not in legal_san and move not in legal_uci
    ]

    if best_move and (invalid_found or not legal_found):
        suggestion_text = (
            f"Розгляньте перевірений легальний хід "
            f"{best_move} (рекомендація Stockfish)."
        )
        suggestion_valid = False
        matches_stockfish = True
    else:
        suggestion_valid = bool(legal_found)
        matches_stockfish = bool(best_move and best_move in legal_found)

    return {
        **res,
        "suggestion": suggestion_text,
        "suggestion_valid": suggestion_valid,
        "matches_stockfish": matches_stockfish,
    }
class AIGateway:

    def generate_coach_response(
        self,
        ctx: dict[str, Any],
        *,
        user: dict[str, Any],
        auto_fallback: bool = True,
        request_id: str = "-",


    ) -> dict[str, Any]:
        total_retries = 0
        last_err: ProviderError | None = None
        quotas = db.get_quotas()
        q_status = db.get_quota_status()
        routing = db.get_routing_config()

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
            if not auto_fallback or not routing.get("allow_local_fallback", True):
                raise ProviderError("budget_exceeded", msg, 429, False)
            chain = [("mock", "chessmind-mock")]
            switched_from = routing["primary_model"]
            fallback_reason = msg
            skip_primary = True
        else:
            caps = {c["name"]: c for c in provider_manager.list_capabilities()}
            primary = routing["primary_model"]
            fallback = routing["fallback_model"]
            primary_tok_today = db.get_model_tokens_today(primary)
            skip_primary = primary_tok_today >= int(quotas.get("model_token_limit", 200000))

            chain = []
            if not skip_primary and caps.get(routing["primary_provider"], {}).get("configured"):
                chain.append((routing["primary_provider"], primary))

            if auto_fallback and routing.get("fallback_enabled", True):
                fb_p = routing["fallback_provider"]
                if caps.get(fb_p, {}).get("configured") and (fb_p, fallback) not in chain:
                    chain.append((fb_p, fallback))
                for sec in routing.get("secondary_fallbacks") or []:
                    sp, sm = sec.get("provider"), sec.get("model")
                    if sp and sm and caps.get(sp, {}).get("configured") and (sp, sm) not in chain:
                        chain.append((sp, sm))

            if auto_fallback and routing.get("allow_local_fallback", True):
                chain.append(("mock", "chessmind-mock"))

            if not chain:
                raise ProviderError("provider_unavailable", "Жодного активного AI-провайдера не налаштовано.", 503, True)

            switched_from = primary if skip_primary else None
            fallback_reason = f"Добовий ліміт токенів {primary} вичерпано" if skip_primary else None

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
                    res = validate_coach_suggestion(res, ctx)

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
                        "prompt_version": PROMPT_VERSION,
                        "suggestion_valid": res["suggestion_valid"],
                        "matches_stockfish": res["matches_stockfish"],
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
