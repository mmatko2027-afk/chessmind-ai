from __future__ import annotations

import copy
import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.chess_core import START_FEN

from ..config import DB_PATH, DEFAULT_QUOTAS, DEFAULT_ROUTING_CONFIG, FALLBACK_TEXT_MODEL, PRIMARY_TEXT_MODEL, SECONDARY_TEXT_MODEL
from ..telemetry import emit_telemetry, get_runtime_metrics, utc_month_key, utc_now_iso, utc_today_key


class GamesRepoMixin:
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
                "initial_fen": row["initial_fen"] if "initial_fen" in row.keys() and row["initial_fen"] else START_FEN,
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
                        starter_note, current_turn, status, winner, fen, initial_fen, moves_json, captured_json,
                        last_move_json, engine_eval_json, last_player_feedback_json, time_control_json,
                        clocks_json, survival_lives, puzzle_meta_json, challenge_title,
                        mistakes_count, blunders_count, accuracy_pct, adaptive_elo_after, xp_awarded,
                        created_at, finished_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(game_id) DO UPDATE SET
                        level = excluded.level,
                        current_turn = excluded.current_turn,
                        status = excluded.status,
                        winner = excluded.winner,
                        fen = excluded.fen,
                        initial_fen = excluded.initial_fen,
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
                        game.get("initial_fen", START_FEN),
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
                "initial_fen": g.get("initial_fen", START_FEN),
                "moves": moves,
                "analysis_status": analysis_job["status"] if analysis_job else "none",
            }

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
