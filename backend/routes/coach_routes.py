from __future__ import annotations

from typing import Any

from ..ai_gateway import ProviderError, chess_service
from ..database import db
MAX_QUESTION_CHARS = 1000
MAX_HISTORY_ITEMS = 12
MAX_HISTORY_TEXT_CHARS = 6000


def _validated_conversation_history(value: Any) -> list[dict[str, str]]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_HISTORY_ITEMS:
        raise ValueError("conversation_history must be a list of at most 12 messages.")
    history: list[dict[str, str]] = []
    total_chars = 0
    for item in value:
        if not isinstance(item, dict) or set(item) - {"role", "text"}:
            raise ValueError("Each conversation_history item must contain only role and text.")
        role, text = item.get("role"), item.get("text")
        if role not in ("user", "assistant") or not isinstance(text, str) or not text.strip():
            raise ValueError("Each conversation_history item needs a user/assistant role and non-empty text.")
        total_chars += len(text)
        if len(text) > 1000 or total_chars > MAX_HISTORY_TEXT_CHARS:
            raise ValueError("conversation_history exceeds the text limit.")
        history.append({"role": role, "text": text})
    return history
MAX_SPEAK_CHARS = 1500
MAX_AUDIO_B64_CHARS = 2_000_000
MAX_HISTORY_PAIRS = 3

def handle_coach_routes(handler, method: str, path: str, qs: dict[str, list[str]], user: dict[str, Any] | None, req_id: str) -> bool:
    if path == "/api/coach/hint" and method == "POST":
        body = handler._read_json()
        gid = str(body.get("game_id") or "").strip()
        g = db.get_game(gid)
        if not g:
            handler._send_error(404, "game_not_found", "Активну партію не знайдено.", req_id)
            return True
        if user["role"] != "admin" and g["owner_id"] != user["user_id"]:
            handler._send_error(403, "forbidden", "Доступ до чужої партії заборонено.", req_id)
            return True
        try:
            hint_res = chess_service.generate_hint(g, request_id=req_id)
            handler._send_json(200, hint_res, request_id=req_id)
        except ProviderError as pe:
            handler._send_error(pe.status_code, pe.kind, pe.message, req_id, retryable=pe.retryable)
        return True
    if path == "/api/coach/explain" and method == "POST":
        body = handler._read_json()
        gid = str(body.get("game_id") or "").strip()
        question = str(body.get("question") or "").strip()
        if not question:
            handler._send_error(422, "validation_error", "Введіть запитання для тренера.", req_id)
            return True
        
        if len(question) > MAX_QUESTION_CHARS:
                handler._send_error(
                    422,
                    "validation_error",
                    f"Запитання занадто довге (максимум {MAX_QUESTION_CHARS} символів).",
                    req_id
                )
                return True
        is_admin = user.get("role") == "admin"
        auto_fb = bool(body.get("auto_fallback", True)) if is_admin else True
        sim_err = str(body.get("simulate_error") or "none")
        if sim_err != "none" and not is_admin:
            handler._send_error(403, "forbidden", "Симуляція збоїв доступна лише адміністратору.", req_id)
            return True
        g = db.get_game(gid) if gid else None
        
        if g and user["role"] != "admin" and g["owner_id"] != user["user_id"]:
            handler._send_error(403, "forbidden", "Доступ до чужої партії заборонено.", req_id)
            return True
        
        fen = g["fen"] if g else str(body.get("position") or "")
        if not fen or fen == "current":
            fen = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
        level = g["level"] if g else str(user.get("recommended_level") or "intermediate")
        moves = g.get("moves", []) if g else []
        try:
            history = _validated_conversation_history(body.get("conversation_history"))
            res = chess_service.explain_position(
                fen=fen,
                level=level,
                question=question,
                moves=moves,
                initial_fen=g.get("initial_fen") if g else None,
                conversation_history=history,
                user=user,
                auto_fallback=auto_fb,
                simulate_error=sim_err,
                request_id=req_id,
            )
            handler._send_json(200, res, request_id=req_id)
        except ValueError as exc:
            handler._send_error(422, "validation_error", str(exc), req_id)
        except ProviderError as pe:
            handler._send_error(pe.status_code, pe.kind, pe.message, req_id, retryable=pe.retryable)
        return True
    if path == "/api/coach/transcribe" and method == "POST":
        body = handler._read_json()
        audio_b64 = str(body.get("audio_base64") or "").strip()
        mime = str(body.get("mime_type") or "audio/webm")
        if not audio_b64:
            handler._send_error(422, "validation_error", "Потрібно передати audio_base64.", req_id)
            return True

        if len(audio_b64) > MAX_AUDIO_B64_CHARS:
            handler._send_error(422, "validation_error", "Аудіофайл занадто великий.", req_id)
            return True
        try:
            res = chess_service.transcribe_audio(
                audio_base64=audio_b64, mime_type=mime, user=user, request_id=req_id
            )
            handler._send_json(200, res, request_id=req_id)
        except ProviderError as pe:
            handler._send_error(pe.status_code, pe.kind, pe.message, req_id, retryable=pe.retryable)
        return True
    if path == "/api/coach/speak" and method == "POST":
        body = handler._read_json()
        text = str(body.get("text") or "").strip()
        if not text:
            handler._send_error(422, "validation_error", "Потрібно передати text.", req_id)
            return True
        if len(text) > MAX_SPEAK_CHARS:
            handler._send_error(422, "validation_error", f"Текст для озвучення занадто довгий (максимум {MAX_SPEAK_CHARS} символів).", req_id)
            return True
        try:
            res = chess_service.speak_text(text=text, user=user, request_id=req_id)
            handler._send_json(200, res, request_id=req_id)
        except ProviderError as pe:
            handler._send_error(pe.status_code, pe.kind, pe.message, req_id, retryable=pe.retryable)
        return True
    return False
