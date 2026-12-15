from __future__ import annotations

import copy
import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from ..config import DB_PATH, DEFAULT_QUOTAS, DEFAULT_ROUTING_CONFIG, FALLBACK_TEXT_MODEL, PRIMARY_TEXT_MODEL, SECONDARY_TEXT_MODEL
from ..telemetry import emit_telemetry, get_runtime_metrics, utc_month_key, utc_now_iso, utc_today_key
from .helpers import compute_recommended_level, compute_xp_level, default_daily_challenge


class UsersRepoMixin:
    def _row_to_user(self, row: sqlite3.Row) -> dict[str, Any]:
            today = utc_today_key()
            dc = json.loads(row["daily_challenge_json"] or "{}")
            if not dc or dc.get("date") != today:
                dc = default_daily_challenge(today)
            return {
                "user_id": row["user_id"],
                "username": row["username"],
                "email": row["email"],
                "role": row["role"],
                "auth_provider": row["auth_provider"],
                "email_verified": bool(row["email_verified"]),
                "avatar_url": row["avatar_url"],
                "password_hash": row["password_hash"],
                "adaptive_elo": int(row["adaptive_elo"]),
                "games_played": int(row["games_played"]),
                "wins": int(row["wins"]),
                "losses": int(row["losses"]),
                "draws": int(row["draws"]),
                "xp": int(row["xp"]),
                "xp_level": int(row["xp_level"]),
                "win_streak": int(row["win_streak"]),
                "best_win_streak": int(row["best_win_streak"]),
                "achievements": json.loads(row["achievements_json"] or "[]"),
                "daily_challenge": dc,
                "created_at": row["created_at"],
                "last_login_at": row["last_login_at"],
            }

    def to_public_user(self, u: dict[str, Any]) -> dict[str, Any]:
            elo = int(u.get("adaptive_elo", 1200))
            xp = int(u.get("xp", 0))
            return {
                "user_id": u["user_id"],
                "username": u["username"],
                "email": u["email"],
                "role": u["role"],
                "is_admin": u["role"] == "admin",
                "auth_provider": u["auth_provider"],
                "email_verified": bool(u["email_verified"]),
                "avatar_url": u.get("avatar_url"),
                "adaptive_elo": elo,
                "created_at": u["created_at"],
                "last_login_at": u["last_login_at"],
                "games_played": int(u.get("games_played", 0)),
                "wins": int(u.get("wins", 0)),
                "losses": int(u.get("losses", 0)),
                "draws": int(u.get("draws", 0)),
                "xp": xp,
                "xp_level": compute_xp_level(xp),
                "win_streak": int(u.get("win_streak", 0)),
                "best_win_streak": int(u.get("best_win_streak", 0)),
                "achievements": u.get("achievements", []),
                "daily_challenge": u.get("daily_challenge", default_daily_challenge()),
                "recommended_level": compute_recommended_level(elo),
            }

    def find_user_by_id(self, user_id: str) -> dict[str, Any] | None:
            with self._lock:
                row = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
                return self._row_to_user(row) if row else None

    def find_user_by_email(self, email: str) -> dict[str, Any] | None:
            norm = email.strip().lower()
            with self._lock:
                row = self._conn.execute("SELECT * FROM users WHERE lower(email) = ?", (norm,)).fetchone()
                return self._row_to_user(row) if row else None

    def upsert_user(
            self,
            *,
            username: str,
            email: str,
            role: str,
            auth_provider: str,
            email_verified: bool,
            avatar_url: str | None = None,
            password_hash: str | None = None,
        ) -> dict[str, Any]:
            norm_email = email.strip().lower()
            now = utc_now_iso()
            with self._lock:
                existing = self.find_user_by_email(norm_email)
                if existing:
                    if (
                        auth_provider == "google"
                        and existing.get("auth_provider") == "local"
                        and not existing.get("email_verified")
                    ):
                        self._conn.execute(
                            "UPDATE users SET password_hash = NULL WHERE user_id = ?",
                            (existing["user_id"],),
                        )
                        self._conn.commit()
                        existing = self.find_user_by_id(existing["user_id"])
                        if not existing:
                            raise RuntimeError("Не вдалося оновити локальний акаунт.")

                    next_hash = password_hash if password_hash is not None else existing.get("password_hash")
                    next_avatar = avatar_url if avatar_url is not None else existing.get("avatar_url")
                    next_verified = 1 if (email_verified or existing.get("email_verified")) else 0
                    next_role = "admin" if existing.get("role") == "admin" else role
                    self._conn.execute(
                        """
                        UPDATE users
                        SET username = ?, role = ?, auth_provider = ?, email_verified = ?,
                            avatar_url = ?, password_hash = ?, last_login_at = ?
                        WHERE user_id = ?
                        """,
                        (
                            username.strip() or existing["username"],
                            next_role,
                            auth_provider,
                            next_verified,
                            next_avatar,
                            next_hash,
                            now,
                            existing["user_id"],
                        ),
                    )
                    self._conn.commit()
                    return self.find_user_by_id(existing["user_id"])  # type: ignore[return-value]

                uid = str(uuid.uuid4())
                dc = default_daily_challenge()
                self._conn.execute(
                    """
                    INSERT INTO users (
                        user_id, username, email, role, auth_provider, email_verified,
                        avatar_url, password_hash, adaptive_elo, games_played, wins, losses,
                        draws, xp, xp_level, win_streak, best_win_streak, achievements_json,
                        daily_challenge_json, created_at, last_login_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1200, 0, 0, 0, 0, 0, 1, 0, 0, '[]', ?, ?, ?)
                    """,
                    (
                        uid,
                        username.strip(),
                        norm_email,
                        role,
                        auth_provider,
                        1 if email_verified else 0,
                        avatar_url,
                        password_hash,
                        json.dumps(dc, ensure_ascii=False),
                        now,
                        now,
                    ),
                )
                self._conn.commit()
                return self.find_user_by_id(uid)

    def list_users(self) -> list[dict[str, Any]]:
            with self._lock:
                rows = self._conn.execute("SELECT * FROM users ORDER BY created_at ASC").fetchall()
                return [self.to_public_user(self._row_to_user(r)) for r in rows]

    def update_user_role(self, user_id: str, role: str) -> dict[str, Any] | None:
            with self._lock:
                self._conn.execute("UPDATE users SET role = ? WHERE user_id = ?", (role, user_id))
                self._conn.commit()
                return self.find_user_by_id(user_id)

    def update_user_stats(self, user_id: str, **fields: Any) -> dict[str, Any] | None:
            with self._lock:
                u = self.find_user_by_id(user_id)
                if not u:
                    return None
                elo = int(fields.get("adaptive_elo", u["adaptive_elo"]))
                games_played = int(fields.get("games_played", u["games_played"]))
                wins = int(fields.get("wins", u["wins"]))
                losses = int(fields.get("losses", u["losses"]))
                draws = int(fields.get("draws", u["draws"]))
                xp = int(fields.get("xp", u["xp"]))
                xp_level = compute_xp_level(xp)
                win_streak = int(fields.get("win_streak", u["win_streak"]))
                best_streak = max(int(u["best_win_streak"]), win_streak, int(fields.get("best_win_streak", 0)))
                achievements = fields.get("achievements", u["achievements"])
                dc = fields.get("daily_challenge", u["daily_challenge"])
                self._conn.execute(
                    """
                    UPDATE users
                    SET adaptive_elo = ?, games_played = ?, wins = ?, losses = ?, draws = ?,
                        xp = ?, xp_level = ?, win_streak = ?, best_win_streak = ?,
                        achievements_json = ?, daily_challenge_json = ?
                    WHERE user_id = ?
                    """,
                    (
                        elo,
                        games_played,
                        wins,
                        losses,
                        draws,
                        xp,
                        xp_level,
                        win_streak,
                        best_streak,
                        json.dumps(achievements, ensure_ascii=False),
                        json.dumps(dc, ensure_ascii=False),
                        user_id,
                    ),
                )
                self._conn.commit()
                return self.find_user_by_id(user_id)

    def save_refresh_token(self, token_hash: str, user_id: str, expires_at_iso: str) -> None:
            with self._lock:
                self._conn.execute(
                    "DELETE FROM refresh_tokens WHERE expires_at <= ?",
                    (utc_now_iso(),),
                )
                self._conn.execute(
                    "INSERT OR REPLACE INTO refresh_tokens (token_hash, user_id, expires_at, revoked, created_at) VALUES (?, ?, ?, 0, ?)",
                    (token_hash, user_id, expires_at_iso, utc_now_iso()),
                )
                self._conn.commit()

    def get_refresh_token(self, token_hash: str) -> dict[str, Any] | None:
            with self._lock:
                row = self._conn.execute("SELECT * FROM refresh_tokens WHERE token_hash = ?", (token_hash,)).fetchone()
                return dict(row) if row else None

    def revoke_refresh_token(self, token_hash: str) -> None:
            with self._lock:
                self._conn.execute("UPDATE refresh_tokens SET revoked = 1 WHERE token_hash = ?", (token_hash,))
                self._conn.commit()
