from __future__ import annotations

import json
import hmac
import queue
import re
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn
from typing import Any

from .ai_gateway import ProviderError, ai_gateway, chess_service, provider_manager
from .analysis_service import game_analysis_service, player_stats_service
from .auth import (
    authenticate_request,
    build_google_oauth_start,
    clear_session_cookies,
    exchange_google_oauth_callback,
    hash_password,
    hash_token,
    issue_session,
    parse_cookies,
    verify_admin_secret_or_claim,
    verify_csrf_origin,
    verify_password,
)
from .chess_core import ChessBoard
from .config import (
    AI_RESERVATION_CLEANUP_INTERVAL_SECONDS,
    AI_RESERVATION_TTL_SECONDS,
    AUDIT_RETENTION_DAYS,
    FALLBACK_TEXT_MODEL,
    GEMINI_STT_MODEL,
    GEMINI_TTS_MODEL,
    GEMINI_VOICE_MODEL,
    INTERNAL_BRIDGE_SECRET,
    MODEL_PRICING_PER_1M,
    PRIMARY_ADMIN_EMAIL,
    PRIMARY_ADMIN_NAME,
    PRIMARY_TEXT_MODEL,
    PYTHON_BACKEND_HOST,
    PYTHON_BACKEND_PORT,
    REFRESH_COOKIE_NAME,
    compute_token_cost,
    compute_live_voice_cost,
    get_admin_login_secret,
    get_gemini_api_key,
    get_jwt_secret,
)
from .database import db
from .game_service import apply_player_move, create_game, resign_game, serialize_game
from .pdf_service import generate_game_pdf, generate_player_stats_pdf
from .routes import handle_admin_routes, handle_auth_routes, handle_coach_routes, handle_game_routes, handle_stats_routes
from .telemetry import (
    STARTED_AT,
    clear_telemetry_logs,
    emit_telemetry,
    get_runtime_metrics,
    get_telemetry_logs,
    set_shutdown_event,
    record_http_metric,
    register_sse_client,
    unregister_sse_client,
    update_active_models,
)

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class ChessMindHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        # Keep stdout clean; telemetry handles structured logging
        return

    def _headers_dict(self) -> dict[str, str]:
        return {k.lower(): v for k, v in self.headers.items()}

    def _is_https(self) -> bool:
        proto = (self.headers.get("x-forwarded-proto") or "").lower()
        return proto == "https"

    def _read_json(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("content-length") or "0")
        except ValueError:
            return {}
        if length <= 0:
            return {}
        raw = self.rfile.read(min(length, 15 * 1024 * 1024))
        self._body_drained = True
        try:
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}
    def _drain_unread_body(self) -> None:
        if getattr(self, "_body_drained", False):
            return

        self._body_drained = True

        try:
            length = int(self.headers.get("content-length") or "0")
        except ValueError:
            length = 0

        if length <= 0:
            return

        if length > 15 * 1024 * 1024:
            self.close_connection = True
            return

        remaining = length

        while remaining > 0:
            chunk = self.rfile.read(min(remaining, 65536))

            if not chunk:
                self.close_connection = True
                break

            remaining -= len(chunk)

    def _send_json(
        self,
        status: int,
        payload: Any,
        *,
        request_id: str,
        cookies: list[str] | None = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Request-ID", request_id)
        for c in cookies or []:
            self.send_header("Set-Cookie", c)
        self.end_headers()
        self.wfile.write(body)

    def _send_error(
        self,
        status: int,
        kind: str,
        message: str,
        request_id: str,
        *,
        retryable: bool = False,
    ) -> None:
        self._drain_unread_body()
        self._send_json(
            status,
            {"error": {"kind": kind, "message": message, "retryable": retryable, "request_id": request_id}},
            request_id=request_id,
        )

    def _send_html(self, status: int, html_body: str, *, request_id: str, cookies: list[str] | None = None) -> None:
        body = html_body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Request-ID", request_id)
        for c in cookies or []:
            self.send_header("Set-Cookie", c)
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(
        self,
        status: int,
        data: bytes,
        *,
        content_type: str,
        disposition: str,
        request_id: str,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Disposition", disposition)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Request-ID", request_id)
        self.end_headers()
        self.wfile.write(data)
        self._body_drained = True
    
    def _dispatch(self, method: str) -> None:
        self._body_drained = False
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        headers = self._headers_dict()
        req_id = (headers.get("x-request-id") or "").strip() or str(uuid.uuid4())
        t0 = time.monotonic()
        status_holder = [200]

        orig_send_response = self.send_response

        def tracked_send_response(code: int, message: str | None = None) -> None:
            status_holder[0] = code
            orig_send_response(code, message)

        self.send_response = tracked_send_response  # type: ignore[method-assign]
        try:
            if path.startswith("/internal/"):
                provided_secret = headers.get("x-internal-secret", "")
                if not INTERNAL_BRIDGE_SECRET or not hmac.compare_digest(
                    provided_secret,
                    INTERNAL_BRIDGE_SECRET,
                ):
                    self._drain_unread_body()
                    self._send_error(
                        403,
                        "forbidden",
                        "Внутрішній мостовий запит відхилено.",
                        req_id,
                    )
                    return

            if not verify_csrf_origin(method, headers):
                self._drain_unread_body()
                self._send_error(403, "csrf_rejected", "Запит відхилено перевіркою CSRF Origin.", req_id)
                return

            user = authenticate_request(headers)

            # ---- Health ----
            if method == "GET" and path == "/health":
                has_gem = bool(get_gemini_api_key())
                rt = get_runtime_metrics()
                routing = db.get_routing_config()
                self._send_json(
                    200,
                    {
                        "status": "ok",
                        "version": "1.0.0-hybrid",
                        "backend": "python-3.11-sqlite",
                        "provider": routing["primary_provider"] if has_gem else "mock",
                        "model": rt["active_model"] if has_gem else "chessmind-mock",
                        "fallback_model": routing["fallback_model"],
                        "mode": "live" if has_gem else "mock",
                        "storage": "sqlite",
                        "extra": {
                            "chess_engine": "python-chess-core + chess.js",
                            "stockfish_api": "local-stockfish-19-wasm + lichess-fallback",
                            "maia_engine": "Adaptive Stockfish 19 (MultiPV softmax sampling)",
                            "voice_models": f"{GEMINI_VOICE_MODEL} + {GEMINI_STT_MODEL} + {GEMINI_TTS_MODEL}",
                        },
                        "uptime_s": int(time.time() - STARTED_AT),
                    },
                    request_id=req_id,
                )
                return

            # ---- Internal WS Bridge Routes ----
            if path == "/internal/ws/auth" and method == "GET":
                if not user:
                    self._send_error(401, "unauthorized", "Необхідна авторизація WebSocket.", req_id)
                    return
                game_id = (qs.get("game_id") or [None])[0]
                if game_id:
                    game = db.get_game(game_id)
                    if not game:
                        self._drain_unread_body()
                        self._send_error(404, "game_not_found", "Партію не знайдено.", req_id)
                        return
                    if user["role"] != "admin" and game["owner_id"] != user["user_id"]:
                        self._drain_unread_body()
                        self._send_error(403, "forbidden", "Немає доступу до цієї партії.", req_id)
                        return
                    self._send_json(200, {"user": user, "game": serialize_game(game)}, request_id=req_id)
                else:
                    self._send_json(200, {"user": user}, request_id=req_id)
                return

            if path == "/internal/ws/live/auth" and method == "GET":
                if not user:
                    self._send_error(
                        401,
                        "unauthorized",
                        "Необхідна авторизація голосового WebSocket.",
                        req_id,
                    )
                    return

                available, message = ai_gateway.ensure_quota_available(
                    user["user_id"],
                    allow_fallback=False,
                )

                if not available:
                    self._send_error(
                        429,
                        "budget_exceeded",
                        message or "Вичерпано ліміт AI-запитів.",
                        req_id,
                    )
                    return

                self._send_json(
                    200,
                    {"user": user},
                    request_id=req_id,
                )
                return

            if path == "/internal/ws/live/context" and method == "GET":
                if not user:
                    self._send_error(
                        401,
                        "unauthorized",
                        "Необхідна авторизація для контексту голосового WebSocket.",
                        req_id,
                    )
                    return
                game_id = (qs.get("game_id") or [None])[0]
                if not game_id:
                    self._send_error(
                        400,
                        "validation_error",
                        "game_id обов'язковий.",
                        req_id,
                    )
                    return
                game = db.get_game(game_id)
                if not game:
                    self._send_error(404, "game_not_found", "Партію не знайдено.", req_id)
                    return
                if user["role"] != "admin" and game["owner_id"] != user["user_id"]:
                    self._send_error(403, "forbidden", "Немає доступу до цієї партії.", req_id)
                    return

                engine_eval = game.get("engine_eval") or {}
                bestmove_uci = str(engine_eval.get("bestmove") or "").strip()
                bestmove_san = None
                if bestmove_uci:
                    try:
                        bestmove_san = ChessBoard(game["fen"]).uci_to_san(bestmove_uci)
                    except (KeyError, ValueError):
                        bestmove_san = None
                feedback = game.get("last_player_feedback") or {}
                self._send_json(
                    200,
                    {
                        "context": {
                            "fen": game["fen"],
                            "level": game["level"],
                            "last_mistake": feedback.get("note"),
                            "bestmove_san": bestmove_san,
                            "evaluation_source": engine_eval.get("source", "unknown"),
                            "evaluation": engine_eval.get("evaluation"),
                            "mate": engine_eval.get("mate"),
                        }
                    },
                    request_id=req_id,
                )
                return

            if path == "/internal/ws/live/reserve" and method == "POST":
                if not user:
                    self._send_error(401, "unauthorized", "Authentication required.", req_id)
                    return
                session_id = str(self._read_json().get("session_id") or "").strip()
                if not session_id:
                    self._send_error(400, "validation_error", "session_id is required.", req_id)
                    return
                if GEMINI_VOICE_MODEL not in MODEL_PRICING_PER_1M:
                    self._send_error(503, "model_pricing_unconfigured", "Live Voice pricing must be configured before provider usage.", req_id)
                    return
                reserved, message = db.reserve_ai_quota(user["user_id"], session_id)
                if not reserved:
                    self._send_error(429, "budget_exceeded", message or "AI quota exceeded.", req_id)
                    return
                self._send_json(200, {"reserved": True}, request_id=req_id)
                return

            if path == "/internal/ws/live/check" and method == "POST":
                if not user:
                    self._send_error(401, "unauthorized", "Authentication required.", req_id)
                    return
                body = self._read_json()
                session_id = str(body.get("session_id") or "").strip()
                usage = body.get("usageMetadata") or {}
                amount = compute_live_voice_cost(GEMINI_VOICE_MODEL,
                    input_audio_tokens=int(usage.get("input_audio_tokens") or 0),
                    input_text_tokens=int(usage.get("input_text_tokens") or 0),
                    output_audio_tokens=int(usage.get("output_audio_tokens") or 0),
                    output_text_tokens=int(usage.get("output_text_tokens") or 0),
                )
                budget = db.get_ai_reservation_budget(session_id, user["user_id"])
                # Stop further Live turns at the reservation boundary. The final
                # completed usage is still settled in full when the session closes.
                self._send_json(200, {"allowed": budget is not None and amount <= budget}, request_id=req_id)
                return

            if path == "/internal/ws/live/release" and method == "POST":
                if not user:
                    self._send_error(401, "unauthorized", "Authentication required.", req_id)
                    return
                session_id = str(self._read_json().get("session_id") or "").strip()
                if session_id:
                    db.release_ai_quota(session_id, user["user_id"])
                self._send_json(200, {"released": True}, request_id=req_id)
                return

            if path == "/internal/ws/live/usage" and method == "POST":
                if not user:
                    self._send_error(
                        401,
                        "unauthorized",
                        "Необхідна авторизація для запису використання голосового AI.",
                        req_id,
                    )
                    return

                body = self._read_json()
                session_id = str(body.get("session_id") or "").strip()
                if not session_id:
                    self._send_error(400, "validation_error", "session_id is required.", req_id)
                    return
                usage = body.get("usageMetadata") or {}
                usage_basis = body.get("usage_basis", "provider")
                if usage_basis not in ("provider", "estimated", "unavailable"):
                    self._send_error(400, "validation_error", "usage_basis must be provider, estimated, or unavailable.", req_id)
                    return

                input_audio_tokens = int(usage.get("input_audio_tokens") or 0)
                input_text_tokens = int(usage.get("input_text_tokens") or 0)
                output_audio_tokens = int(usage.get("output_audio_tokens") or 0)
                output_text_tokens = int(usage.get("output_text_tokens") or 0)
                input_tokens = input_audio_tokens + input_text_tokens
                output_tokens = output_audio_tokens + output_text_tokens

                reserved_budget = db.get_ai_reservation_budget(session_id, user["user_id"])
                actual_cost = compute_live_voice_cost(GEMINI_VOICE_MODEL,
                    input_audio_tokens=input_audio_tokens,
                    input_text_tokens=input_text_tokens,
                    output_audio_tokens=output_audio_tokens,
                    output_text_tokens=output_text_tokens,
                )
                if reserved_budget is None:
                    self._send_error(409, "reservation_missing", "Live Voice budget reservation is missing.", req_id)
                    return
                if usage_basis == "unavailable":
                    # Token counts remain unknown; settle the full reserved ceiling instead of fabricating counts or charging zero.
                    actual_cost = reserved_budget

                duration_ms = max(0, int(body.get("duration_ms") or 0))
                total_tokens = input_tokens + output_tokens

                db.record_ai_usage(
                    {
                        "id": session_id,
                        "user_id": user["user_id"],
                        "user_email": user["email"],
                        "username": user["username"],
                        "provider": "gemini",
                        "model": GEMINI_VOICE_MODEL,
                        "task_type": "voice",
                        "input_tokens": input_tokens,
                        "output_tokens": output_tokens,
                        "total_tokens": total_tokens,
                        "cost": actual_cost,
                        "usage_basis": usage_basis,
                        "latency_ms": duration_ms,
                        "success": True,
                        "request_id": session_id,
                    }
                )

                self._send_json(
                    200,
                    {
                        "success": True,
                        "input_tokens": input_tokens,
                        "output_tokens": output_tokens,
                        "duration_ms": duration_ms,
                        "usage_basis": usage_basis,
                    },
                    request_id=req_id,
                )
                return

            m_ws_move = re.fullmatch(r"/internal/ws/games/([^/]+)/move", path)
            if m_ws_move and method == "POST":
                if not user:
                    self._send_error(401, "unauthorized", "Необхідна авторизація.", req_id)
                    return
                game_id = urllib.parse.unquote(m_ws_move.group(1))
                game = db.get_game(game_id)
                if not game:
                    self._drain_unread_body()
                    self._send_error(404, "game_not_found", "Партію не знайдено.", req_id)
                    return
                if user["role"] != "admin" and game["owner_id"] != user["user_id"]:
                    self._drain_unread_body()
                    self._send_error(403, "forbidden", "Немає доступу до цієї партії.", req_id)
                    return
                body = self._read_json()
                move_uci = str(body.get("move") or "").strip()
                try:
                    result = apply_player_move(game, move_uci, user["user_id"], req_id)
                    self._send_json(200, result, request_id=req_id)
                except ValueError as ve:
                    self._send_error(422, "illegal_move", str(ve), req_id)
                return

            if handle_auth_routes(self, method, path, qs, user, req_id):
                return

            if not user:
                self._send_error(401, "unauthorized", "Увійдіть у систему для доступу.", req_id)
                return

            if handle_game_routes(self, method, path, qs, user, req_id):
                return
            if handle_coach_routes(self, method, path, qs, user, req_id):
                return
            if handle_stats_routes(self, method, path, qs, user, req_id):
                return
            if handle_admin_routes(self, method, path, qs, user, req_id):
                return

            self._drain_unread_body()
            self._send_error(404, "not_found", f"Маршрут {method} {path} не знайдено.", req_id)
        except Exception as exc:
            self._drain_unread_body()
            emit_telemetry("ERROR", f"Unhandled Python server error: {exc}", req_id, component="api")
            try:
                self._send_error(500, "internal_error", "Внутрішня помилка Python-сервера.", req_id, retryable=True)
            except Exception:
                pass
        finally:
            dur = int((time.monotonic() - t0) * 1000)
            if path.startswith("/api") or path == "/health":
                if path != "/api/telemetry/stream":
                    record_http_metric(status_holder[0], dur)
                    lvl = "ERROR" if status_holder[0] >= 500 else ("WARNING" if status_holder[0] >= 400 else "INFO")
                    emit_telemetry(
                        lvl,
                        f"{method} {path} -> {status_holder[0]} ({dur}ms)",
                        req_id,
                        component="api",
                        method=method,
                        path=path,
                        status_code=status_holder[0],
                        duration_ms=dur,
                    )

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_PATCH(self) -> None:
        self._dispatch("PATCH")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")


def main() -> None:
    emit_telemetry(
        "INFO",
        f"ChessMind Python backend listening on http://{PYTHON_BACKEND_HOST}:{PYTHON_BACKEND_PORT}",
        "boot",
        component="startup",
    )
    if len(get_jwt_secret()) < 32:
        emit_telemetry(
            "ERROR",
            "JWT_SECRET must be set (>= 32 chars). Refusing to start.",
            "boot",
            component="startup",
        )
        raise SystemExit(78)

    if len(get_admin_login_secret()) < 32:
        emit_telemetry(
            "ERROR",
            "ADMIN_LOGIN_SECRET must be set (>= 32 chars). Refusing to start.",
            "boot",
            component="startup",
        )
        raise SystemExit(78)

    if not EMAIL_RE.fullmatch(PRIMARY_ADMIN_EMAIL):
        emit_telemetry(
            "ERROR",
            "ADMIN_EMAIL must contain a valid administrator email. Refusing to start.",
            "boot",
            component="startup",
        )
        raise SystemExit(78)
    server = ThreadingHTTPServer((PYTHON_BACKEND_HOST, PYTHON_BACKEND_PORT), ChessMindHandler)
    cleanup_stop = threading.Event()

    def cleanup_loop() -> None:
        while not cleanup_stop.wait(AI_RESERVATION_CLEANUP_INTERVAL_SECONDS):
            try:
                db.cleanup_expired_ai_reservations(AI_RESERVATION_TTL_SECONDS)
                db.cleanup_expired_audit_logs(AUDIT_RETENTION_DAYS)
            except Exception as exc:
                emit_telemetry("WARNING", f"Scheduled retention cleanup failed: {exc}", component="storage")

    cleanup_thread = threading.Thread(target=cleanup_loop, name="chessmind-retention-cleanup", daemon=True)
    cleanup_thread.start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        cleanup_stop.set()
        set_shutdown_event()
        server.server_close()


if __name__ == "__main__":
    main()
