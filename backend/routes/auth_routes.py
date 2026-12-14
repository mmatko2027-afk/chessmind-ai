from __future__ import annotations

from collections import defaultdict, deque
from datetime import datetime, timezone
import re
import threading
import time
from typing import Any

from ..auth import (build_google_oauth_start, clear_session_cookies, exchange_google_oauth_callback, hash_password, hash_token, issue_session, parse_cookies, verify_admin_secret_or_claim, verify_password)
from ..config import PRIMARY_ADMIN_EMAIL, REFRESH_COOKIE_NAME
from ..database import db
from ..telemetry import emit_telemetry

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
LOGIN_RATE_LIMIT = 5
LOGIN_RATE_WINDOW = 300

_login_attempts: dict[str, deque[float]] = defaultdict(deque)
_login_rate_lock = threading.Lock()


def _login_rate_keys(handler, email: str) -> tuple[str, str]:
    headers = handler._headers_dict()
    forwarded = (headers.get("x-forwarded-for") or "").split(",")[0].strip()
    client = getattr(handler, "client_address", None)
    ip = forwarded or (str(client[0]) if client else "unknown")
    normalized_email = email.strip().lower()

    return f"ip:{ip}", f"email:{normalized_email}"


def _login_rate_remaining(keys: tuple[str, str]) -> int:
    now = time.monotonic()
    retry_after = 0

    with _login_rate_lock:
        for key in list(_login_attempts):
            attempts = _login_attempts[key]

            while attempts and now - attempts[0] >= LOGIN_RATE_WINDOW:
                attempts.popleft()

            if not attempts:
                del _login_attempts[key]

        for key in keys:
            attempts = _login_attempts[key]

            if len(attempts) >= LOGIN_RATE_LIMIT:
                wait = LOGIN_RATE_WINDOW - (now - attempts[0])
                retry_after = max(retry_after, int(wait) + 1)

    return retry_after


def _record_failed_login(keys: tuple[str, str]) -> None:
    now = time.monotonic()

    with _login_rate_lock:
        for key in keys:
            _login_attempts[key].append(now)

def handle_auth_routes(handler, method: str, path: str, qs: dict[str, list[str]], user: dict[str, Any] | None, req_id: str) -> bool:
    headers = handler._headers_dict()

    if path == "/api/auth/me" and method == "GET":
        handler._send_json(200, {"authenticated": bool(user), "user": user}, request_id=req_id)
        return True
    if path == "/api/auth/register" and method == "POST":
        body = handler._read_json()
        username = str(body.get("username") or "").strip()
        email = str(body.get("email") or "").strip().lower()
        password = str(body.get("password") or "")
        if len(username) < 2:
            handler._send_error(422, "validation_error", "Імʼя має містити щонайменше 2 символи.", req_id)
            return True
        if not EMAIL_RE.match(email):
            handler._send_error(422, "validation_error", "Некоректна електронна адреса.", req_id)
            return True
        if len(password) < 8:
            handler._send_error(422, "validation_error", "Пароль має містити щонайменше 8 символів.", req_id)
            return True
        if email == PRIMARY_ADMIN_EMAIL:
            handler._send_error(403, "forbidden", "Цей email зарезервований для адміністратора.", req_id)
            return True
        if db.find_user_by_email(email):
            handler._send_error(409, "email_exists", "Користувач із таким email вже існує.", req_id)
            return True
        created = db.upsert_user(
            username=username,
            email=email,
            role="player",
            auth_provider="local",
            email_verified=False,
            password_hash=hash_password(password),
        )
        tok, cookies = issue_session(created, is_https=handler._is_https())
        emit_telemetry("INFO", f"Registered player {email}", req_id, component="auth")
        handler._send_json(
            201,
            {"user": db.to_public_user(created), "access_token": tok},
            request_id=req_id,
            cookies=cookies,
        )
        return True
    if path == "/api/auth/login" and method == "POST":
        body = handler._read_json()
        email = str(body.get("email") or "").strip().lower()
        password = str(body.get("password") or "")

        rate_keys = _login_rate_keys(handler, email)
        retry_after = _login_rate_remaining(rate_keys)

        if retry_after:
            handler._send_error(
                429,
                "too_many_attempts",
                "Забагато невдалих спроб. Спробуйте пізніше.",
                req_id,
            )
            return True

        found = db.find_user_by_email(email)

        if not found or not verify_password(password, found.get("password_hash")):
            _record_failed_login(rate_keys)
            handler._send_error(
                401,
                "invalid_credentials",
                "Невірний email або пароль.",
                req_id,
            )
            return True

        updated = db.upsert_user(
            username=found["username"],
            email=found["email"],
            role=found["role"],
            auth_provider=found["auth_provider"],
            email_verified=found["email_verified"],
        )

        tok, cookies = issue_session(updated, is_https=handler._is_https())

        emit_telemetry("INFO", f"Login {email}", req_id, component="auth")

        handler._send_json(
            200,
            {"user": db.to_public_user(updated), "access_token": tok},
            request_id=req_id,
            cookies=cookies,
        )
        return True
    if path == "/api/auth/admin/login" and method == "POST":
        body = handler._read_json()
        username = str(body.get("username") or "").strip()
        email = str(body.get("email") or "").strip().lower()
        secret = str(body.get("secret") or "")

        rate_keys = _login_rate_keys(handler, email)
        retry_after = _login_rate_remaining(rate_keys)

        if retry_after:
            handler._send_error(
                429,
                "too_many_attempts",
                "Забагато невдалих спроб. Спробуйте пізніше.",
                req_id,
            )
            return True

        if len(username) < 2 or not EMAIL_RE.match(email) or len(secret) < 32:
            handler._send_error(
                422,
                "validation_error",
                "Вкажіть імʼя, email та секрет (>= 32 символи).",
                req_id,
            )
            return True

        existing = db.find_user_by_email(email)
        is_primary_admin = email == PRIMARY_ADMIN_EMAIL.strip().lower()
        is_existing_admin = bool(existing and existing.get("role") == "admin")

        if not is_primary_admin and not is_existing_admin:
            _record_failed_login(rate_keys)
            handler._send_error(
                401,
                "invalid_admin_credentials",
                "Доступ заборонено.",
                req_id,
            )
            return True

        if existing and existing.get("role") != "admin":
            _record_failed_login(rate_keys)
            handler._send_error(
                401,
                "invalid_admin_credentials",
                "Доступ заборонено.",
                req_id,
            )
            return True

        ok, _ = verify_admin_secret_or_claim(secret)

        if not ok:
            _record_failed_login(rate_keys)
            handler._send_error(
                401,
                "invalid_admin_credentials",
                "Доступ заборонено.",
                req_id,
            )
            return True

        if existing:
            admin_user = db.upsert_user(
                username=existing["username"],
                email=existing["email"],
                role="admin",
                auth_provider=existing["auth_provider"],
                email_verified=existing["email_verified"],
            )
        else:
            admin_user = db.upsert_user(
                username=username,
                email=email,
                role="admin",
                auth_provider="local",
                email_verified=True,
            )

        tok, cookies = issue_session(admin_user, is_https=handler._is_https())

        db.add_audit_log(
            actor_id=admin_user["user_id"],
            actor_email=admin_user["email"],
            actor_name=admin_user["username"],
            action="ADMIN_LOGIN",
            details="Admin authenticated",
            request_id=req_id,
        )

        handler._send_json(
            200,
            {"user": db.to_public_user(admin_user), "access_token": tok},
            request_id=req_id,
            cookies=cookies,
        )
        return True
    if path == "/api/auth/refresh" and method == "POST":
        cookies = parse_cookies(headers.get("cookie"))
        raw_ref = cookies.get(REFRESH_COOKIE_NAME, "")
        if not raw_ref:
            handler._send_error(401, "missing_refresh", "Refresh token відсутній.", req_id)
            return True
        tok_hash = hash_token(raw_ref)
        rec = db.get_refresh_token(tok_hash)
        if not rec or rec["revoked"]:
            handler._send_error(401, "invalid_refresh", "Refresh token недійсний або відкликаний.", req_id)
            return True
        exp_dt = datetime.fromisoformat(str(rec["expires_at"]).replace("Z", "+00:00"))
        if exp_dt <= datetime.now(timezone.utc):
            db.revoke_refresh_token(tok_hash)
            handler._send_error(401, "expired_refresh", "Термін дії refresh token вичерпано.", req_id)
            return True
        db.revoke_refresh_token(tok_hash)
        u = db.find_user_by_id(rec["user_id"])
        if not u:
            handler._send_error(401, "user_not_found", "Користувача не знайдено.", req_id)
            return True
        tok, new_cookies = issue_session(u, is_https=handler._is_https())
        handler._send_json(
            200,
            {"access_token": tok, "user": db.to_public_user(u)},
            request_id=req_id,
            cookies=new_cookies,
        )
        return True
    if path == "/api/auth/logout" and method == "POST":
        cookies = parse_cookies(headers.get("cookie"))
        raw_ref = cookies.get(REFRESH_COOKIE_NAME, "")
        if raw_ref:
            db.revoke_refresh_token(hash_token(raw_ref))
        handler._send_json(
            200,
            {"logged_out": True},
            request_id=req_id,
            cookies=clear_session_cookies(handler._is_https()),
        )
        return True
    if path == "/api/auth/google/start" and method == "GET":
        url, state_cookie, err_msg = build_google_oauth_start(headers, handler._is_https())
        if err_msg or not url:
            handler._send_error(503, "oauth_not_configured", err_msg or "OAuth не налаштовано.", req_id)
            return True
        handler.send_response(302)
        handler.send_header("Location", url)
        if state_cookie:
            handler.send_header("Set-Cookie", state_cookie)
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        return True
    if path == "/api/auth/google/callback" and method == "GET":
        code = (qs.get("code") or [""])[0]
        state = (qs.get("state") or [""])[0]
        html_doc, cookies = exchange_google_oauth_callback(
            code=code,
            state=state,
            headers=headers,
            is_https=handler._is_https(),
            request_id=req_id,
        )
        handler._send_html(200, html_doc, request_id=req_id, cookies=cookies)
        return True
    return False
