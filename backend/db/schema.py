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


class DatabaseBase:
    def __init__(self) -> None:
            self._lock = threading.RLock()
            DB_PATH.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self._init_schema()

    def close(self) -> None:
            with self._lock:
                if self._conn is not None:
                    self._conn.close()
                    self._conn = None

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
                        initial_fen TEXT,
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
                        usage_basis TEXT NOT NULL DEFAULT 'unknown',
                        latency_ms INTEGER NOT NULL DEFAULT 0,
                        success INTEGER NOT NULL DEFAULT 1,
                        error_kind TEXT,
                        retry_count INTEGER NOT NULL DEFAULT 0,
                        switched_from_model TEXT,
                        fallback_used INTEGER NOT NULL DEFAULT 0,
                        request_id TEXT NOT NULL
                    );

                    CREATE INDEX IF NOT EXISTS idx_ai_usage_date ON ai_usage_events(usage_date, month_key);

                    CREATE TABLE IF NOT EXISTS ai_quota_reservations (
                        reservation_id TEXT PRIMARY KEY,
                        user_id TEXT NOT NULL,
                        usage_date TEXT NOT NULL,
                        month_key TEXT NOT NULL,
                        budget_usd REAL NOT NULL,
                        created_at TEXT NOT NULL
                    );

                    CREATE INDEX IF NOT EXISTS idx_ai_reservation_user ON ai_quota_reservations(user_id, usage_date);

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
                try:
                    cur.execute("ALTER TABLE games ADD COLUMN initial_fen TEXT")
                except sqlite3.OperationalError:
                    pass
                try:
                    cur.execute("ALTER TABLE ai_usage_events ADD COLUMN usage_basis TEXT NOT NULL DEFAULT 'unknown'")
                except sqlite3.OperationalError:
                    pass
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
