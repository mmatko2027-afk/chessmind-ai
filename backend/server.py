from __future__ import annotations

import json
import queue
import re
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn
from typing import Any

from .ai_gateway import ProviderError, chess_service, provider_manager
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
from .config import (
    FALLBACK_TEXT_MODEL,
    GEMINI_STT_MODEL,
    GEMINI_TTS_MODEL,
    GEMINI_VOICE_MODEL,
    PRIMARY_ADMIN_EMAIL,
    PRIMARY_ADMIN_NAME,
    PRIMARY_TEXT_MODEL,
    PYTHON_BACKEND_HOST,
    PYTHON_BACKEND_PORT,
    REFRESH_COOKIE_NAME,
    get_gemini_api_key,
)
from .database import db
from .game_service import apply_player_move, create_game, resign_game, serialize_game
from .pdf_service import generate_game_pdf, generate_player_stats_pdf
from .telemetry import (
    STARTED_AT,
    clear_telemetry_logs,
    emit_telemetry,
    get_runtime_metrics,
    get_telemetry_logs,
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
            if not verify_csrf_origin(method, headers):
                self._send_error(403, "csrf_rejected", "Запит відхилено перевіркою CSRF Origin.", req_id)
                return

            query_token = (qs.get("token") or [None])[0]
            user = authenticate_request(headers, query_token=query_token)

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
                            "maia_engine": "maia-style (stockfish-19-multipv-softmax)",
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
                        self._send_error(403, "forbidden", "Немає доступу до цієї партії.", req_id)
                        return
                    self._send_json(200, {"user": user, "game": serialize_game(game)}, request_id=req_id)
                else:
                    self._send_json(200, {"user": user}, request_id=req_id)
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

            # ---- Auth Routes ----
            if path == "/api/auth/me" and method == "GET":
                self._send_json(200, {"authenticated": bool(user), "user": user}, request_id=req_id)
                return

            if path == "/api/auth/register" and method == "POST":
                body = self._read_json()
                username = str(body.get("username") or "").strip()
                email = str(body.get("email") or "").strip().lower()
                password = str(body.get("password") or "")
                if len(username) < 2:
                    self._send_error(422, "validation_error", "Імʼя має містити щонайменше 2 символи.", req_id)
                    return
                if not EMAIL_RE.match(email):
                    self._send_error(422, "validation_error", "Некоректна електронна адреса.", req_id)
                    return
                if len(password) < 8:
                    self._send_error(422, "validation_error", "Пароль має містити щонайменше 8 символів.", req_id)
                    return
                if email == PRIMARY_ADMIN_EMAIL:
                    self._send_error(403, "forbidden", "Цей email зарезервований для адміністратора.", req_id)
                    return
                if db.find_user_by_email(email):
                    self._send_error(409, "email_exists", "Користувач із таким email вже існує.", req_id)
                    return
                created = db.upsert_user(
                    username=username,
                    email=email,
                    role="player",
                    auth_provider="local",
                    email_verified=False,
                    password_hash=hash_password(password),
                )
                tok, cookies = issue_session(created, is_https=self._is_https())
                emit_telemetry("INFO", f"Registered player {email}", req_id, component="auth")
                self._send_json(
                    201,
                    {"user": db.to_public_user(created), "access_token": tok},
                    request_id=req_id,
                    cookies=cookies,
                )
                return

            if path == "/api/auth/login" and method == "POST":
                body = self._read_json()
                email = str(body.get("email") or "").strip().lower()
                password = str(body.get("password") or "")
                found = db.find_user_by_email(email)
                if not found or not verify_password(password, found.get("password_hash")):
                    self._send_error(401, "invalid_credentials", "Невірний email або пароль.", req_id)
                    return
                updated = db.upsert_user(
                    username=found["username"],
                    email=found["email"],
                    role=found["role"],
                    auth_provider=found["auth_provider"],
                    email_verified=found["email_verified"],
                )
                tok, cookies = issue_session(updated, is_https=self._is_https())
                emit_telemetry("INFO", f"Login {email}", req_id, component="auth")
                self._send_json(
                    200,
                    {"user": db.to_public_user(updated), "access_token": tok},
                    request_id=req_id,
                    cookies=cookies,
                )
                return

            if path == "/api/auth/admin/login" and method == "POST":
                body = self._read_json()
                username = str(body.get("username") or "").strip()
                email = str(body.get("email") or "").strip().lower()
                secret = str(body.get("secret") or "")
                if len(username) < 2 or not EMAIL_RE.match(email) or len(secret) < 32:
                    self._send_error(422, "validation_error", "Вкажіть імʼя, email та секрет (>= 32 символи).", req_id)
                    return
                ok, err_msg = verify_admin_secret_or_claim(secret)
                if not ok:
                    self._send_error(401, "invalid_admin_secret", err_msg or "Доступ заборонено.", req_id)
                    return
                admin_user = db.upsert_user(
                    username=username,
                    email=email,
                    role="admin",
                    auth_provider="local",
                    email_verified=True,
                )
                tok, cookies = issue_session(admin_user, is_https=self._is_https())
                db.add_audit_log(
                    actor_id=admin_user["user_id"],
                    actor_email=admin_user["email"],
                    actor_name=admin_user["username"],
                    action="ADMIN_LOGIN",
                    details="Admin authenticated",
                    request_id=req_id,
                )
                self._send_json(
                    200,
                    {"user": db.to_public_user(admin_user), "access_token": tok},
                    request_id=req_id,
                    cookies=cookies,
                )
                return

            if path == "/api/auth/refresh" and method == "POST":
                cookies = parse_cookies(headers.get("cookie"))
                raw_ref = cookies.get(REFRESH_COOKIE_NAME, "")
                if not raw_ref:
                    self._send_error(401, "missing_refresh", "Refresh token відсутній.", req_id)
                    return
                tok_hash = hash_token(raw_ref)
                rec = db.get_refresh_token(tok_hash)
                if not rec or rec["revoked"]:
                    self._send_error(401, "invalid_refresh", "Refresh token недійсний або відкликаний.", req_id)
                    return
                db.revoke_refresh_token(tok_hash)
                u = db.find_user_by_id(rec["user_id"])
                if not u:
                    self._send_error(401, "user_not_found", "Користувача не знайдено.", req_id)
                    return
                tok, new_cookies = issue_session(u, is_https=self._is_https())
                self._send_json(
                    200,
                    {"access_token": tok, "user": db.to_public_user(u)},
                    request_id=req_id,
                    cookies=new_cookies,
                )
                return

            if path == "/api/auth/logout" and method == "POST":
                cookies = parse_cookies(headers.get("cookie"))
                raw_ref = cookies.get(REFRESH_COOKIE_NAME, "")
                if raw_ref:
                    db.revoke_refresh_token(hash_token(raw_ref))
                self._send_json(
                    200,
                    {"logged_out": True},
                    request_id=req_id,
                    cookies=clear_session_cookies(self._is_https()),
                )
                return

            if path == "/api/auth/google/start" and method == "GET":
                url, state_cookie, err_msg = build_google_oauth_start(headers, self._is_https())
                if err_msg or not url:
                    self._send_error(503, "oauth_not_configured", err_msg or "OAuth не налаштовано.", req_id)
                    return
                self.send_response(302)
                self.send_header("Location", url)
                if state_cookie:
                    self.send_header("Set-Cookie", state_cookie)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            if path == "/api/auth/google/callback" and method == "GET":
                code = (qs.get("code") or [""])[0]
                state = (qs.get("state") or [""])[0]
                html_doc, cookies = exchange_google_oauth_callback(
                    code=code,
                    state=state,
                    headers=headers,
                    is_https=self._is_https(),
                    request_id=req_id,
                )
                self._send_html(200, html_doc, request_id=req_id, cookies=cookies)
                return

            # ---- Protected routes below require user ----
            if not user:
                self._send_error(401, "unauthorized", "Увійдіть у систему для доступу.", req_id)
                return

            # ---- Games & Progression ----
            if path == "/api/games/progression" and method == "GET":
                fresh = db.find_user_by_id(user["user_id"])
                pub = db.to_public_user(fresh) if fresh else user
                self._send_json(
                    200,
                    {
                        "adaptive_elo": pub["adaptive_elo"],
                        "recommended_level": pub["recommended_level"],
                        "xp": pub["xp"],
                        "xp_level": pub["xp_level"],
                        "wins": pub["wins"],
                        "losses": pub["losses"],
                        "draws": pub["draws"],
                        "win_streak": pub["win_streak"],
                        "best_win_streak": pub["best_win_streak"],
                        "achievements": pub["achievements"],
                        "daily_challenge": pub["daily_challenge"],
                    },
                    request_id=req_id,
                )
                return

            if path == "/api/games/history" and method == "GET":
                games = db.list_games_for_user(user, limit=200)
                items = [db.to_history_item(g, db.get_analysis_job(g["game_id"])) for g in games]
                self._send_json(200, {"games": items}, request_id=req_id)
                return

            if path == "/api/games" and method == "POST":
                body = self._read_json()
                try:
                    created_game = create_game(user, body, req_id)
                    self._send_json(201, created_game, request_id=req_id)
                except ValueError as ve:
                    self._send_error(422, "invalid_fen", f"Некоректний FEN: {ve}", req_id)
                return

            m_game = re.fullmatch(r"/api/games/([^/]+)", path)
            if m_game and method == "GET":
                gid = urllib.parse.unquote(m_game.group(1))
                g = db.get_game(gid)
                if not g:
                    self._send_error(404, "game_not_found", "Партію не знайдено.", req_id)
                    return
                if user["role"] != "admin" and g["owner_id"] != user["user_id"]:
                    self._send_error(403, "forbidden", "Немає доступу до чужої партії.", req_id)
                    return
                self._send_json(200, serialize_game(g), request_id=req_id)
                return

            m_moves = re.fullmatch(r"/api/games/([^/]+)/moves", path)
            if m_moves and method == "POST":
                gid = urllib.parse.unquote(m_moves.group(1))
                g = db.get_game(gid)
                if not g:
                    self._send_error(404, "game_not_found", "Партію не знайдено.", req_id)
                    return
                if user["role"] != "admin" and g["owner_id"] != user["user_id"]:
                    self._send_error(403, "forbidden", "Немає доступу до чужої партії.", req_id)
                    return
                body = self._read_json()
                move_uci = str(body.get("move") or "").strip()
                try:
                    res = apply_player_move(g, move_uci, user["user_id"], req_id)
                    self._send_json(200, res, request_id=req_id)
                except ValueError as ve:
                    self._send_error(422, "illegal_move", str(ve), req_id)
                return

            m_resign = re.fullmatch(r"/api/games/([^/]+)/resign", path)
            if m_resign and method == "POST":
                gid = urllib.parse.unquote(m_resign.group(1))
                g = db.get_game(gid)
                if not g:
                    self._send_error(404, "game_not_found", "Партію не знайдено.", req_id)
                    return
                if user["role"] != "admin" and g["owner_id"] != user["user_id"]:
                    self._send_error(403, "forbidden", "Немає доступу до чужої партії.", req_id)
                    return
                self._send_json(200, resign_game(g, user["user_id"], req_id), request_id=req_id)
                return

            m_review = re.fullmatch(r"/api/games/([^/]+)/review", path)
            if m_review and method == "GET":
                gid = urllib.parse.unquote(m_review.group(1))
                g = db.get_game(gid)
                if not g:
                    self._send_error(404, "game_not_found", "Партію не знайдено в історії.", req_id)
                    return
                if user["role"] != "admin" and g["owner_id"] != user["user_id"]:
                    self._send_error(403, "forbidden", "Немає доступу до чужої партії.", req_id)
                    return
                job = db.get_analysis_job(gid)
                item = db.to_history_item(g, job)
                item["analysis"] = job
                self._send_json(200, item, request_id=req_id)
                return

            m_analysis = re.fullmatch(r"/api/games/([^/]+)/analysis", path)
            if m_analysis and method in ("GET", "POST"):
                gid = urllib.parse.unquote(m_analysis.group(1))
                g = db.get_game(gid)
                if not g:
                    self._send_error(404, "game_not_found", "Партію не знайдено.", req_id)
                    return
                if user["role"] != "admin" and g["owner_id"] != user["user_id"]:
                    self._send_error(403, "forbidden", "Немає доступу до аналізу чужої партії.", req_id)
                    return
                force = ((qs.get("force") or ["false"])[0].lower() == "true") or method == "POST"
                existing = game_analysis_service.get_game_analysis(gid)
                if existing and not force:
                    self._send_json(200, existing, request_id=req_id)
                    return
                job = game_analysis_service.enqueue_analysis(
                    game_id=gid,
                    owner_id=g["owner_id"],
                    moves=g.get("moves", []),
                    player_color=g["player_color"],
                    force=force,
                    request_id=req_id,
                )
                completed = game_analysis_service.wait_for_analysis(gid)
                self._send_json(200, completed or job, request_id=req_id)
                return

            m_game_pdf = re.fullmatch(r"/api/games/([^/]+)/export/pdf", path)
            if m_game_pdf and method == "GET":
                gid = urllib.parse.unquote(m_game_pdf.group(1))
                g = db.get_game(gid)
                if not g:
                    self._send_error(404, "game_not_found", "Партію не знайдено.", req_id)
                    return
                if user["role"] != "admin" and g["owner_id"] != user["user_id"]:
                    self._send_error(403, "forbidden", "Немає доступу до експорту чужої партії.", req_id)
                    return
                pdf_bytes = generate_game_pdf(g, game_analysis_service.get_game_analysis(gid))
                self._send_bytes(
                    200,
                    pdf_bytes,
                    content_type="application/pdf",
                    disposition=f'attachment; filename="chessmind-game-{gid}.pdf"',
                    request_id=req_id,
                )
                return

            # ---- Coach Routes ----
            if path == "/api/coach/hint" and method == "POST":
                body = self._read_json()
                gid = str(body.get("game_id") or "").strip()
                g = db.get_game(gid)
                if not g:
                    self._send_error(404, "game_not_found", "Активну партію не знайдено.", req_id)
                    return
                if user["role"] != "admin" and g["owner_id"] != user["user_id"]:
                    self._send_error(403, "forbidden", "Доступ до чужої партії заборонено.", req_id)
                    return
                try:
                    hint_res = chess_service.generate_hint(
                        g,
                        user=user,
                        request_id=req_id
                    )
                    self._send_json(200, hint_res, request_id=req_id)
                except ProviderError as pe:
                    self._send_error(pe.status_code, pe.kind, pe.message, req_id, retryable=pe.retryable)
                return

            if path == "/api/coach/explain" and method == "POST":
                body = self._read_json()
                gid = str(body.get("game_id") or "").strip()
                question = str(body.get("question") or "").strip()
                if not question:
                    self._send_error(422, "validation_error", "Введіть запитання для тренера.", req_id)
                    return
                auto_fb = bool(body.get("auto_fallback", True))
                sim_err = str(body.get("simulate_error") or "none")
                g = db.get_game(gid) if gid else None
                if g and user["role"] != "admin" and g["owner_id"] != user["user_id"]:
                    self._send_error(403, "forbidden", "Доступ до чужої партії заборонено.", req_id)
                    return
                fen = g["fen"] if g else str(body.get("position") or "")
                if not fen or fen == "current":
                    fen = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
                level = g["level"] if g else str(user.get("recommended_level") or "intermediate")
                moves = g.get("moves", []) if g else []
                try:
                    res = chess_service.explain_position(
                        fen=fen,
                        level=level,
                        question=question,
                        moves=moves,
                        user=user,
                        auto_fallback=auto_fb,
                        simulate_error=sim_err,
                        request_id=req_id,
                    )
                    self._send_json(200, res, request_id=req_id)
                except ProviderError as pe:
                    self._send_error(pe.status_code, pe.kind, pe.message, req_id, retryable=pe.retryable)
                return

            if path == "/api/coach/transcribe" and method == "POST":
                body = self._read_json()
                audio_b64 = str(body.get("audio_base64") or "").strip()
                mime = str(body.get("mime_type") or "audio/webm")
                if not audio_b64:
                    self._send_error(422, "validation_error", "Потрібно передати audio_base64.", req_id)
                    return
                try:
                    res = chess_service.transcribe_audio(
                        audio_base64=audio_b64, mime_type=mime, user=user, request_id=req_id
                    )
                    self._send_json(200, res, request_id=req_id)
                except ProviderError as pe:
                    self._send_error(pe.status_code, pe.kind, pe.message, req_id, retryable=pe.retryable)
                return

            if path == "/api/coach/speak" and method == "POST":
                body = self._read_json()
                text = str(body.get("text") or "").strip()
                if not text:
                    self._send_error(422, "validation_error", "Потрібно передати text.", req_id)
                    return
                res = chess_service.speak_text(text=text, user=user, request_id=req_id)
                self._send_json(200, res, request_id=req_id)
                return

            # ---- Stats Routes ----
            if path == "/api/stats/me" and method == "GET":
                period = (qs.get("period") or ["all"])[0]
                if period not in ("today", "week", "month", "all"):
                    period = "all"
                self._send_json(200, player_stats_service.get_dashboard(user, period), request_id=req_id)
                return

            if path == "/api/stats/mistake-patterns" and method == "GET":
                period = (qs.get("period") or ["all"])[0]
                if period not in ("today", "week", "month", "all"):
                    period = "all"
                dash = player_stats_service.get_dashboard(user, period)
                self._send_json(200, {"period": period, "mistake_patterns": dash["mistake_patterns"]}, request_id=req_id)
                return

            if path == "/api/stats/export/pdf" and method == "GET":
                period = (qs.get("period") or ["all"])[0]
                if period not in ("today", "week", "month", "all"):
                    period = "all"
                dash = player_stats_service.get_dashboard(user, period)
                pdf_bytes = generate_player_stats_pdf(user, dash)
                self._send_bytes(
                    200,
                    pdf_bytes,
                    content_type="application/pdf",
                    disposition=f'attachment; filename="chessmind-stats-{period}.pdf"',
                    request_id=req_id,
                )
                return

            # ---- Admin Routes (RBAC) ----
            if path.startswith("/api/admin") or path.startswith("/api/telemetry"):
                if user["role"] != "admin":
                    self._send_error(403, "forbidden", "Доступ дозволено лише адміністратору.", req_id)
                    return

                if path == "/api/telemetry/logs" and method == "GET":
                    self._send_json(
                        200,
                        {"logs": get_telemetry_logs(), "usage": db.get_usage_snapshot()},
                        request_id=req_id,
                    )
                    return

                if path == "/api/telemetry/logs" and method == "DELETE":
                    clear_telemetry_logs()
                    db.add_audit_log(
                        actor_id=user["user_id"],
                        actor_email=user["email"],
                        actor_name=user["username"],
                        action="CLEAR_TELEMETRY_LOGS",
                        details="Admin cleared telemetry logs",
                        request_id=req_id,
                    )
                    self._send_json(
                        200,
                        {"cleared": True, "logs": get_telemetry_logs(), "usage": db.get_usage_snapshot()},
                        request_id=req_id,
                    )
                    return

                if path == "/api/telemetry/stream" and method == "GET":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "keep-alive")
                    self.send_header("X-Request-ID", req_id)
                    self.end_headers()
                    q = register_sse_client()
                    try:
                        # Send initial heartbeat comment
                        self.wfile.write(b": connected\n\n")
                        self.wfile.flush()
                        while True:
                            try:
                                entry = q.get(timeout=15.0)
                                chunk = f"data: {json.dumps(entry, ensure_ascii=False)}\n\n".encode("utf-8")
                                self.wfile.write(chunk)
                                self.wfile.flush()
                            except queue.Empty:
                                self.wfile.write(b": ping\n\n")
                                self.wfile.flush()
                    except Exception:
                        pass
                    finally:
                        unregister_sse_client(q)
                    return

                if path == "/api/admin/settings" and method == "POST":
                    body = self._read_json()
                    lim = body.get("model_token_limit")
                    if isinstance(lim, (int, float)) and lim >= 100:
                        db.update_quotas({"model_token_limit": int(lim)})
                    if body.get("reset_active_model"):
                        cfg = db.get_routing_config()
                        update_active_models(active_model=cfg["primary_model"] or PRIMARY_TEXT_MODEL)
                    db.add_audit_log(
                        actor_id=user["user_id"],
                        actor_email=user["email"],
                        actor_name=user["username"],
                        action="UPDATE_AI_SETTINGS",
                        details=f"Updated settings: {json.dumps(body)}",
                        request_id=req_id,
                    )
                    self._send_json(
                        200,
                        {"usage": db.get_usage_snapshot(), "quotas": db.get_quotas()},
                        request_id=req_id,
                    )
                    return

                if path == "/api/admin/ai-config" and method == "GET":
                    self._send_json(
                        200,
                        {
                            "config": db.get_routing_config(),
                            "providers": provider_manager.list_capabilities(),
                            "circuits": provider_manager.circuits.list_statuses(),
                        },
                        request_id=req_id,
                    )
                    return

                if path == "/api/admin/ai-config" and method == "PATCH":
                    body = self._read_json()
                    updated = db.update_routing_config(body)
                    update_active_models(
                        active_model=updated["primary_model"],
                        primary_model=updated["primary_model"],
                        fallback_model=updated["fallback_model"],
                    )
                    db.add_audit_log(
                        actor_id=user["user_id"],
                        actor_email=user["email"],
                        actor_name=user["username"],
                        action="UPDATE_AI_ROUTING_CONFIG",
                        details=f"primary={updated['primary_provider']}/{updated['primary_model']}",
                        request_id=req_id,
                    )
                    self._send_json(
                        200,
                        {
                            "config": updated,
                            "providers": provider_manager.list_capabilities(),
                            "circuits": provider_manager.circuits.list_statuses(),
                        },
                        request_id=req_id,
                    )
                    return

                if path == "/api/admin/ai-config/reset-circuits" and method == "POST":
                    body = self._read_json()
                    key = str(body.get("key") or "").strip() or None
                    provider_manager.circuits.reset(key)
                    db.add_audit_log(
                        actor_id=user["user_id"],
                        actor_email=user["email"],
                        actor_name=user["username"],
                        action="RESET_CIRCUIT_BREAKER",
                        details=f"Reset circuit {key or 'ALL'}",
                        request_id=req_id,
                    )
                    self._send_json(
                        200,
                        {"circuits": provider_manager.circuits.list_statuses()},
                        request_id=req_id,
                    )
                    return

                if path == "/api/admin/usage/dashboard" and method == "GET":
                    period = (qs.get("period") or ["today"])[0]
                    if period not in ("today", "week", "month", "all"):
                        period = "today"
                    uid = (qs.get("user_id") or [None])[0]
                    prov = (qs.get("provider") or [None])[0]
                    self._send_json(
                        200,
                        db.get_usage_dashboard(period=period, user_id=uid, provider=prov),
                        request_id=req_id,
                    )
                    return

                if path == "/api/admin/usage/limits" and method == "PATCH":
                    body = self._read_json()
                    updated_q = db.update_quotas(body)
                    db.add_audit_log(
                        actor_id=user["user_id"],
                        actor_email=user["email"],
                        actor_name=user["username"],
                        action="UPDATE_USAGE_QUOTAS",
                        details=f"Updated quotas: {json.dumps(updated_q)}",
                        request_id=req_id,
                    )
                    self._send_json(
                        200,
                        {"quotas": updated_q, "quota_status": db.get_quota_status()},
                        request_id=req_id,
                    )
                    return

                if path == "/api/admin/users" and method == "GET":
                    self._send_json(
                        200,
                        {"users": db.list_users(), "primary_admin_email": PRIMARY_ADMIN_EMAIL},
                        request_id=req_id,
                    )
                    return

                m_role = re.fullmatch(r"/api/admin/users/([^/]+)/role", path)
                if m_role and method == "PATCH":
                    target_id = urllib.parse.unquote(m_role.group(1))
                    body = self._read_json()
                    next_role = str(body.get("role") or "")
                    if next_role not in ("admin", "player"):
                        self._send_error(422, "validation_error", "Допустимі ролі: admin або player.", req_id)
                        return
                    target = db.find_user_by_id(target_id)
                    if not target:
                        self._send_error(404, "user_not_found", "Користувача не знайдено.", req_id)
                        return
                    if target["email"].lower() == PRIMARY_ADMIN_EMAIL and next_role != "admin":
                        self._send_error(403, "protected_admin", "Неможливо знизити роль головного адміністратора.", req_id)
                        return
                    if target["user_id"] == user["user_id"] and next_role != "admin":
                        self._send_error(400, "self_demotion_blocked", "Неможливо зняти роль адміністратора з себе.", req_id)
                        return
                    updated_u = db.update_user_role(target_id, next_role)
                    db.add_audit_log(
                        actor_id=user["user_id"],
                        actor_email=user["email"],
                        actor_name=user["username"],
                        action="CHANGE_USER_ROLE",
                        target_id=target_id,
                        details=f"{target['email']} -> {next_role}",
                        request_id=req_id,
                    )
                    self._send_json(
                        200,
                        {"user": db.to_public_user(updated_u) if updated_u else None},
                        request_id=req_id,
                    )
                    return

                if path == "/api/admin/audit-logs" and method == "GET":
                    self._send_json(200, {"logs": db.list_audit_logs(200)}, request_id=req_id)
                    return

                if path == "/api/admin/activity" and method == "GET":
                    all_g = db.list_all_games(500)
                    total_g = len(all_g)
                    comp_g = sum(1 for g in all_g if g["status"] != "active")
                    tot_moves = sum(len(g.get("moves", [])) for g in all_g)
                    by_level = {"beginner": 0, "intermediate": 0, "advanced": 0, "expert": 0}
                    for g in all_g:
                        lv = g.get("level", "intermediate")
                        by_level[lv] = by_level.get(lv, 0) + 1
                    recent = [db.to_history_item(g, db.get_analysis_job(g["game_id"])) for g in all_g[:20]]
                    self._send_json(
                        200,
                        {
                            "total_users": len(db.list_users()),
                            "total_games": total_g,
                            "completed_games": comp_g,
                            "active_games": total_g - comp_g,
                            "total_moves": tot_moves,
                            "by_level": by_level,
                            "recent_games": recent,
                        },
                        request_id=req_id,
                    )
                    return
            
        
            self._send_error(404, "not_found", f"Маршрут {method} {path} не знайдено.", req_id)
        except Exception as exc:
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
    server = ThreadingHTTPServer((PYTHON_BACKEND_HOST, PYTHON_BACKEND_PORT), ChessMindHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
