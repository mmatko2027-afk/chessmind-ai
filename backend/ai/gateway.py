from __future__ import annotations

import re
import time
import uuid
import math
import json
from typing import Any

from ..config import MODEL_PRICING_PER_1M, compute_token_cost
from ..database import db
from ..telemetry import update_active_models
from .errors import ProviderError
from .prompts import PROMPT_VERSION
from .providers import provider_manager
SAN_MENTION_RE = re.compile(
    r"\b(?:"
    r"O-O-O|O-O|"
    r"[KQRBN][a-h]?[1-8]?x?[a-h][1-8][+#]?|"
    r"[a-h]x[a-h][1-8](?:=[QRBN])?[+#]?|"
    r"[a-h][18]=[QRBN][+#]?|"
    r"[a-h][1-8][+#]?"
    r")\b"
)

PAWN_MOVE_RE = re.compile(r"^[a-h][1-8][+#]?$")
BEST_CLAIM_RE = re.compile(r"(?:\b(?:best|strongest)\s+move(?:\s+is)?|найкращий\s+хід\s*(?:—|-)?)\s*(O-O(?:-O)?|[KQRBN]?[a-h]?[1-8]?x?[a-h][1-8](?:=[QRBN])?[+#]?|[a-h][1-8][a-h][1-8][qrbn]?)", re.IGNORECASE)
MATE_CLAIM_RE = re.compile(r"(?:\b(?:forced\s+)?mate\s+in\s+|мат\s+у\s+)(\d+)\b", re.IGNORECASE)


def is_unverified_move(
    move: str,
    allowed_san: set[str],
    context: str = "",
) -> bool:
    normalized = _normalize_move(move).rstrip("+#")

    if normalized in allowed_san:
        return False

    # Plain square coordinates are ambiguous unless the surrounding text
    # clearly presents one as a move to play.
    if PAWN_MOVE_RE.fullmatch(move):
        move_context = re.escape(move)
        return bool(
            re.search(
                rf"(?:зіграйте|хід|хідом|можна\s+зіграти)\s+{move_context}",
                context,
                re.IGNORECASE,
            )
        )

    return True
def _normalize_move(move: str) -> str:
    return move.strip().replace("0-0-0", "O-O-O").replace("0-0", "O-O")


def _canonical_legal_move(
    candidate: str,
    legal_san: list[str],
    legal_uci: list[str],
) -> str | None:
    normalized = _normalize_move(candidate)
    if not normalized:
        return None

    san_without_suffix = normalized.rstrip("+#")
    for san in legal_san:
        if san_without_suffix == _normalize_move(san).rstrip("+#"):
            return san

    normalized_uci = normalized.lower()
    for san, uci in zip(legal_san, legal_uci):
        if normalized_uci == uci.lower():
            return san
    return None


def validate_coach_suggestion(res: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    legal_san = list(ctx.get("legal_moves_san") or [])
    legal_uci = list(ctx.get("legal_moves_uci") or [])
    best_move = str(ctx.get("bestmove_san") or ctx.get("bestmove_uci") or "").strip()
    best_legal_move = _canonical_legal_move(best_move, legal_san, legal_uci) or best_move
    selected_move = _canonical_legal_move(str(res.get("suggested_move") or ""), legal_san, legal_uci)
    suggestion_text = str(res.get("suggestion") or "").strip()

    allowed_san = {
        _normalize_move(str(move)).rstrip("+#")
        for move in legal_san
    }

    for line in ctx.get("multipv_lines") or []:
        for move in line.get("pv_san") or []:
            allowed_san.add(_normalize_move(str(move)).rstrip("+#"))

    for move in ctx.get("move_history") or []:
        allowed_san.add(_normalize_move(str(move)).rstrip("+#"))
    last_eval = ctx.get("last_move_eval") or {}
    for move in (last_eval.get("san"), last_eval.get("bestmove_san")):
        if move:
            allowed_san.add(_normalize_move(str(move)).rstrip("+#"))

    answer_text = str(res.get("answer") or "")
    combined_text = answer_text + " " + suggestion_text
    source = ctx.get("evaluation_source", "unknown")
    analysis_claims: list[dict[str, Any]] = []
    for match in BEST_CLAIM_RE.finditer(combined_text):
        claimed = _canonical_legal_move(match.group(1), legal_san, legal_uci)
        multipv_moves = {
            _normalize_move(str(line.get("move_san") or "")).rstrip("+#")
            for line in ctx.get("multipv_lines") or []
        }
        is_supported = bool(
            source in ("stockfish", "cloud")
            and claimed
            and _normalize_move(claimed).rstrip("+#") in multipv_moves
        )
        analysis_claims.append({
            "type": "best_move",
            "claim": match.group(1),
            "supported": is_supported,
            "source": source,
        })
    for match in MATE_CLAIM_RE.finditer(combined_text):
        claimed_plies = int(match.group(1))
        engine_mate = ctx.get("mate")
        supported = source in ("stockfish", "cloud") and engine_mate is not None and abs(int(engine_mate)) == claimed_plies
        analysis_claims.append({
            "type": "mate_distance",
            "claim": match.group(0),
            "supported": supported,
            "source": source,
        })
    unverified_moves = []

    for match in SAN_MENTION_RE.finditer(combined_text):
        move = match.group(0)
        normalized = _normalize_move(move).rstrip("+#")

        context_start = max(0, match.start() - 24)
        context_end = match.end() + 24
        if (
            is_unverified_move(
                move,
                allowed_san,
                combined_text[context_start:context_end],
            )
            and normalized not in unverified_moves
        ):
            unverified_moves.append(normalized)

    if selected_move is None:
        suggestion_valid = False
        if best_legal_move:
            suggestion_text = (
                f"Розгляньте перевірений легальний хід "
                f"{best_legal_move} (рекомендація Stockfish)."
            )
            selected_move = best_legal_move
    else:
        suggestion_valid = True

    if not suggestion_valid:
        selected_move = None
        suggestion_text = "No verified legal move recommendation is available for this position."

    matches_stockfish = bool(
        ctx.get("evaluation_source") == "stockfish"
        and
        selected_move
        and best_legal_move
        and _normalize_move(selected_move).rstrip("+#")
        == _normalize_move(best_legal_move).rstrip("+#")
    )

    answer_out = str(res.get("answer") or "")
    if unverified_moves:
        suggestion_valid = False
        selected_move = None
        matches_stockfish = False
        suggestion_text = "No verified legal move recommendation is available for this position."
    if not suggestion_valid:
        answer_out = "I could not verify a legal move recommendation for this position."
    if unverified_moves and suggestion_valid and (selected_move or best_legal_move):
        answer_out = (
            f"{answer_out} (Увага: згадані ходи "
            f"{', '.join(unverified_moves)} не підтверджені в цій позиції. "
            f"Перефразуйте відповідь або вкажіть перевірений легальний хід "
            f"{selected_move or best_legal_move}.)"
        ).strip()

    return {
        **res,
        "suggestion": suggestion_text,
        "suggested_move": selected_move or "",
        "suggestion_valid": suggestion_valid,
        "matches_stockfish": matches_stockfish,
        "answer_moves_valid": len(unverified_moves) == 0,
        "unverified_moves": unverified_moves,
        "analysis_claims": analysis_claims,
        "explanation_verification": (
            "contains_unverified_concrete_claims"
            if any(not item["supported"] for item in analysis_claims)
            else "engine_supported_claims_only"
            if analysis_claims
            else "unverified_natural_language"
        ),
        "answer": answer_out,
    }
class AIGateway:
    
    def ensure_quota_available(
        self,
        user_id: str,
        allow_fallback: bool = False,

    ) -> tuple[bool, str | None]:
        quotas = db.get_quotas()
        q_status = db.get_quota_status()
        u_status = db.get_user_quota_status(user_id)

        daily_exhausted = (
            q_status["daily_requests_remaining"] <= 0
            or q_status["daily_budget_remaining"] <= 0
        )

        monthly_exhausted = (
            q_status["monthly_requests_remaining"] <= 0
            or q_status["monthly_budget_remaining"] <= 0
        )
        if u_status["daily_requests_remaining"] <= 0 or u_status["daily_budget_remaining"] <= 0:
            return False, "Досягнуто ваш денний персональний ліміт AI-запитів або бюджету."

        if daily_exhausted:
            return False, "Досягнуто денний глобальний ліміт AI-запитів або бюджету."

        if monthly_exhausted:
            return False, "Досягнуто місячний глобальний ліміт AI-запитів або бюджету."

        return True, None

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
        routing = db.get_routing_config()

        quota_ok, quota_msg = self.ensure_quota_available(
            user["user_id"],
            allow_fallback=auto_fallback,
        )

        if not quota_ok:
            msg = quota_msg or "Досягнуто ліміт AI-запитів або бюджету."

            if not auto_fallback:
                raise ProviderError("budget_exceeded", msg, 429, False)

            if not routing.get("allow_local_fallback", True):
                raise ProviderError("budget_exceeded", msg, 429, False)

            chain = [("mock", "chessmind-mock")]
            switched_from = routing["primary_model"]
            fallback_reason = msg
            skip_primary = True
        else:
            caps = {c["name"]: c for c in provider_manager.list_capabilities()}
            primary = routing["primary_model"]
            fallback = routing["fallback_model"]
            if not auto_fallback and routing["primary_provider"] != "gemini":
                raise ProviderError(
                    "provider_unavailable",
                    "Evaluation потребує Gemini, але основним провайдером налаштовано інший сервіс.",
                    503,
                    False,
                )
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

            if prov != "mock" and mod not in MODEL_PRICING_PER_1M:
                last_err = ProviderError(
                    "model_pricing_unconfigured",
                    f"No pricing is configured for model {mod}; provider call was not made.",
                    503,
                    False,
                )
                fallback_reason = last_err.message
                switched_from = switched_from or mod
                continue

            if prov != "mock" and not provider_manager.circuits.can_attempt(ckey):
                fallback_reason = fallback_reason or f"Circuit open для {ckey}"
                switched_from = switched_from or mod
                last_err = ProviderError(
                    "provider_unavailable",
                    f"Circuit open для {ckey}",
                    503,
                    True,
                )
                continue

            max_tries = 1 if prov == "mock" else 1 + int(routing.get("max_retries", 1))

            for attempt in range(max_tries):
                operation_id = uuid.uuid4().hex
                reservation_id = f"{operation_id}:{prov}:{mod}:{attempt}"
                reserved, reserve_message = (
                    (True, None) if prov == "mock" else
                    db.reserve_ai_quota(user["user_id"], reservation_id)
                )
                if not reserved:
                    raise ProviderError("budget_exceeded", reserve_message or "AI quota exceeded.", 429, False)
                t0 = time.monotonic()
                provider_response: dict[str, Any] | None = None
                settlement_started = False

                try:
                    provider_response = provider_manager.call_provider(
                        prov,
                        mod,
                        ctx,
                        int(routing.get("timeout_ms", 14000)),
                    )
                    res = provider_response
                    res = validate_coach_suggestion(res, ctx)

                    latency_ms = int((time.monotonic() - t0) * 1000)
                    provider_manager.circuits.record_success(ckey)

                    in_tok = int(res.get("input_tokens", 0))
                    out_tok = int(res.get("output_tokens", 0))
                    usage_basis = "provider" if res.get("tokens_reported") is True else "estimated"
                    if usage_basis == "estimated" and prov != "mock":
                        in_tok = max(in_tok, math.ceil(len(json.dumps(ctx, ensure_ascii=False)) / 2))
                        out_tok = max(out_tok, math.ceil((len(str(res.get("answer") or "")) + len(str(res.get("suggestion") or ""))) / 2))
                    cost = compute_token_cost(mod, in_tok, out_tok, task_type="text")

                    fb_used = idx > 0 or skip_primary or prov == "mock"

                    update_active_models(
                        active_model=mod,
                        primary_model=routing["primary_model"],
                        fallback_model=routing["fallback_model"],
                        increment_fallback=fb_used,
                    )

                    settlement_started = True
                    db.record_ai_usage(
                        {
                            "id": reservation_id,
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
                            "usage_basis": "not_billable" if prov == "mock" else usage_basis,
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
                        "suggested_move": res["suggested_move"],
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
                        "usage_basis": "not_billable" if prov == "mock" else usage_basis,
                        "stockfish_hint": ctx.get("bestmove_san") or ctx.get("bestmove_uci"),
                        "evaluation_source": ctx.get("evaluation_source", "unknown"),
                        "analysis_claims": res["analysis_claims"],
                        "explanation_verification": res["explanation_verification"],
                        "prompt_version": PROMPT_VERSION,
                        "suggestion_valid": res["suggestion_valid"],
                        "matches_stockfish": res["matches_stockfish"],
                        "answer_moves_valid": res["answer_moves_valid"],
                        "unverified_moves": res["unverified_moves"],
                    }

                except ProviderError as err:
                    latency_ms = int((time.monotonic() - t0) * 1000)
                    last_err = err
                    fallback_reason = err.message
                    switched_from = switched_from or mod

                    db.record_ai_usage(
                        {
                            "id": reservation_id,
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

                    if (ctx.get("simulate_error") or "none") == "none":
                        provider_manager.circuits.record_failure(
                            ckey,
                            err.message,
                            int(routing.get("circuit_breaker_threshold", 3)),
                            int(routing.get("circuit_breaker_cooldown_ms", 45000)),
                        )

                    if err.kind in ("rate_limit", "provider_unavailable") or not err.retryable:
                        break

                    total_retries += 1
                except Exception:
                    if provider_response is None and not settlement_started:
                        db.release_ai_quota(reservation_id, user["user_id"])
                    elif provider_response is not None and not settlement_started:
                        in_tok = int(provider_response.get("input_tokens", 0))
                        out_tok = int(provider_response.get("output_tokens", 0))
                        usage_basis = "provider" if provider_response.get("tokens_reported") is True else "estimated"
                        if usage_basis == "estimated" and prov != "mock":
                            in_tok = max(in_tok, math.ceil(len(json.dumps(ctx, ensure_ascii=False)) / 2))
                            out_tok = max(out_tok, math.ceil((len(str(provider_response.get("answer") or "")) + len(str(provider_response.get("suggestion") or ""))) / 2))
                        cost = compute_token_cost(mod, in_tok, out_tok, task_type="text")
                        db.record_ai_usage({
                            "id": reservation_id,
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
                            "usage_basis": usage_basis,
                            "success": False,
                            "error_kind": "response_validation_error",
                            "request_id": request_id,
                        })
                    raise

        if last_err:
            raise last_err

        raise ProviderError(
            "provider_unavailable",
            "Не вдалося отримати відповідь від AI.",
            503,
            True,
        )

    def run_speech_task(
        self,
        *,
        user: dict[str, Any],
        task_type: str,
        model: str,
        request_id: str,
        call_fn,
    ) -> dict[str, Any]:
        ok, msg = self.ensure_quota_available(user["user_id"])
        if not ok:
            raise ProviderError("budget_exceeded", msg or "AI-квоту вичерпано.", 429, False)
        if model not in MODEL_PRICING_PER_1M:
            raise ProviderError("model_pricing_unconfigured", f"No pricing is configured for model {model}; provider call was not made.", 503, False)
        ckey = f"gemini:{model}"
        if not provider_manager.circuits.can_attempt(ckey):
            raise ProviderError("provider_unavailable", f"Circuit open для {ckey}", 503, True)
        routing = db.get_routing_config()
        reservation_id = uuid.uuid4().hex
        reserved, reserve_message = db.reserve_ai_quota(user["user_id"], reservation_id)
        if not reserved:
            raise ProviderError("budget_exceeded", reserve_message or "AI quota exceeded.", 429, False)
        t0 = time.monotonic()
        payload: dict[str, Any] | None = None
        settlement_started = False
        try:
            payload = call_fn()
            latency_ms = int((time.monotonic() - t0) * 1000)
            provider_manager.circuits.record_success(ckey)
            in_tok = int(payload.get("input_tokens") or 0)
            out_tok = int(payload.get("output_tokens") or 0)
            usage_basis = payload.get("usage_basis") or ("provider" if payload.get("tokens_reported") is True else "estimated")
            settlement_started = True
            db.record_ai_usage(
                {
                    "id": reservation_id,
                    "user_id": user["user_id"],
                    "user_email": user["email"],
                    "username": user["username"],
                    "provider": "gemini",
                    "model": model,
                    "task_type": task_type,
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                    "total_tokens": in_tok + out_tok,
                    "cost": compute_token_cost(model, in_tok, out_tok, task_type=task_type),
                    "usage_basis": usage_basis,
                    "latency_ms": latency_ms,
                    "success": True,
                    "request_id": request_id,
                }
            )
            return {**payload, "usage_basis": usage_basis, "latency_ms": latency_ms}
        except ProviderError as err:
            latency_ms = int((time.monotonic() - t0) * 1000)
            provider_manager.circuits.record_failure(
                ckey,
                err.message,
                int(routing.get("circuit_breaker_threshold", 3)),
                int(routing.get("circuit_breaker_cooldown_ms", 45000)),
            )
            db.record_ai_usage(
                {
                    "id": reservation_id,
                    "user_id": user["user_id"],
                    "user_email": user["email"],
                    "username": user["username"],
                    "provider": "gemini",
                    "model": model,
                    "task_type": task_type,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "total_tokens": 0,
                    "cost": 0.0,
                    "latency_ms": latency_ms,
                    "success": False,
                    "error_kind": err.kind,
                    "request_id": request_id,
                }
            )
            raise
        except Exception:
            if payload is None and not settlement_started:
                db.release_ai_quota(reservation_id, user["user_id"])
            elif payload is not None and not settlement_started:
                in_tok = int(payload.get("input_tokens") or 0)
                out_tok = int(payload.get("output_tokens") or 0)
                cost = compute_token_cost(model, in_tok, out_tok, task_type=task_type)
                db.record_ai_usage({
                    "id": reservation_id,
                    "user_id": user["user_id"],
                    "user_email": user["email"],
                    "username": user["username"],
                    "provider": "gemini",
                    "model": model,
                    "task_type": task_type,
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                    "total_tokens": in_tok + out_tok,
                    "cost": cost,
                    "usage_basis": payload.get("usage_basis", "estimated"),
                    "latency_ms": int((time.monotonic() - t0) * 1000),
                    "success": False,
                    "error_kind": "usage_settlement_error",
                    "request_id": request_id,
                })
            raise
ai_gateway = AIGateway()
