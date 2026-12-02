# Функції для управління базою даних SQLite, включаючи користувачів, ігри, токени оновлення, журнали аудиту та конфігурацію AI.
from __future__ import annotations

import copy
import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from .config import (
    DB_PATH,
    DEFAULT_QUOTAS,
    DEFAULT_ROUTING_CONFIG,
    FALLBACK_TEXT_MODEL,
    PRIMARY_TEXT_MODEL,
    SECONDARY_TEXT_MODEL,
)
from .telemetry import emit_telemetry, get_runtime_metrics, utc_month_key, utc_now_iso, utc_today_key


def compute_recommended_level(elo: int) -> str:
    if elo < 1100:
        return "beginner"
    if elo < 1750:
        return "intermediate"
    if elo < 2150:
        return "advanced"
    return "expert"


def compute_xp_level(xp: int) -> int:
    return max(1, (max(0, xp) // 150) + 1)


def default_daily_challenge(date_key: str | None = None) -> dict[str, Any]:
    dk = date_key or utc_today_key()
    return {
        "date": dk,
        "title": "Партія дня: зіграйте 3 результативні партії або розвʼяжіть задачу",
        "target": 3,
        "progress": 0,
        "completed": False,
        "reward_xp": 80,
    }


class ChessMindDatabase:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA foreign_keys=ON;")
            cur.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    role TEXT NOT NULL DEFAULT 'player',
                    auth_provider TEXT NOT NULL DEFAULT 'local',
                    email_verified INTEGER NOT NULL DEFAULT 0,
                    avatar_url TEXT,
                    password_hash TEXT,
                    adaptive_elo INTEGER NOT NULL DEFAULT 1200,
                    games_played INTEGER NOT NULL DEFAULT 0,
                    wins INTEGER NOT NULL DEFAULT 0,
                    losses INTEGER NOT NULL DEFAULT 0,
                    draws INTEGER NOT NULL DEFAULT 0,
                    xp INTEGER NOT NULL DEFAULT 0,
                    xp_level INTEGER NOT NULL DEFAULT 1,
                    win_streak INTEGER NOT NULL DEFAULT 0,
                    best_win_streak INTEGER NOT NULL DEFAULT 0,
                    achievements_json TEXT NOT NULL DEFAULT '[]',
                    daily_challenge_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    last_login_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS refresh_tokens (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    revoked INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS games (
                    game_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    username TEXT NOT NULL,
                    level TEXT NOT NULL,
                    game_mode TEXT NOT NULL DEFAULT 'classic',
                    playstyle TEXT NOT NULL DEFAULT 'balanced',
                    resolved_playstyle TEXT NOT NULL DEFAULT 'balanced',
                    opponent TEXT NOT NULL DEFAULT 'stockfish',
                    engine_label TEXT NOT NULL,
                    adaptive_elo INTEGER NOT NULL DEFAULT 1200,
                    custom_elo INTEGER,
                    player_color TEXT NOT NULL,
                    starter_mode TEXT NOT NULL,
                    starter_note TEXT NOT NULL,
                    current_turn TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    winner TEXT,
                    fen TEXT NOT NULL,
                    moves_json TEXT NOT NULL DEFAULT '[]',
                    captured_json TEXT NOT NULL DEFAULT '{"white":[],"black":[]}',
                    last_move_json TEXT,
                    engine_eval_json TEXT,
                    last_player_feedback_json TEXT,
                    time_control_json TEXT,
                    clocks_json TEXT,
                    survival_lives INTEGER,
                    puzzle_meta_json TEXT,
                    challenge_title TEXT,
                    mistakes_count INTEGER NOT NULL DEFAULT 0,
                    blunders_count INTEGER NOT NULL DEFAULT 0,
                    accuracy_pct REAL,
                    adaptive_elo_after INTEGER,
                    xp_awarded INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    finished_at TEXT,
                    FOREIGN KEY(owner_id) REFERENCES users(user_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_games_owner_created ON games(owner_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS analysis_jobs (
                    job_id TEXT PRIMARY KEY,
                    game_id TEXT NOT NULL UNIQUE,
                    owner_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    error TEXT,
                    result_json TEXT,
                    created_at TEXT NOT NULL,
                    completed_at TEXT
                );

                CREATE TABLE IF NOT EXISTS ai_usage_events (
                    id TEXT PRIMARY KEY,
                    timestamp TEXT NOT NULL,
                    usage_date TEXT NOT NULL,
                    month_key TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    user_email TEXT,
                    username TEXT,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    task_type TEXT NOT NULL,
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    cost REAL NOT NULL DEFAULT 0.0,
                    latency_ms INTEGER NOT NULL DEFAULT 0,
                    success INTEGER NOT NULL DEFAULT 1,
                    error_kind TEXT,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    switched_from_model TEXT,
                    fallback_used INTEGER NOT NULL DEFAULT 0,
                    request_id TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_ai_usage_date ON ai_usage_events(usage_date, month_key);

                CREATE TABLE IF NOT EXISTS audit_logs (
                    id TEXT PRIMARY KEY,
                    timestamp TEXT NOT NULL,
                    actor_id TEXT NOT NULL,
                    actor_email TEXT NOT NULL,
                    actor_name TEXT NOT NULL,
                    action TEXT NOT NULL,
                    target_id TEXT,
                    details TEXT NOT NULL,
                    request_id TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ai_config (
                    id INTEGER PRIMARY KEY CHECK(id = 1),
                    routing_json TEXT NOT NULL,
                    quotas_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            cur.execute("SELECT id FROM ai_config WHERE id = 1")
            if cur.fetchone() is None:
                cur.execute(
                    "INSERT INTO ai_config (id, routing_json, quotas_json, updated_at) VALUES (?, ?, ?, ?)",
                    (
                        1,
                        json.dumps(DEFAULT_ROUTING_CONFIG, ensure_ascii=False),
                        json.dumps(DEFAULT_QUOTAS, ensure_ascii=False),
                        utc_now_iso(),
                    ),
                )
            self._conn.commit()
        emit_telemetry("INFO", f"SQLite storage initialized ({DB_PATH.name})", "boot", component="storage")

    # ---- App settings ----
    def get_setting(self, key: str) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row else None

    def set_setting(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            self._conn.commit()

    def has_any_admin(self) -> bool:
        with self._lock:
            row = self._conn.execute("SELECT 1 FROM users WHERE role = 'admin' LIMIT 1").fetchone()
            return row is not None

    # ---- Users & Tokens ----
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
                next_hash = password_hash if password_hash is not None else existing.get("password_hash")
                next_avatar = avatar_url if avatar_url is not None else existing.get("avatar_url")
                next_verified = 1 if (email_verified or existing.get("email_verified")) else 0
                self._conn.execute(
                    """
                    UPDATE users
                    SET username = ?, role = ?, auth_provider = ?, email_verified = ?,
                        avatar_url = ?, password_hash = ?, last_login_at = ?
                    WHERE user_id = ?
                    """,
                    (
                        username.strip() or existing["username"],
                        role,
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
            return self.find_user_by_id(uid)  # type: ignore[return-value]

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

    # ---- Games (Active + History unified in SQLite) ----
    def _row_to_game(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "game_id": row["game_id"],
            "owner_id": row["owner_id"],
            "username": row["username"],
            "level": row["level"],
            "game_mode": row["game_mode"],
            "playstyle": row["playstyle"],
            "resolved_playstyle": row["resolved_playstyle"],
            "opponent": row["opponent"],
            "engine_label": row["engine_label"],
            "adaptive_elo": int(row["adaptive_elo"]),
            "custom_elo": int(row["custom_elo"]) if row["custom_elo"] is not None else None,
            "player_color": row["player_color"],
            "starter_mode": row["starter_mode"],
            "starter_note": row["starter_note"],
            "current_turn": row["current_turn"],
            "status": row["status"],
            "winner": row["winner"],
            "fen": row["fen"],
            "moves": json.loads(row["moves_json"] or "[]"),
            "captured": json.loads(row["captured_json"] or '{"white":[],"black":[]}'),
            "last_move": json.loads(row["last_move_json"]) if row["last_move_json"] else None,
            "engine_eval": json.loads(row["engine_eval_json"]) if row["engine_eval_json"] else None,
            "last_player_feedback": (
                json.loads(row["last_player_feedback_json"]) if row["last_player_feedback_json"] else None
            ),
            "time_control": json.loads(row["time_control_json"]) if row["time_control_json"] else None,
            "clocks": json.loads(row["clocks_json"]) if row["clocks_json"] else None,
            "survival_lives": int(row["survival_lives"]) if row["survival_lives"] is not None else None,
            "puzzle_meta": json.loads(row["puzzle_meta_json"]) if row["puzzle_meta_json"] else None,
            "challenge_title": row["challenge_title"],
            "mistakes_count": int(row["mistakes_count"]),
            "blunders_count": int(row["blunders_count"]),
            "accuracy_pct": float(row["accuracy_pct"]) if row["accuracy_pct"] is not None else None,
            "adaptive_elo_after": int(row["adaptive_elo_after"]) if row["adaptive_elo_after"] is not None else None,
            "xp_awarded": int(row["xp_awarded"] or 0),
            "created_at": row["created_at"],
            "finished_at": row["finished_at"],
        }

    def save_game(self, game: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO games (
                    game_id, owner_id, username, level, game_mode, playstyle, resolved_playstyle,
                    opponent, engine_label, adaptive_elo, custom_elo, player_color, starter_mode,
                    starter_note, current_turn, status, winner, fen, moves_json, captured_json,
                    last_move_json, engine_eval_json, last_player_feedback_json, time_control_json,
                    clocks_json, survival_lives, puzzle_meta_json, challenge_title,
                    mistakes_count, blunders_count, accuracy_pct, adaptive_elo_after, xp_awarded,
                    created_at, finished_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(game_id) DO UPDATE SET
                    level = excluded.level,
                    current_turn = excluded.current_turn,
                    status = excluded.status,
                    winner = excluded.winner,
                    fen = excluded.fen,
                    moves_json = excluded.moves_json,
                    captured_json = excluded.captured_json,
                    last_move_json = excluded.last_move_json,
                    engine_eval_json = excluded.engine_eval_json,
                    last_player_feedback_json = excluded.last_player_feedback_json,
                    clocks_json = excluded.clocks_json,
                    survival_lives = excluded.survival_lives,
                    puzzle_meta_json = excluded.puzzle_meta_json,
                    mistakes_count = excluded.mistakes_count,
                    blunders_count = excluded.blunders_count,
                    accuracy_pct = excluded.accuracy_pct,
                    adaptive_elo_after = excluded.adaptive_elo_after,
                    xp_awarded = excluded.xp_awarded,
                    adaptive_elo = excluded.adaptive_elo,
                    finished_at = excluded.finished_at
                """,
                (
                    game["game_id"],
                    game["owner_id"],
                    game["username"],
                    game["level"],
                    game.get("game_mode", "classic"),
                    game.get("playstyle", "balanced"),
                    game.get("resolved_playstyle", "balanced"),
                    game.get("opponent", "stockfish"),
                    game.get("engine_label", "Stockfish 19"),
                    int(game.get("adaptive_elo", 1200)),
                    game.get("custom_elo"),
                    game["player_color"],
                    game["starter_mode"],
                    game["starter_note"],
                    game["current_turn"],
                    game.get("status", "active"),
                    game.get("winner"),
                    game["fen"],
                    json.dumps(game.get("moves", []), ensure_ascii=False),
                    json.dumps(game.get("captured", {"white": [], "black": []}), ensure_ascii=False),
                    json.dumps(game.get("last_move"), ensure_ascii=False) if game.get("last_move") else None,
                    json.dumps(game.get("engine_eval"), ensure_ascii=False) if game.get("engine_eval") else None,
                    (
                        json.dumps(game.get("last_player_feedback"), ensure_ascii=False)
                        if game.get("last_player_feedback")
                        else None
                    ),
                    json.dumps(game.get("time_control"), ensure_ascii=False) if game.get("time_control") else None,
                    json.dumps(game.get("clocks"), ensure_ascii=False) if game.get("clocks") else None,
                    game.get("survival_lives"),
                    json.dumps(game.get("puzzle_meta"), ensure_ascii=False) if game.get("puzzle_meta") else None,
                    game.get("challenge_title"),
                    int(game.get("mistakes_count", 0)),
                    int(game.get("blunders_count", 0)),
                    game.get("accuracy_pct"),
                    game.get("adaptive_elo_after"),
                    int(game.get("xp_awarded") or 0),
                    game["created_at"],
                    game.get("finished_at"),
                ),
            )
            self._conn.commit()
        return game

    def get_game(self, game_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM games WHERE game_id = ?", (game_id,)).fetchone()
            return self._row_to_game(row) if row else None

    def list_games_for_user(self, user: dict[str, Any], limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            if user.get("role") == "admin":
                rows = self._conn.execute(
                    "SELECT * FROM games ORDER BY created_at DESC LIMIT ?", (limit,)
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM games WHERE owner_id = ? ORDER BY created_at DESC LIMIT ?",
                    (user["user_id"], limit),
                ).fetchall()
            return [self._row_to_game(r) for r in rows]

    def list_all_games(self, limit: int = 500) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM games ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [self._row_to_game(r) for r in rows]

    def to_history_item(self, g: dict[str, Any], analysis_job: dict[str, Any] | None = None) -> dict[str, Any]:
        acc = g.get("accuracy_pct")
        if analysis_job and analysis_job.get("result") and analysis_job["result"].get("accuracy_pct") is not None:
            acc = analysis_job["result"]["accuracy_pct"]
        moves = g.get("moves", [])
        return {
            "game_id": g["game_id"],
            "owner_id": g["owner_id"],
            "username": g["username"],
            "level": g["level"],
            "game_mode": g.get("game_mode", "classic"),
            "playstyle": g.get("resolved_playstyle", "balanced"),
            "status": g["status"],
            "winner": g.get("winner"),
            "player_color": g["player_color"],
            "moves_count": len(moves),
            "mistakes_count": g.get("mistakes_count", 0),
            "blunders_count": g.get("blunders_count", 0),
            "accuracy_pct": acc,
            "adaptive_elo_after": g.get("adaptive_elo_after"),
            "xp_awarded": g.get("xp_awarded", 0),
            "created_at": g["created_at"],
            "finished_at": g.get("finished_at"),
            "fen": g["fen"],
            "moves": moves,
            "analysis_status": analysis_job["status"] if analysis_job else "none",
        }

    # ---- Analysis Jobs ----
    def _row_to_analysis(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "job_id": row["job_id"],
            "game_id": row["game_id"],
            "owner_id": row["owner_id"],
            "status": row["status"],
            "retry_count": int(row["retry_count"]),
            "error": row["error"],
            "created_at": row["created_at"],
            "completed_at": row["completed_at"],
            "result": json.loads(row["result_json"]) if row["result_json"] else None,
        }

    def get_analysis_job(self, game_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM analysis_jobs WHERE game_id = ?", (game_id,)).fetchone()
            return self._row_to_analysis(row) if row else None

    def save_analysis_job(self, job: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO analysis_jobs (job_id, game_id, owner_id, status, retry_count, error, result_json, created_at, completed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(game_id) DO UPDATE SET
                    job_id = excluded.job_id,
                    status = excluded.status,
                    retry_count = excluded.retry_count,
                    error = excluded.error,
                    result_json = excluded.result_json,
                    completed_at = excluded.completed_at
                """,
                (
                    job["job_id"],
                    job["game_id"],
                    job["owner_id"],
                    job["status"],
                    int(job.get("retry_count", 0)),
                    job.get("error"),
                    json.dumps(job["result"], ensure_ascii=False) if job.get("result") else None,
                    job["created_at"],
                    job.get("completed_at"),
                ),
            )
            self._conn.commit()
        return job

    # ---- Audit Logs ----
    def add_audit_log(
        self,
        *,
        actor_id: str,
        actor_email: str,
        actor_name: str,
        action: str,
        details: str,
        request_id: str,
        target_id: str | None = None,
    ) -> dict[str, Any]:
        entry = {
            "id": str(uuid.uuid4()),
            "timestamp": utc_now_iso(),
            "actor_id": actor_id,
            "actor_email": actor_email,
            "actor_name": actor_name,
            "action": action,
            "target_id": target_id,
            "details": details,
            "request_id": request_id or "-",
        }
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO audit_logs (id, timestamp, actor_id, actor_email, actor_name, action, target_id, details, request_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry["id"],
                    entry["timestamp"],
                    entry["actor_id"],
                    entry["actor_email"],
                    entry["actor_name"],
                    entry["action"],
                    entry["target_id"],
                    entry["details"],
                    entry["request_id"],
                ),
            )
            self._conn.commit()
        return entry

    def list_audit_logs(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM audit_logs ORDER BY timestamp DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    # ---- AI Config & Quotas ----
    def get_routing_config(self) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT routing_json FROM ai_config WHERE id = 1").fetchone()
            cfg = copy.deepcopy(DEFAULT_ROUTING_CONFIG)
            if row and row["routing_json"]:
                cfg.update(json.loads(row["routing_json"]))
            if os.environ.get("GEMINI_PRIMARY_MODEL") or os.environ.get("GEMINI_MODEL"):
                cfg["primary_provider"] = "gemini"
                cfg["primary_model"] = PRIMARY_TEXT_MODEL
            if os.environ.get("GEMINI_FALLBACK_MODEL"):
                cfg["fallback_provider"] = "gemini"
                cfg["fallback_model"] = FALLBACK_TEXT_MODEL
            if SECONDARY_TEXT_MODEL:
                secondary = cfg.get("secondary_fallbacks") or []
                env_fallback = {"provider": "gemini", "model": SECONDARY_TEXT_MODEL}
                if env_fallback not in secondary:
                    secondary.insert(0, env_fallback)
                cfg["secondary_fallbacks"] = secondary
            return cfg

    def update_routing_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            cfg = self.get_routing_config()
            for k in (
                "primary_provider",
                "primary_model",
                "fallback_provider",
                "fallback_model",
                "secondary_fallbacks",
                "fallback_enabled",
                "allow_local_fallback",
                "max_retries",
                "timeout_ms",
                "circuit_breaker_threshold",
                "circuit_breaker_cooldown_ms",
            ):
                if k in patch and patch[k] is not None:
                    cfg[k] = patch[k]
            quotas = self.get_quotas()
            self._conn.execute(
                "UPDATE ai_config SET routing_json = ?, quotas_json = ?, updated_at = ? WHERE id = 1",
                (json.dumps(cfg, ensure_ascii=False), json.dumps(quotas, ensure_ascii=False), utc_now_iso()),
            )
            self._conn.commit()
            return cfg

    def get_quotas(self) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT quotas_json FROM ai_config WHERE id = 1").fetchone()
            q = copy.deepcopy(DEFAULT_QUOTAS)
            if row and row["quotas_json"]:
                q.update(json.loads(row["quotas_json"]))
            return q

    def update_quotas(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            q = self.get_quotas()
            for key, min_val in (
                ("daily_request_limit", 1),
                ("daily_budget_usd", 0.0),
                ("monthly_request_limit", 1),
                ("monthly_budget_usd", 0.0),
                ("model_token_limit", 100),
            ):
                if key in patch and patch[key] is not None:
                    val = float(patch[key]) if "budget" in key else int(patch[key])
                    q[key] = max(min_val, val)
            routing = self.get_routing_config()
            self._conn.execute(
                "UPDATE ai_config SET routing_json = ?, quotas_json = ?, updated_at = ? WHERE id = 1",
                (json.dumps(routing, ensure_ascii=False), json.dumps(q, ensure_ascii=False), utc_now_iso()),
            )
            self._conn.commit()
            return q

    # ---- AI Usage Events ----
    def record_ai_usage(self, ev: dict[str, Any]) -> None:
        now = utc_now_iso()
        today = utc_today_key()
        month = utc_month_key()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO ai_usage_events (
                    id, timestamp, usage_date, month_key, user_id, user_email, username,
                    provider, model, task_type, input_tokens, output_tokens, total_tokens,
                    cost, latency_ms, success, error_kind, retry_count, switched_from_model,
                    fallback_used, request_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ev.get("id") or str(uuid.uuid4()),
                    now,
                    today,
                    month,
                    ev.get("user_id", "system"),
                    ev.get("user_email"),
                    ev.get("username"),
                    ev["provider"],
                    ev["model"],
                    ev.get("task_type", "text"),
                    int(ev.get("input_tokens", 0)),
                    int(ev.get("output_tokens", 0)),
                    int(ev.get("total_tokens", 0)),
                    float(ev.get("cost", 0.0)),
                    int(ev.get("latency_ms", 0)),
                    1 if ev.get("success", True) else 0,
                    ev.get("error_kind"),
                    int(ev.get("retry_count", 0)),
                    ev.get("switched_from_model"),
                    1 if ev.get("fallback_used", False) else 0,
                    ev.get("request_id", "-"),
                ),
            )
            self._conn.commit()

    def get_model_tokens_today(self, model: str) -> int:
        today = utc_today_key()
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(SUM(total_tokens), 0) AS tok FROM ai_usage_events WHERE usage_date = ? AND model = ?",
                (today, model),
            ).fetchone()
            return int(row["tok"]) if row else 0

    def get_quota_status(self) -> dict[str, Any]:
        quotas = self.get_quotas()
        today = utc_today_key()
        month = utc_month_key()
        with self._lock:
            d_row = self._conn.execute(
                "SELECT COUNT(*) AS cnt, COALESCE(SUM(cost), 0.0) AS cost FROM ai_usage_events WHERE usage_date = ?",
                (today,),
            ).fetchone()
            m_row = self._conn.execute(
                "SELECT COUNT(*) AS cnt, COALESCE(SUM(cost), 0.0) AS cost FROM ai_usage_events WHERE month_key = ?",
                (month,),
            ).fetchone()
        d_cnt = int(d_row["cnt"]) if d_row else 0
        d_cost = round(float(d_row["cost"]), 6) if d_row else 0.0
        m_cnt = int(m_row["cnt"]) if m_row else 0
        m_cost = round(float(m_row["cost"]), 6) if m_row else 0.0
        return {
            "daily_requests_used": d_cnt,
            "daily_requests_remaining": max(0, quotas["daily_request_limit"] - d_cnt),
            "daily_cost_used": d_cost,
            "daily_budget_remaining": round(max(0.0, quotas["daily_budget_usd"] - d_cost), 6),
            "monthly_requests_used": m_cnt,
            "monthly_requests_remaining": max(0, quotas["monthly_request_limit"] - m_cnt),
            "monthly_cost_used": m_cost,
            "monthly_budget_remaining": round(max(0.0, quotas["monthly_budget_usd"] - m_cost), 6),
        }

    def get_usage_snapshot(self) -> dict[str, Any]:
        quotas = self.get_quotas()
        routing = self.get_routing_config()
        rt = get_runtime_metrics()
        today = utc_today_key()
        with self._lock:
            rows = self._conn.execute(
                "SELECT model, COUNT(*) AS req, COALESCE(SUM(input_tokens),0) AS inp, COALESCE(SUM(output_tokens),0) AS outp, COALESCE(SUM(cost),0.0) AS cost, COALESCE(SUM(latency_ms),0) AS lat FROM ai_usage_events WHERE usage_date = ? GROUP BY model",
                (today,),
            ).fetchall()
        by_model: dict[str, dict[str, Any]] = {}
        req_count = 0
        in_tok = 0
        out_tok = 0
        tot_cost = 0.0
        tot_lat = 0
        for r in rows:
            c = int(r["req"])
            req_count += c
            in_tok += int(r["inp"])
            out_tok += int(r["outp"])
            tot_cost += float(r["cost"])
            tot_lat += int(r["lat"])
            by_model[r["model"]] = {
                "requests": c,
                "input_tokens": int(r["inp"]),
                "output_tokens": int(r["outp"]),
                "cost": round(float(r["cost"]), 6),
            }
        return {
            "usage_date": today,
            "request_count": req_count,
            "total_cost": round(tot_cost, 6),
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "daily_ai_request_limit": quotas["daily_request_limit"],
            "daily_ai_budget": quotas["daily_budget_usd"],
            "avg_latency_ms": round(tot_lat / req_count, 1) if req_count else 0.0,
            "total_http_requests": rt["total_http_requests"],
            "error_count": rt["error_count"],
            "active_model": rt["active_model"],
            "primary_model": routing["primary_model"],
            "fallback_model": routing["fallback_model"],
            "model_token_limit": quotas["model_token_limit"],
            "fallback_triggered_count": rt["fallback_triggered_count"],
            "by_model": by_model,
        }

    def get_usage_dashboard(
        self,
        *,
        period: str = "today",
        user_id: str | None = None,
        provider: str | None = None,
    ) -> dict[str, Any]:
        quotas = self.get_quotas()
        quota_status = self.get_quota_status()
        now = datetime.now(timezone.utc)
        clauses: list[str] = []
        params: list[Any] = []
        if period == "today":
            clauses.append("usage_date = ?")
            params.append(utc_today_key())
        elif period == "week":
            cutoff = (now - timedelta(days=7)).isoformat().replace("+00:00", "Z")
            clauses.append("timestamp >= ?")
            params.append(cutoff)
        elif period == "month":
            clauses.append("month_key = ?")
            params.append(utc_month_key())
        if user_id:
            clauses.append("user_id = ?")
            params.append(user_id)
        if provider:
            clauses.append("provider = ?")
            params.append(provider)

        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM ai_usage_events {where} ORDER BY timestamp DESC",
                tuple(params),
            ).fetchall()
            avail_rows = self._conn.execute("SELECT DISTINCT provider FROM ai_usage_events").fetchall()

        events = [dict(r) for r in rows]
        for ev in events:
            ev["success"] = bool(ev["success"])
            ev["fallback_used"] = bool(ev["fallback_used"])

        total_req = len(events)
        ok_req = sum(1 for e in events if e["success"])
        err_req = total_req - ok_req
        in_tok = sum(int(e["input_tokens"]) for e in events)
        out_tok = sum(int(e["output_tokens"]) for e in events)
        tot_tok = sum(int(e["total_tokens"]) for e in events)
        tot_cost = round(sum(float(e["cost"]) for e in events), 6)
        tot_lat = sum(int(e["latency_ms"]) for e in events)
        retries = sum(int(e["retry_count"]) for e in events)
        switches = sum(1 for e in events if e.get("switched_from_model"))

        by_model_map: dict[tuple[str, str], dict[str, Any]] = {}
        by_provider_map: dict[str, dict[str, Any]] = {}
        by_user_map: dict[str, dict[str, Any]] = {}

        for e in events:
            mk = (e["model"], e["provider"])
            m = by_model_map.setdefault(
                mk,
                {
                    "model": e["model"],
                    "provider": e["provider"],
                    "requests": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "total_tokens": 0,
                    "cost": 0.0,
                    "errors": 0,
                    "retries": 0,
                    "switches_to_model": 0,
                    "_lat": 0,
                },
            )
            m["requests"] += 1
            m["input_tokens"] += int(e["input_tokens"])
            m["output_tokens"] += int(e["output_tokens"])
            m["total_tokens"] += int(e["total_tokens"])
            m["cost"] = round(m["cost"] + float(e["cost"]), 6)
            m["errors"] += 0 if e["success"] else 1
            m["retries"] += int(e["retry_count"])
            m["switches_to_model"] += 1 if e.get("switched_from_model") else 0
            m["_lat"] += int(e["latency_ms"])

            p = by_provider_map.setdefault(
                e["provider"],
                {
                    "provider": e["provider"],
                    "requests": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "total_tokens": 0,
                    "cost": 0.0,
                    "errors": 0,
                    "_lat": 0,
                },
            )
            p["requests"] += 1
            p["input_tokens"] += int(e["input_tokens"])
            p["output_tokens"] += int(e["output_tokens"])
            p["total_tokens"] += int(e["total_tokens"])
            p["cost"] = round(p["cost"] + float(e["cost"]), 6)
            p["errors"] += 0 if e["success"] else 1
            p["_lat"] += int(e["latency_ms"])

            uid = e["user_id"]
            u = by_user_map.setdefault(
                uid,
                {
                    "user_id": uid,
                    "username": e.get("username") or "Гравець",
                    "email": e.get("user_email") or "",
                    "requests": 0,
                    "total_tokens": 0,
                    "cost": 0.0,
                    "errors": 0,
                },
            )
            u["requests"] += 1
            u["total_tokens"] += int(e["total_tokens"])
            u["cost"] = round(u["cost"] + float(e["cost"]), 6)
            u["errors"] += 0 if e["success"] else 1

        by_model = []
        for item in by_model_map.values():
            lat = item.pop("_lat")
            item["avg_latency_ms"] = round(lat / item["requests"], 1) if item["requests"] else 0.0
            by_model.append(item)

        by_provider = []
        for item in by_provider_map.values():
            lat = item.pop("_lat")
            item["avg_latency_ms"] = round(lat / item["requests"], 1) if item["requests"] else 0.0
            by_provider.append(item)

        providers_set = sorted({r["provider"] for r in avail_rows} | {"gemini", "openai", "anthropic", "mock"})

        return {
            "period": period,
            "filters": {"user_id": user_id, "provider": provider},
            "quotas": quotas,
            "quota_status": quota_status,
            "summary": {
                "requests": total_req,
                "successful_requests": ok_req,
                "error_count": err_req,
                "input_tokens": in_tok,
                "output_tokens": out_tok,
                "total_tokens": tot_tok,
                "total_cost": tot_cost,
                "avg_latency_ms": round(tot_lat / total_req, 1) if total_req else 0.0,
                "retry_count": retries,
                "switch_count": switches,
            },
            "by_model": by_model,
            "by_provider": by_provider,
            "by_user": list(by_user_map.values()),
            "available_providers": providers_set,
            "recent_events": events[:50],
        }


db = ChessMindDatabase()
