# Функції для управління ігровою логікою, включаючи створення ігор, обробку ходів гравця, взаємодію з AI-суперником та підрахунок очок досвіду.
from __future__ import annotations

import random
import threading
import uuid
from typing import Any
from datetime import datetime, timezone
from .analysis_service import game_analysis_service
from .chess_core import ChessBoard, START_FEN
from .database import compute_xp_level, db, default_daily_challenge
from .stockfish_engine import compute_engine_reply, evaluate_player_move, evaluate_position
from .telemetry import emit_telemetry, utc_now_iso, utc_today_key

_game_locks: dict[str, threading.Lock] = {}
_game_locks_guard = threading.Lock()


def _get_game_lock(game_id: str) -> threading.Lock:
    with _game_locks_guard:
        lock = _game_locks.get(game_id)
        if lock is None:
            lock = threading.Lock()
            _game_locks[game_id] = lock
        return lock

PUZZLE_BANK = [
    {
        "puzzle_id": "puz_back_rank",
        "title": "Мат по останній горизонталі",
        "theme": "Слабкість 8-ї горизонталі",
        "goal": "Знайдіть форсований мат за 1 хід.",
        "fen": "6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1",
        "player_color": "white",
        "solution_uci": ["d1d8"],
    },
    {
        "puzzle_id": "puz_knight_fork",
        "title": "Королівська вилка конем",
        "theme": "Подвійний удар",
        "goal": "Зробіть вилку конем на короля і ферзя.",
        "fen": "3q4/6k1/8/2N5/8/8/8/K7 w - - 0 1",
        "player_color": "white",
        "solution_uci": ["c5e6"],
    },
    {
        "puzzle_id": "puz_scholar_mate",
        "title": "Атака на пункт f7",
        "theme": "Тактичний удар",
        "goal": "Використайте слабкість поля f7 для вирішальної атаки.",
        "fen": "r1bqkb1r/pppp1ppp/2n2n2/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 4 4",
        "player_color": "white",
        "solution_uci": ["h5f7"],
    },
]

CHALLENGE_BANK = [
    {
        "title": "Захист у скрутному ендшпілі",
        "description": "Спробуйте утримати позицію без пішака проти Stockfish.",
        "fen": "8/5pk1/6p1/7p/4P3/5P1P/5KP1/8 w - - 0 1",
        "player_color": "white",
    },
    {
        "title": "Контратака королівського флангу",
        "description": "Перехопіть ініціативу в гострому мітельшпілі.",
        "fen": "r1bq1rk1/pp2ppbp/2np1np1/8/3NP3/2N1BP2/PPPQ2PP/R3KB1R w KQ - 0 9",
        "player_color": "white",
    },
]

PLAYSTYLES = ("balanced", "aggressive", "defensive", "tactical", "positional")


def _resolve_playstyle(raw: str) -> str:
    if raw == "random":
        return random.choice(PLAYSTYLES)
    return raw if raw in PLAYSTYLES else "balanced"

def _restore_game_board(game: dict[str, Any]) -> ChessBoard:
    board = ChessBoard(game.get("initial_fen", START_FEN))

    for move in game.get("moves", []):
        board.push_uci(move["uci"])

    return board

def _sync_clocks_elapsed(game: dict[str, Any]) -> bool:
    """Віднімає витрачений час активного гравця. Повертає True, якщо час вичерпано."""
    clocks = game.get("clocks")
    if game.get("status") != "active" or not clocks:
        return False
    last_tick = clocks.get("last_tick_at")
    now = datetime.now(timezone.utc)
    if not last_tick:
        clocks["last_tick_at"] = now.isoformat().replace("+00:00", "Z")
        return False
    prev = datetime.fromisoformat(str(last_tick).replace("Z", "+00:00"))
    elapsed_ms = max(0, int((now - prev).total_seconds() * 1000))
    turn = game.get("current_turn") or ChessBoard(game["fen"]).current_turn_name()
    key = "white_ms" if turn == "white" else "black_ms"
    remaining = max(0, int(clocks.get(key, 0)) - elapsed_ms)
    clocks[key] = remaining
    clocks["last_tick_at"] = now.isoformat().replace("+00:00", "Z")
    if remaining <= 0:
        game["status"] = "timeout"
        game["winner"] = "black" if turn == "white" else "white"
        return True
    return False

def serialize_game(g: dict[str, Any]) -> dict[str, Any]:
    board = _restore_game_board(g)
    return {
        "game_id": g["game_id"],
        "status": g["status"],
        "level": g["level"],
        "game_mode": g.get("game_mode", "classic"),
        "playstyle": g.get("playstyle", "balanced"),
        "resolved_playstyle": g.get("resolved_playstyle", "balanced"),
        "opponent": g.get("opponent", "stockfish"),
        "engine_label": g.get("engine_label", "Stockfish 19"),
        "adaptive_elo": g.get("adaptive_elo", 1200),
        "custom_elo": g.get("custom_elo"),
        "player_color": g["player_color"],
        "starter_mode": g["starter_mode"],
        "starter_note": g["starter_note"],
        "current_turn": board.current_turn_name(),
        "fen": g["fen"],
        "initial_fen": g.get("initial_fen", START_FEN),
        "is_check": board.is_in_check(),
        "is_checkmate": board.is_checkmate(),
        "is_draw": board.is_draw(),
        "winner": g.get("winner"),
        "moves": g.get("moves", []),
        "captured": g.get("captured", {"white": [], "black": []}),
        "last_move": g.get("last_move"),
        "engine_eval": g.get("engine_eval"),
        "last_player_feedback": g.get("last_player_feedback"),
        "time_control": g.get("time_control"),
        "clocks": g.get("clocks"),
        "survival_lives": g.get("survival_lives"),
        "puzzle_meta": (
            {k: v for k, v in g["puzzle_meta"].items() if k != "solution_uci"}
            if g.get("puzzle_meta") and g.get("status") == "active" and not g["puzzle_meta"].get("solved")
            else g.get("puzzle_meta")
        ),
        "challenge_title": g.get("challenge_title"),
    }


def _finalize_game(game: dict[str, Any], user_id: str, request_id: str) -> tuple[int, list[dict[str, Any]]]:
    game["finished_at"] = utc_now_iso()
    fresh_user = db.find_user_by_id(user_id)
    xp_awarded = 0
    newly_unlocked: list[dict[str, Any]] = []

    if fresh_user:
        wins = int(fresh_user.get("wins", 0))
        losses = int(fresh_user.get("losses", 0))
        draws = int(fresh_user.get("draws", 0))
        streak = int(fresh_user.get("win_streak", 0))
        player_won = game.get("winner") == game.get("player_color")
        is_draw = game.get("winner") == "draw"

        if is_draw:
            draws += 1
            streak = 0
            xp_awarded = 30
        elif player_won:
            wins += 1
            streak += 1
            xp_awarded = 60 + (15 if game.get("level") in ("advanced", "expert") else 0)
        else:
            losses += 1
            streak = 0
            xp_awarded = 20

        elo = int(fresh_user.get("adaptive_elo", 1200))
        if game.get("level") == "intermediate":
            if player_won:
                elo = min(1850, max(1100, int(game.get("adaptive_elo", elo)) + 25))
            elif not is_draw:
                elo = min(1850, max(1100, int(game.get("adaptive_elo", elo)) - 20))
            else:
                elo = int(game.get("adaptive_elo", elo))
        game["adaptive_elo"] = elo
        game["adaptive_elo_after"] = elo

        achievements = list(fresh_user.get("achievements") or [])
        owned_ids = {a["id"] for a in achievements}

        def unlock(aid: str, title: str, desc: str) -> None:
            if aid not in owned_ids:
                item = {"id": aid, "title": title, "description": desc, "unlocked_at": utc_now_iso()}
                achievements.append(item)
                newly_unlocked.append(item)
                owned_ids.add(aid)

        games_played = int(fresh_user.get("games_played", 0)) + 1
        if games_played == 1:
            unlock("first_game", "Перша партія", "Зіграно першу завершену партію в ChessMind 3D.")
        if player_won:
            unlock("first_win", "Перша перемога", "Здобуто першу перемогу над AI-суперником.")
        if streak >= 3:
            unlock("streak_3", "Серія з 3 перемог", "Виграно 3 партії поспіль!")

        today = utc_today_key()
        dc = dict(fresh_user.get("daily_challenge") or default_daily_challenge(today))
        if dc.get("date") != today:
            dc = default_daily_challenge(today)
        if not dc.get("completed"):
            dc["progress"] = min(int(dc["target"]), int(dc.get("progress", 0)) + 1)
            if dc["progress"] >= int(dc["target"]):
                dc["completed"] = True
                xp_awarded += int(dc.get("reward_xp", 80))

        game["xp_awarded"] = xp_awarded
        total_xp = int(fresh_user.get("xp", 0)) + xp_awarded
        db.update_user_stats(
            user_id,
            adaptive_elo=elo,
            games_played=games_played,
            wins=wins,
            losses=losses,
            draws=draws,
            xp=total_xp,
            xp_level=compute_xp_level(total_xp),
            win_streak=streak,
            best_win_streak=max(int(fresh_user.get("best_win_streak", 0)), streak),
            achievements=achievements,
            daily_challenge=dc,
        )

    db.save_game(game)
    # Trigger asynchronous post-game Stockfish analysis in Python thread pool
    game_analysis_service.enqueue_analysis(
        game_id=game["game_id"],
        owner_id=game["owner_id"],
        initial_fen=game.get("initial_fen", START_FEN),
        moves=game.get("moves", []),
        player_color=game["player_color"],
        request_id=request_id,
    )
    return xp_awarded, newly_unlocked


def create_game(user: dict[str, Any], body: dict[str, Any], request_id: str) -> dict[str, Any]:
    level = body.get("level") if body.get("level") in ("beginner", "intermediate", "advanced", "expert") else "intermediate"
    game_mode = (
        body.get("game_mode")
        if body.get("game_mode") in ("classic", "blitz", "rapid", "puzzle", "survival", "training", "challenge", "custom")
        else "classic"
    )
    playstyle = (
        body.get("playstyle")
        if body.get("playstyle") in ("balanced", "aggressive", "defensive", "tactical", "positional", "random")
        else "balanced"
    )
    resolved_playstyle = _resolve_playstyle(playstyle)
    starter_mode = body.get("starter_mode") if body.get("starter_mode") in ("random", "white", "black") else "random"

    custom_elo = None
    if isinstance(body.get("custom_elo"), (int, float)):
        custom_elo = max(800, min(2800, int(round(float(body["custom_elo"])))))

    fen = START_FEN
    puzzle_meta = None
    challenge_title = None
    forced_color = None

    if game_mode == "puzzle":
        idx = int(body.get("puzzle_index")) if isinstance(body.get("puzzle_index"), int) else random.randrange(len(PUZZLE_BANK))
        puz = PUZZLE_BANK[abs(idx) % len(PUZZLE_BANK)]
        fen = puz["fen"]
        forced_color = puz["player_color"]
        puzzle_meta = {
            "puzzle_id": puz["puzzle_id"],
            "title": puz["title"],
            "theme": puz["theme"],
            "goal": puz["goal"],
            "solution_uci": list(puz["solution_uci"]),
            "solved": False,
        }
    elif game_mode == "challenge":
        idx = int(body.get("challenge_index")) if isinstance(body.get("challenge_index"), int) else random.randrange(len(CHALLENGE_BANK))
        ch = CHALLENGE_BANK[abs(idx) % len(CHALLENGE_BANK)]
        fen = ch["fen"]
        forced_color = ch["player_color"]
        challenge_title = f"{ch['title']} — {ch['description']}"
    elif game_mode == "custom" and isinstance(body.get("custom_fen"), str) and body["custom_fen"].strip():
        candidate_fen = body["custom_fen"].strip()
        ChessBoard(candidate_fen)  # raises ValueError if invalid
        fen = candidate_fen

    board = ChessBoard(fen)
    if forced_color:
        player_color = forced_color
    elif starter_mode == "white":
        player_color = "white"
    elif starter_mode == "black":
        player_color = "black"
    else:
        player_color = random.choice(["white", "black"])

    time_control = None
    clocks = None
    if game_mode == "blitz":
        time_control = {"initial_sec": 300, "increment_sec": 3, "label": "5+3 Бліц"}
        clocks = {
            "white_ms": 300000,
            "black_ms": 300000,
            "last_tick_at": utc_now_iso()
        }
    elif game_mode == "rapid":
        time_control = {"initial_sec": 600, "increment_sec": 5, "label": "10+5 Рапід"}
        clocks = {
            "white_ms": 600000,
            "black_ms": 600000,
            "last_tick_at": utc_now_iso()
        }
    elif game_mode == "custom" and (body.get("time_minutes") or body.get("increment_sec")):
        mins = max(1, min(60, int(body.get("time_minutes") or 5)))
        inc = max(0, min(60, int(body.get("increment_sec") or 0)))
        time_control = {"initial_sec": mins * 60, "increment_sec": inc, "label": f"{mins}+{inc} Власний"}
        clocks = {"white_ms": mins * 60000, "black_ms": mins * 60000, "last_tick_at": utc_now_iso()}

    fresh_user = db.find_user_by_id(user["user_id"])
    adaptive_elo = int(fresh_user["adaptive_elo"]) if fresh_user else int(user.get("adaptive_elo", 1200))
    opponent = "maia" if level in ("beginner", "intermediate") else "stockfish"
    starter_note = (
        f"Ви граєте за {'Білих' if player_color == 'white' else 'Чорних'}. "
        + ("Ваш перший хід!" if board.current_turn_name() == player_color else "Першим ходить AI-суперник.")
    )

    game: dict[str, Any] = {
        "game_id": str(uuid.uuid4()),
        "owner_id": user["user_id"],
        "username": user["username"],
        "level": level,
        "game_mode": game_mode,
        "playstyle": playstyle,
        "resolved_playstyle": resolved_playstyle,
        "opponent": opponent,
        "engine_label": "Maia-style / Stockfish 19" if opponent == "maia" else "Stockfish 19",
        "adaptive_elo": adaptive_elo,
        "custom_elo": custom_elo,
        "player_color": player_color,
        "starter_mode": starter_mode,
        "starter_note": starter_note,
        "current_turn": board.current_turn_name(),
        "status": "active",
        "winner": None,
        "fen": fen,
        "initial_fen": fen,
        "moves": [],
        "captured": {"white": [], "black": []},
        "last_move": None,
        "engine_eval": None,
        "last_player_feedback": None,
        "time_control": time_control,
        "clocks": clocks,
        "survival_lives": 3 if game_mode == "survival" else None,
        "puzzle_meta": puzzle_meta,
        "challenge_title": challenge_title,
        "mistakes_count": 0,
        "blunders_count": 0,
        "created_at": utc_now_iso(),
        "finished_at": None,
        "last_updated_at": utc_now_iso(),
    }

    # If AI moves first (player chose Black), compute AI opening move immediately
    if board.current_turn_name() != player_color and not board.is_checkmate() and not board.is_draw():
        reply = compute_engine_reply(game, request_id)
        game["engine_label"] = reply["engine_label"]
        if reply.get("uci"):
            mv, san = board.push_uci(reply["uci"])
            snap = reply.get("eval_snapshot") or {}
            eval_cp = int(round(snap["evaluation"] * 100)) if snap.get("evaluation") is not None else None
            ai_color = "black" if player_color == "white" else "white"
            game["moves"].append(
                {
                    "ply": 1,
                    "san": san,
                    "uci": mv.uci,
                    "from": mv.from_sq,
                    "to": mv.to_sq,
                    "color": ai_color,
                    "piece": mv.piece.lower(),
                    "captured": mv.captured.lower() if mv.captured else None,
                    "fen": board.fen(),
                    "timestamp": utc_now_iso(),
                    "engine": reply["engine_label"],
                    "eval_cp": eval_cp,
                    "mate": snap.get("mate"),
                }
            )
            if mv.captured:
                game["captured"][ai_color].append(mv.captured.lower())
            game["last_move"] = {"from": mv.from_sq, "to": mv.to_sq}
            game["fen"] = board.fen()
            game["current_turn"] = board.current_turn_name()
            game["engine_eval"] = {
                "evaluation": snap.get("evaluation"),
                "mate": snap.get("mate"),
                "bestmove": snap.get("bestmove"),
                "depth": snap.get("depth"),
                "source": snap.get("source"),
            }
    if game.get("clocks"):
        game["clocks"]["last_tick_at"] = utc_now_iso()

    db.save_game(game)
    emit_telemetry("INFO", f"Created game {game['game_id']} ({level}/{game_mode})", request_id, component="service")
    return serialize_game(game)


def apply_player_move(game: dict[str, Any], uci_move: str, user_id: str, request_id: str) -> dict[str, Any]:
    with _get_game_lock(game["game_id"]):
        # Route handlers load game records before calling this function. A
        # concurrent request may have committed while this request waited for
        # the lock, so refresh the snapshot before applying the move.
        latest_game = db.get_game(game["game_id"])
        if latest_game is None:
            raise ValueError("РџР°СЂС‚С–СЋ РЅРµ Р·РЅР°Р№РґРµРЅРѕ.")
        game.clear()
        game.update(latest_game)
        return _apply_player_move_unlocked(game, uci_move, user_id, request_id)


def _apply_player_move_unlocked(
    game: dict[str, Any],
    uci_move: str,
    user_id: str,
    request_id: str,
) -> dict[str, Any]:
    if game.get("status") != "active":
        raise ValueError("Партія вже завершена.")

    if _sync_clocks_elapsed(game):
        _finalize_game(game, user_id, request_id)
        return serialize_game(game)

    board = _restore_game_board(game)
    player_color = game["player_color"]
    if board.current_turn_name() != player_color:
        raise ValueError("Зараз черга ходу суперника.")

    fen_before = board.fen()
    ply = len(game.get("moves", [])) + 1
    feedback = evaluate_player_move(fen_before, uci_move, player_color, ply, request_id)
    mv, san = board.push_uci(uci_move)

    if mv.captured:
        game["captured"][player_color].append(mv.captured.lower())

    game["moves"].append(
        {
            "ply": ply,
            "san": san,
            "uci": mv.uci,
            "from": mv.from_sq,
            "to": mv.to_sq,
            "color": player_color,
            "piece": mv.piece.lower(),
            "captured": mv.captured.lower() if mv.captured else None,
            "fen": board.fen(),
            "timestamp": utc_now_iso(),
            "eval_cp": feedback.get("eval_cp"),
            "mate": feedback.get("mate"),
            "bestmove": feedback.get("bestmove"),
            "quality": feedback.get("quality"),
            "cp_loss": feedback.get("cp_loss"),
            "mistake_note": feedback.get("note"),
        }
    )
    game["last_move"] = {"from": mv.from_sq, "to": mv.to_sq}
    game["fen"] = board.fen()
    game["current_turn"] = board.current_turn_name()
    game["last_player_feedback"] = {
        "ply": ply,
        "move": san,
        "quality": feedback["quality"],
        "cp_loss": feedback["cp_loss"],
        "bestmove": feedback.get("bestmove"),
        "note": feedback["note"],
    }

    if feedback["quality"] == "mistake":
        game["mistakes_count"] = int(game.get("mistakes_count", 0)) + 1
    elif feedback["quality"] == "blunder":
        game["blunders_count"] = int(game.get("blunders_count", 0)) + 1

    # Adaptive Elo during intermediate games
    if game.get("level") == "intermediate":
        deltas = {"best": 6, "good": 2, "inaccuracy": -3, "mistake": -8, "blunder": -14}
        cur_elo = int(game.get("adaptive_elo", 1200))
        game["adaptive_elo"] = max(1100, min(1850, cur_elo + deltas.get(feedback["quality"], 0)))

# Increment player clock
    if game.get("clocks") and game.get("time_control"):
        inc_ms = int(game["time_control"].get("increment_sec", 0)) * 1000
        key = "white_ms" if player_color == "white" else "black_ms"
        game["clocks"][key] = int(game["clocks"].get(key, 0)) + inc_ms
        game["clocks"]["last_tick_at"] = utc_now_iso()

    snap = feedback.get("eval_snapshot") or {}
    game["engine_eval"] = {
        "evaluation": snap.get("evaluation"),
        "mate": snap.get("mate"),
        "bestmove": snap.get("bestmove"),
        "depth": snap.get("depth"),
        "source": snap.get("source"),
    }

    # Mode-specific rules: puzzle & survival
    if game.get("game_mode") == "puzzle" and game.get("puzzle_meta"):
        sol = game["puzzle_meta"].get("solution_uci") or []
        if mv.uci in sol:
            game["puzzle_meta"]["solved"] = True
            game["status"] = "solved"
            game["winner"] = player_color

    if game.get("game_mode") == "survival" and game.get("survival_lives") is not None:
        if feedback["quality"] in ("mistake", "blunder"):
            game["survival_lives"] = max(0, int(game["survival_lives"]) - 1)
            if game["survival_lives"] <= 0:
                game["status"] = "survival_over"
                game["winner"] = "black" if player_color == "white" else "white"

    # Terminal check after player move
    if game["status"] == "active":
        if board.is_checkmate():
            game["status"] = "checkmate"
            game["winner"] = player_color
        elif board.is_stalemate():
            game["status"] = "stalemate"
            game["winner"] = "draw"
        elif board.is_draw():
            game["status"] = "draw"
            game["winner"] = "draw"

    computer_move = None
    computer_engine = None
    if game["status"] == "active":
        reply = compute_engine_reply(game, request_id)
        computer_engine = reply["engine_label"]
        game["engine_label"] = computer_engine
        if reply.get("uci"):
            ai_mv, ai_san = board.push_uci(reply["uci"])
            if game.get("clocks"):
                game["clocks"]["last_tick_at"] = utc_now_iso()
            computer_move = ai_mv.uci
            ai_color = "black" if player_color == "white" else "white"
            if ai_mv.captured:
                game["captured"][ai_color].append(ai_mv.captured.lower())
            ai_snap = evaluate_position(board.fen(), depth=8, multi_pv=1, request_id=request_id)
            ai_cp = int(round(ai_snap["evaluation"] * 100)) if ai_snap.get("evaluation") is not None else None
            game["moves"].append(
                {
                    "ply": ply + 1,
                    "san": ai_san,
                    "uci": ai_mv.uci,
                    "from": ai_mv.from_sq,
                    "to": ai_mv.to_sq,
                    "color": ai_color,
                    "piece": ai_mv.piece.lower(),
                    "captured": ai_mv.captured.lower() if ai_mv.captured else None,
                    "fen": board.fen(),
                    "timestamp": utc_now_iso(),
                    "engine": computer_engine,
                    "eval_cp": ai_cp,
                    "mate": ai_snap.get("mate"),
                }
            )
            game["last_move"] = {"from": ai_mv.from_sq, "to": ai_mv.to_sq}
            game["fen"] = board.fen()
            game["current_turn"] = board.current_turn_name()
            game["engine_eval"] = {
                "evaluation": ai_snap.get("evaluation"),
                "mate": ai_snap.get("mate"),
                "bestmove": ai_snap.get("bestmove"),
                "depth": ai_snap.get("depth"),
                "source": ai_snap.get("source"),
            }
            if board.is_checkmate():
                game["status"] = "checkmate"
                game["winner"] = ai_color
            elif board.is_stalemate():
                game["status"] = "stalemate"
                game["winner"] = "draw"
            elif board.is_draw():
                game["status"] = "draw"
                game["winner"] = "draw"

    xp_awarded = 0
    unlocked: list[dict[str, Any]] = []
    if game["status"] != "active":
        xp_awarded, unlocked = _finalize_game(game, user_id, request_id)
    else:
        db.save_game(game)

    res = serialize_game(game)
    res["move"] = mv.uci
    res["computer_move"] = computer_move
    res["computer_engine"] = computer_engine
    res["xp_awarded"] = xp_awarded
    res["unlocked_achievements"] = unlocked
    return res


def resign_game(game: dict[str, Any], user_id: str, request_id: str) -> dict[str, Any]:
    with _get_game_lock(game["game_id"]):
        return _resign_game_unlocked(game, user_id, request_id)


def _resign_game_unlocked(game: dict[str, Any], user_id: str, request_id: str) -> dict[str, Any]:
    if game.get("status") != "active":
        return serialize_game(game)
    if _sync_clocks_elapsed(game):
        _finalize_game(game, user_id, request_id)
        return serialize_game(game)
    game["status"] = "resigned"
    game["winner"] = "black" if game["player_color"] == "white" else "white"
    _finalize_game(game, user_id, request_id)
    emit_telemetry("INFO", f"Player resigned game {game['game_id']}", request_id, component="service")
    return serialize_game(game)
