from __future__ import annotations

import re
import urllib.parse
from typing import Any

from backend.chess_core import START_FEN

from ..analysis_service import game_analysis_service
from ..database import db
from ..game_service import (
    _finalize_game,
    _sync_clocks_elapsed,
    apply_player_move,
    create_game,
    resign_game,
    serialize_game,
)
from ..pdf_service import generate_game_pdf


def handle_game_routes(handler, method: str, path: str, qs: dict[str, list[str]], user: dict[str, Any] | None, req_id: str) -> bool:
    if path == "/api/games/progression" and method == "GET":
        fresh = db.find_user_by_id(user["user_id"])
        pub = db.to_public_user(fresh) if fresh else user
        handler._send_json(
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
        return True
    if path == "/api/games/history" and method == "GET":
        games = db.list_games_for_user(user, limit=200)
        items = [db.to_history_item(g, db.get_analysis_job(g["game_id"])) for g in games]
        handler._send_json(200, {"games": items}, request_id=req_id)
        return True
    if path == "/api/games" and method == "POST":
        body = handler._read_json()
        try:
            created_game = create_game(user, body, req_id)
            handler._send_json(201, created_game, request_id=req_id)
        except ValueError as ve:
            handler._send_error(422, "invalid_fen", f"Некоректний FEN: {ve}", req_id)
        return True

    m_timeout = re.fullmatch(r"/api/games/([^/]+)/timeout", path)
    if m_timeout and method == "POST":
        gid = urllib.parse.unquote(m_timeout.group(1))
        g = db.get_game(gid)

        if not g:
            handler._send_error(404, "game_not_found", "Партію не знайдено.", req_id)
            return True

        if user["role"] != "admin" and g["owner_id"] != user["user_id"]:
            handler._send_error(403, "forbidden", "Немає доступу до чужої партії.", req_id)
            return True

        if _sync_clocks_elapsed(g):
            _finalize_game(g, user["user_id"], req_id)
        elif g.get("clocks") and g.get("status") == "active":
            db.save_game(g)

        handler._send_json(200, serialize_game(g), request_id=req_id)
        return True
    m_game = re.fullmatch(r"/api/games/([^/]+)", path)
    if m_game and method == "GET":
        gid = urllib.parse.unquote(m_game.group(1))
        g = db.get_game(gid)

        if not g:
            handler._send_error(404, "game_not_found", "Партію не знайдено.", req_id)
            return True

        if user["role"] != "admin" and g["owner_id"] != user["user_id"]:
            handler._send_error(403, "forbidden", "Немає доступу до чужої партії.", req_id)
            return True

        if _sync_clocks_elapsed(g):
            _finalize_game(g, g["owner_id"], req_id)
        elif g.get("clocks") and g.get("status") == "active":
            db.save_game(g)

        handler._send_json(200, serialize_game(g), request_id=req_id)
        return True
    m_moves = re.fullmatch(r"/api/games/([^/]+)/moves", path)
    if m_moves and method == "POST":
        gid = urllib.parse.unquote(m_moves.group(1))
        g = db.get_game(gid)
        if not g:
            handler._send_error(404, "game_not_found", "Партію не знайдено.", req_id)
            return True
        if user["role"] != "admin" and g["owner_id"] != user["user_id"]:
            handler._send_error(403, "forbidden", "Немає доступу до чужої партії.", req_id)
            return True
        body = handler._read_json()
        move_uci = str(body.get("move") or "").strip()
        try:
            res = apply_player_move(g, move_uci, user["user_id"], req_id)
            handler._send_json(200, res, request_id=req_id)
        except ValueError as ve:
            handler._send_error(422, "illegal_move", str(ve), req_id)
        return True
    m_resign = re.fullmatch(r"/api/games/([^/]+)/resign", path)
    if m_resign and method == "POST":
        gid = urllib.parse.unquote(m_resign.group(1))
        g = db.get_game(gid)
        if not g:
            handler._send_error(404, "game_not_found", "Партію не знайдено.", req_id)
            return True
        if user["role"] != "admin" and g["owner_id"] != user["user_id"]:
            handler._send_error(403, "forbidden", "Немає доступу до чужої партії.", req_id)
            return True
        handler._send_json(200, resign_game(g, user["user_id"], req_id), request_id=req_id)
        return True
    m_review = re.fullmatch(r"/api/games/([^/]+)/review", path)
    if m_review and method == "GET":
        gid = urllib.parse.unquote(m_review.group(1))
        g = db.get_game(gid)
        if not g:
            handler._send_error(404, "game_not_found", "Партію не знайдено в історії.", req_id)
            return True
        if user["role"] != "admin" and g["owner_id"] != user["user_id"]:
            handler._send_error(403, "forbidden", "Немає доступу до чужої партії.", req_id)
            return True
        job = db.get_analysis_job(gid)
        item = db.to_history_item(g, job)
        item["analysis"] = job
        handler._send_json(200, item, request_id=req_id)
        return True
    m_analysis = re.fullmatch(r"/api/games/([^/]+)/analysis", path)
    if m_analysis and method in ("GET", "POST"):
        gid = urllib.parse.unquote(m_analysis.group(1))
        g = db.get_game(gid)
        if not g:
            handler._send_error(404, "game_not_found", "Партію не знайдено.", req_id)
            return True
        if user["role"] != "admin" and g["owner_id"] != user["user_id"]:
            handler._send_error(403, "forbidden", "Немає доступу до аналізу чужої партії.", req_id)
            return True
        force = ((qs.get("force") or ["false"])[0].lower() == "true") or method == "POST"
        existing = game_analysis_service.get_game_analysis(gid)
        if existing and not force:
            handler._send_json(200, existing, request_id=req_id)
            return True
        job = game_analysis_service.enqueue_analysis(
            game_id=gid,
            owner_id=g["owner_id"],
            initial_fen=g.get("initial_fen", START_FEN),
            moves=g.get("moves", []),
            player_color=g["player_color"],
            force=force,
            request_id=req_id,
        )
        if method == "POST":
            handler._send_json(202, job, request_id=req_id)
        else:
            completed = game_analysis_service.wait_for_analysis(gid)
            handler._send_json(200, completed or job, request_id=req_id)
        return True
    m_game_pdf = re.fullmatch(r"/api/games/([^/]+)/export/pdf", path)
    if m_game_pdf and method == "GET":
        gid = urllib.parse.unquote(m_game_pdf.group(1))
        g = db.get_game(gid)
        if not g:
            handler._send_error(404, "game_not_found", "Партію не знайдено.", req_id)
            return True
        if user["role"] != "admin" and g["owner_id"] != user["user_id"]:
            handler._send_error(403, "forbidden", "Немає доступу до експорту чужої партії.", req_id)
            return True
        pdf_bytes = generate_game_pdf(g, game_analysis_service.get_game_analysis(gid))
        handler._send_bytes(
            200,
            pdf_bytes,
            content_type="application/pdf",
            disposition=f'attachment; filename="chessmind-game-{gid}.pdf"',
            request_id=req_id,
        )
        return True
    return False
