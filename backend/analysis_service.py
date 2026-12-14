 # функції для взаємодії з AI-провайдерами (Gemini, OpenAI, Anthropic) та локальним рушієм Stockfish.
from __future__ import annotations

import math
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any

from .chess_core import ChessBoard, START_FEN
from .database import db
from .stockfish_engine import evaluate_position, line_cp_for_side
from .telemetry import emit_telemetry, utc_month_key, utc_now_iso, utc_today_key


def classify_mistake_category(
    board_before: ChessBoard,
    board_after: ChessBoard,
    ply: int,
    cp_loss: int,
    mover_color_short: str,
) -> str:
    if ply <= 12:
        return "opening_inaccuracy"
    if board_before.count_non_king_pieces() <= 10:
        return "endgame_error"
    if board_after.has_hanging_piece(mover_color_short):
        return "hanging_piece"
    if board_after.is_in_check(mover_color_short):
        return "king_safety"
    if cp_loss >= 180:
        return "missed_tactic"
    return "positional_error"


class GameAnalysisService:
    def __init__(self) -> None:
        self._executor = ThreadPoolExecutor(max_workers=2)
        self._events_lock = threading.Lock()
        self._job_events: dict[str, threading.Event] = {}

    def get_game_analysis(self, game_id: str) -> dict[str, Any] | None:
        return db.get_analysis_job(game_id)

    def enqueue_analysis(
        self,
        *,
        game_id: str,
        owner_id: str,
        moves: list[dict[str, Any]],
        player_color: str,
        initial_fen: str = START_FEN,
        force: bool = False,
        request_id: str = "-",
    ) -> dict[str, Any]:
        existing = db.get_analysis_job(game_id)
        if existing and not force and existing["status"] in ("pending", "running", "completed"):
            return existing

        job = {
            "job_id": existing["job_id"] if existing else str(uuid.uuid4()),
            "game_id": game_id,
            "owner_id": owner_id,
            "status": "pending",
            "retry_count": (existing["retry_count"] + 1) if existing and force else 0,
            "error": None,
            "created_at": utc_now_iso(),
            "completed_at": None,
            "result": None,
        }
        db.save_analysis_job(job)

        with self._events_lock:
            ev = threading.Event()
            self._job_events[game_id] = ev

        self._executor.submit(
            self._run_job,
            game_id=game_id,
            job=job,
            moves=list(moves),
            player_color=player_color,
            initial_fen=initial_fen,
            force=force,
            request_id=request_id,
        )
        return job

    def wait_for_analysis(self, game_id: str, timeout_s: float = 25.0) -> dict[str, Any] | None:
        with self._events_lock:
            ev = self._job_events.get(game_id)
        if ev is not None:
            ev.wait(timeout=timeout_s)
        return db.get_analysis_job(game_id)

    def _run_job(
        self,
        *,
        game_id: str,
        job: dict[str, Any],
        moves: list[dict[str, Any]],
        player_color: str,
        initial_fen: str,
        force: bool,
        request_id: str,
    ) -> None:
        job["status"] = "running"
        db.save_analysis_job(job)
        try:
            board = ChessBoard(initial_fen)
            analyzed_moves: list[dict[str, Any]] = []
            mistakes: list[dict[str, Any]] = []
            player_losses: list[int] = []
            opp_losses: list[int] = []
            phase_losses: dict[str, list[int]] = {"opening": [], "middlegame": [], "endgame": []}
            counts = {"best": 0, "good": 0, "inaccuracy": 0, "mistake": 0, "blunder": 0}
            pgn_tokens: list[str] = []

            for idx, m in enumerate(moves):
                ply = int(m.get("ply") or (idx + 1))
                uci = str(m.get("uci") or "")
                color = str(m.get("color") or ("white" if board.turn == "w" else "black"))
                short_c = "w" if color == "white" else "b"
                board_before = board.clone()

                cp_loss = m.get("cp_loss")
                eval_cp = m.get("eval_cp")
                best_uci = m.get("bestmove")
                best_san = None

                if force or eval_cp is None or cp_loss is None or best_uci is None:
                    pre = evaluate_position(board_before.fen(), depth=8, multi_pv=1, request_id=request_id)
                    best_uci = pre.get("bestmove")
                    best_san = board_before.uci_to_san(best_uci) if best_uci else None
                    best_line = (pre.get("lines") or [None])[0]
                    best_cp = line_cp_for_side(best_line, color) if best_line else 0

                    board.push_uci(uci)
                    post = evaluate_position(board.fen(), depth=8, multi_pv=1, request_id=request_id)
                    post_line = (post.get("lines") or [None])[0]
                    after_cp = line_cp_for_side(post_line, color) if post_line else 0
                    eval_cp = int(round((post.get("evaluation") or 0.0) * 100))
                    cp_loss = 0 if (best_uci and uci == best_uci) else max(0, best_cp - after_cp)
                else:
                    best_san = board_before.uci_to_san(best_uci) if best_uci else None
                    board.push_uci(uci)

                cp_loss_int = int(cp_loss or 0)
                eval_cp_int = int(eval_cp or 0)
                san = str(m.get("san") or uci)
                if idx % 2 == 0:
                    pgn_tokens.append(f"{(idx // 2) + 1}. {san}")
                else:
                    pgn_tokens.append(san)

                quality = m.get("quality")
                if not quality:
                    if cp_loss_int <= 18:
                        quality = "best"
                    elif cp_loss_int <= 55:
                        quality = "good"
                    elif cp_loss_int <= 125:
                        quality = "inaccuracy"
                    elif cp_loss_int <= 260:
                        quality = "mistake"
                    else:
                        quality = "blunder"

                category = None
                note = str(m.get("mistake_note") or f"Хід {san}")
                if quality in ("inaccuracy", "mistake", "blunder"):
                    category = classify_mistake_category(board_before, board, ply, cp_loss_int, short_c)

                if color == player_color:
                    player_losses.append(cp_loss_int)
                    if quality in counts:
                        counts[quality] += 1
                    if ply <= 12:
                        phase_losses["opening"].append(cp_loss_int)
                    elif board_before.count_non_king_pieces() <= 10:
                        phase_losses["endgame"].append(cp_loss_int)
                    else:
                        phase_losses["middlegame"].append(cp_loss_int)

                    if quality in ("inaccuracy", "mistake", "blunder"):
                        mistakes.append(
                            {
                                "ply": ply,
                                "move": san,
                                "severity": quality,
                                "category": category,
                                "best_alternative": best_san or best_uci,
                                "cp_loss": cp_loss_int,
                                "note": note,
                            }
                        )
                else:
                    opp_losses.append(cp_loss_int)

                analyzed_moves.append(
                    {
                        "ply": ply,
                        "san": san,
                        "uci": uci,
                        "color": color,
                        "eval_cp": eval_cp_int,
                        "bestmove_uci": best_uci,
                        "bestmove_san": best_san,
                        "cp_loss": cp_loss_int,
                        "quality": quality,
                        "category": category,
                        "note": note,
                    }
                )

            def acc_from_losses(losses: list[int]) -> float:
                if not losses:
                    return 100.0
                avg = sum(losses) / len(losses)
                return round(max(0.0, min(100.0, 103.0 * math.exp(-0.0038 * avg))), 1)

            player_acc = acc_from_losses(player_losses)
            opp_acc = acc_from_losses(opp_losses)
            phase_acc = {k: acc_from_losses(v) for k, v in phase_losses.items()}

            recs: list[str] = []
            if counts["blunder"] > 0:
                recs.append("Перевіряйте перед кожним ходом, чи не залишається фігура без захисту (правило: шах, взяття, загроза).")
            if phase_acc["opening"] < 80:
                recs.append("У дебюті фокусуйтеся на контролі центру, швидкому розвитку легких фігур і ранній рокіровці.")
            if phase_acc["endgame"] < 80:
                recs.append("Потренуйте базові ендшпілі (активність короля, прохідні пішаки та опозицію).")
            if not recs:
                recs.append("Стабільна гра! Продовжуйте розвʼязувати тактичні задачі для закріплення точності.")

            summary = (
                f"Точність гравця: {player_acc}% (суперник: {opp_acc}%). "
                f"Помилок: {counts['mistake']}, зівків: {counts['blunder']}."
            )

            job["status"] = "completed"
            job["completed_at"] = utc_now_iso()
            job["result"] = {
                "summary": summary,
                "pgn": " ".join(pgn_tokens),
                "accuracy_pct": player_acc,
                "opponent_accuracy_pct": opp_acc,
                "phase_accuracy": phase_acc,
                "counts": counts,
                "analyzed_moves": analyzed_moves,
                "mistakes": mistakes,
                "recommendations": recs,
            }
            db.save_analysis_job(job)

            game_rec = db.get_game(game_id)
            if game_rec:
                game_rec["accuracy_pct"] = player_acc
                db.save_game(game_rec)

            emit_telemetry("INFO", f"Post-game analysis completed for {game_id}: {player_acc}%", request_id, component="stockfish")
        except Exception as exc:
            job["status"] = "failed"
            job["error"] = str(exc)
            job["completed_at"] = utc_now_iso()
            db.save_analysis_job(job)
            emit_telemetry("ERROR", f"Post-game analysis failed for {game_id}: {exc}", request_id, component="stockfish")
        finally:
            with self._events_lock:
                ev = self._job_events.get(game_id)
                if ev:
                    ev.set()


game_analysis_service = GameAnalysisService()


class PlayerStatsService:
    def get_dashboard(self, user: dict[str, Any], period: str = "all") -> dict[str, Any]:
        games = db.list_games_for_user({"user_id": user["user_id"], "role": "player"}, limit=500)
        now = datetime.now(timezone.utc)
        today = utc_today_key()
        month = utc_month_key()

        filtered: list[dict[str, Any]] = []
        for g in games:
            ts = str(g.get("created_at") or "")
            if period == "today" and not ts.startswith(today):
                continue
            if period == "month" and not ts.startswith(month):
                continue
            if period == "week":
                cutoff = (now - timedelta(days=7)).isoformat().replace("+00:00", "Z")
                if ts < cutoff:
                    continue
            filtered.append(g)

        completed = [g for g in filtered if g.get("status") != "active"]
        wins = sum(1 for g in completed if g.get("winner") == g.get("player_color"))
        draws = sum(1 for g in completed if g.get("winner") == "draw")
        losses = len(completed) - wins - draws
        accs = [float(g["accuracy_pct"]) for g in completed if g.get("accuracy_pct") is not None]
        avg_acc = round(sum(accs) / len(accs), 1) if accs else 0.0

        mistake_patterns: dict[str, int] = {
            "missed_tactic": 0,
            "hanging_piece": 0,
            "king_safety": 0,
            "endgame_error": 0,
            "opening_inaccuracy": 0,
            "positional_error": 0,
        }
        for g in completed:
            job = db.get_analysis_job(g["game_id"])
            if job and job.get("result"):
                for mk in job["result"].get("mistakes") or []:
                    cat = mk.get("category")
                    if cat in mistake_patterns:
                        mistake_patterns[cat] += 1

        return {
            "period": period,
            "user_id": user["user_id"],
            "username": user["username"],
            "adaptive_elo": user.get("adaptive_elo", 1200),
            "games_played": len(completed),
            "wins": wins,
            "losses": losses,
            "draws": draws,
            "win_rate_pct": round((wins / len(completed)) * 100.0, 1) if completed else 0.0,
            "avg_accuracy_pct": avg_acc,
            "mistake_patterns": mistake_patterns,
            "recent_games": [db.to_history_item(g, db.get_analysis_job(g["game_id"])) for g in completed[:15]],
        }


player_stats_service = PlayerStatsService()
