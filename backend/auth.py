# функції для аутентифікації користувачів, управління сесіями та інтеграції з Google OAuth 2.0.
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import secrets
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

from .config import (
    ACCESS_COOKIE_NAME,
    ACCESS_TOKEN_TTL_SEC,
    OAUTH_STATE_COOKIE_NAME,
    PRIMARY_ADMIN_EMAIL,
    PRIMARY_ADMIN_NAME,
    REFRESH_COOKIE_NAME,
    REFRESH_TOKEN_TTL_SEC,
    get_admin_login_secret,
    get_google_oauth_config,
    get_jwt_secret,
)
from .database import db
from .telemetry import emit_telemetry

ADMIN_CLAIM_SETTING_KEY = "claimed_admin_secret_hash"


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(raw: str) -> bytes:
    pad = "=" * ((4 - (len(raw) % 4)) % 4)
    return base64.urlsafe_b64decode((raw + pad).encode("ascii"))


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"{salt.hex()}:{derived.hex()}"


def verify_password(password: str, stored_hash: str | None) -> bool:
    if not stored_hash or ":" not in stored_hash:
        return False
    try:
        salt_hex, hash_hex = stored_hash.split(":", 1)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=len(expected))
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def sign_access_token(user: dict[str, Any]) -> str:
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": user["user_id"],
        "email": user["email"],
        "role": user["role"],
        "username": user["username"],
        "iat": now,
        "exp": now + ACCESS_TOKEN_TTL_SEC,
    }
    h_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    sig = hmac.new(get_jwt_secret().encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{h_b64}.{p_b64}.{_b64url_encode(sig)}"


def verify_access_token(token: str) -> dict[str, Any] | None:
    try:
        parts = token.strip().split(".")
        if len(parts) != 3:
            return None
        h_b64, p_b64, s_b64 = parts
        signing_input = f"{h_b64}.{p_b64}".encode("ascii")
        expected_sig = hmac.new(get_jwt_secret().encode("utf-8"), signing_input, hashlib.sha256).digest()
        actual_sig = _b64url_decode(s_b64)
        if not hmac.compare_digest(expected_sig, actual_sig):
            return None
        payload = json.loads(_b64url_decode(p_b64).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        if not payload.get("sub"):
            return None
        return payload
    except Exception:
        return None


def parse_cookies(cookie_header: str | None) -> dict[str, str]:
    out: dict[str, str] = {}
    if not cookie_header:
        return out
    for part in cookie_header.split(";"):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        k = k.strip()
        if k:
            out[k] = urllib.parse.unquote(v.strip())
    return out


def format_cookie(
    name: str,
    value: str,
    *,
    max_age: int,
    is_https: bool,
) -> str:
    encoded = urllib.parse.quote(value, safe="")
    parts = [f"{name}={encoded}", "Path=/", f"Max-Age={max_age}", "HttpOnly"]
    if is_https:
        parts.extend(["Secure", "SameSite=None", "Partitioned"])
    else:
        parts.append("SameSite=Lax")
    return "; ".join(parts)


def issue_session(user: dict[str, Any], *, is_https: bool) -> tuple[str, list[str]]:
    access_token = sign_access_token(user)
    raw_refresh = secrets.token_urlsafe(32)
    expires_at = (datetime.now(timezone.utc) + timedelta(seconds=REFRESH_TOKEN_TTL_SEC)).isoformat().replace(
        "+00:00", "Z"
    )
    db.save_refresh_token(hash_token(raw_refresh), user["user_id"], expires_at)
    cookies = [
        format_cookie(ACCESS_COOKIE_NAME, access_token, max_age=ACCESS_TOKEN_TTL_SEC, is_https=is_https),
        format_cookie(REFRESH_COOKIE_NAME, raw_refresh, max_age=REFRESH_TOKEN_TTL_SEC, is_https=is_https),
    ]
    return access_token, cookies


def clear_session_cookies(is_https: bool) -> list[str]:
    return [
        format_cookie(ACCESS_COOKIE_NAME, "", max_age=0, is_https=is_https),
        format_cookie(REFRESH_COOKIE_NAME, "", max_age=0, is_https=is_https),
    ]


def authenticate_request(headers: dict[str, str]) -> dict[str, Any] | None:
    auth_header = headers.get("authorization") or headers.get("Authorization") or ""
    token = ""
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
    if not token:
        cookies = parse_cookies(headers.get("cookie") or headers.get("Cookie"))
        token = cookies.get(ACCESS_COOKIE_NAME, "")
    if not token:
        return None
    payload = verify_access_token(token)
    if not payload:
        return None
    user = db.find_user_by_id(str(payload["sub"]))
    if not user:
        return None
    return db.to_public_user(user)


def verify_csrf_origin(method: str, headers: dict[str, str]) -> bool:
    if method.upper() in ("GET", "HEAD", "OPTIONS"):
        return True

    origin = (headers.get("origin") or headers.get("Origin") or "").strip()
    referer = (headers.get("referer") or headers.get("Referer") or "").strip()

    if not origin and not referer:
        requested_with = (
            headers.get("x-requested-with")
            or headers.get("X-Requested-With")
            or ""
        ).strip()

        if requested_with.lower() == "xmlhttprequest":
            return True

        auth_header = (
            headers.get("authorization")
            or headers.get("Authorization")
            or ""
        ).strip()

        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()
            return bool(token and verify_access_token(token))

        return False

    # Host is preserved by the Node proxy from the incoming request. The
    # X-Forwarded-Host header may be supplied by the caller and is not a safe
    # authority for a CSRF origin comparison.
    host = (
        headers.get("host")
        or headers.get("Host")
        or ""
    ).strip().lower()

    candidate = origin or referer

    try:
        parsed = urllib.parse.urlparse(candidate)

        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return False

        cand_host = parsed.netloc.lower()

        if not host:
            return False

        if cand_host == host:
            return True

        # Allow localhost <-> 127.0.0.1 in local development
        if (
            cand_host.split(":")[0] in ("localhost", "127.0.0.1")
            and host.split(":")[0] in ("localhost", "127.0.0.1")
        ):
            return True

        return False

    except Exception:
        return False


def verify_admin_secret_or_claim(secret: str) -> tuple[bool, str | None]:
    env_secret = get_admin_login_secret()
    if len(env_secret) < 32:
        return False, "ADMIN_LOGIN_SECRET не налаштовано або коротший за 32 символи."
    if hmac.compare_digest(secret.encode("utf-8"), env_secret.encode("utf-8")):
        return True, None
    return False, "Невірний секрет доступу адміністратора."


def get_expected_app_origin(headers: dict[str, str], is_https: bool) -> str:
    cfg = get_google_oauth_config()
    if cfg["app_url"]:
        parsed = urllib.parse.urlparse(cfg["app_url"])
        return f"{parsed.scheme}://{parsed.netloc}"
    host = (headers.get("x-forwarded-host") or headers.get("host") or "localhost:3000").strip()
    proto = "https" if is_https else "http"
    return f"{proto}://{host}"


def build_google_oauth_start(headers: dict[str, str], is_https: bool) -> tuple[str | None, str | None, str | None]:
    cfg = get_google_oauth_config()
    if not cfg["client_id"] or not cfg["client_secret"]:
        return None, None, "Google OAuth не налаштовано на сервері (GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET)."
    origin = get_expected_app_origin(headers, is_https)
    redirect_uri = f"{origin}/api/auth/google/callback"
    state = secrets.token_urlsafe(24)
    params = urllib.parse.urlencode(
        {
            "client_id": cfg["client_id"],
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "prompt": "select_account",
        }
    )
    state_cookie = format_cookie(OAUTH_STATE_COOKIE_NAME, state, max_age=600, is_https=is_https)
    return f"https://accounts.google.com/o/oauth2/v2/auth?{params}", state_cookie, None


def exchange_google_oauth_callback(
    *,
    code: str,
    state: str,
    headers: dict[str, str],
    is_https: bool,
    request_id: str,
) -> tuple[str, list[str]]:
    origin = get_expected_app_origin(headers, is_https)
    cookies = parse_cookies(headers.get("cookie") or headers.get("Cookie"))
    expected_state = cookies.get(OAUTH_STATE_COOKIE_NAME, "")
    clear_state_cookie = format_cookie(OAUTH_STATE_COOKIE_NAME, "", max_age=0, is_https=is_https)

    def render_popup(payload: dict[str, Any]) -> str:
        safe_json = json.dumps(payload, ensure_ascii=False).replace("<", "\\u003c")
        safe_origin = json.dumps(origin)
        title = html.escape("ChessMind Авторизація")
        return (
            "<!doctype html><html><head><meta charset='utf-8'><title>"
            + title
            + "</title></head><body style='background:#0B0E14;color:#E6E9EF;font-family:sans-serif;padding:24px;'>"
            + "<p>Авторизація завершується...</p><script>"
            + f"try {{ if (window.opener) {{ window.opener.postMessage({safe_json}, {safe_origin}); }} }} catch(e) {{}}"
            + "window.close();</script></body></html>"
        )

    if not expected_state or not state or not hmac.compare_digest(expected_state, state):
        return render_popup({"type": "chessmind-auth", "ok": False, "error": "Invalid OAuth state"}), [clear_state_cookie]

    cfg = get_google_oauth_config()
    redirect_uri = f"{origin}/api/auth/google/callback"
    try:
        token_body = urllib.parse.urlencode(
            {
                "code": code,
                "client_id": cfg["client_id"],
                "client_secret": cfg["client_secret"],
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            "https://oauth2.googleapis.com/token",
            data=token_body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            token_data = json.loads(resp.read().decode("utf-8"))

        access_tok = token_data.get("access_token")
        if not access_tok:
            return render_popup({"type": "chessmind-auth", "ok": False, "error": "OAuth token missing"}), [
                clear_state_cookie
            ]

        info_req = urllib.request.Request(
            "https://openidconnect.googleapis.com/v1/userinfo",
            headers={"Authorization": f"Bearer {access_tok}"},
        )
        with urllib.request.urlopen(info_req, timeout=10) as resp:
            profile = json.loads(resp.read().decode("utf-8"))

        email = str(profile.get("email") or "").strip().lower()
        email_verified = bool(profile.get("email_verified"))
        if not email or not email_verified:
            return render_popup({"type": "chessmind-auth", "ok": False, "error": "Email not verified"}), [
                clear_state_cookie
            ]

        existing_user = db.find_user_by_email(email)

        role = (
            "admin"
            if email == PRIMARY_ADMIN_EMAIL
            or (existing_user and existing_user.get("role") == "admin")
            else "player"
        )

        if email == PRIMARY_ADMIN_EMAIL:
            name = PRIMARY_ADMIN_NAME
        elif existing_user and existing_user.get("role") == "admin":
            name = existing_user["username"]
        else:
            name = str(profile.get("name") or email.split("@")[0]).strip()
        user = db.upsert_user(
            username=name,
            email=email,
            role=role,
            auth_provider="google",
            email_verified=True,
            avatar_url=profile.get("picture"),
        )
        access_jwt, session_cookies = issue_session(user, is_https=is_https)
        emit_telemetry("INFO", f"Google OAuth login: {email} ({role})", request_id, component="auth")
        return render_popup(
            {"type": "chessmind-auth", "ok": True, "access_token": access_jwt, "user": db.to_public_user(user)}
        ), [clear_state_cookie, *session_cookies]
    except Exception as exc:
        emit_telemetry("ERROR", f"Google OAuth callback error: {exc}", request_id, component="auth")
        return render_popup({"type": "chessmind-auth", "ok": False, "error": "Google OAuth failed"}), [
            clear_state_cookie
        ]
