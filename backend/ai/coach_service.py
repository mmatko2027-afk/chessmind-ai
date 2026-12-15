from __future__ import annotations

from typing import Any

from ..chess_core import ChessBoard
from ..stockfish_engine import evaluate_position
from .errors import ProviderError
from .gateway import ai_gateway
from .speech import speak_text as speech_speak_text
from .speech import transcribe_audio as speech_transcribe_audio


def _evaluation_source_category(source: Any) -> str:
    value = str(source or "").lower()
    if "stockfish" in value or value == "stockfish":
        return "stockfish"
    if "cloud" in value or "lichess" in value:
        return "cloud"
    if "heuristic" in value:
        return "heuristic"
    return "unknown"

def _pv_uci_to_san(
    board: ChessBoard,
    pv_uci: list[str],
    max_plies: int = 6
) -> list[str]:
    probe = board.clone()
    out: list[str] = []

    for u in pv_uci[:max_plies]:
        try:
            _, san = probe.push_uci(u)
            out.append(san)
        except Exception:
            break

    return out
class ChessOrchestrator:
    def prepare_context(
        self,
        *,
        fen: str,
        level: str,
        question: str,
        mode: str,
        moves: list[dict[str, Any]] | None = None,
        initial_fen: str | None = None,
        conversation_history: list[dict[str, str]] | None = None,
        depth: int = 10,
        simulate_error: str = "none",
        request_id: str = "-",

    ) -> tuple[dict[str, Any], dict[str, Any]]:
        board = ChessBoard(fen)
        eval_snap = evaluate_position(fen, depth=depth, multi_pv=3, request_id=request_id)
        evaluation_source = _evaluation_source_category(eval_snap.get("source"))
        best_uci = eval_snap.get("bestmove")
        best_san = board.uci_to_san(best_uci) if best_uci else None
        eval_cp = int(round(eval_snap["evaluation"] * 100)) if eval_snap.get("evaluation") is not None else None
        all_legal = board.legal_moves()

        legal_san_all = [
            board.move_to_san(m, all_legal)
            for m in all_legal
        ]

        legal_uci_all = [
            m.uci
            for m in all_legal
        ]

        # Зберігаємо останні 12 ходів у SAN або UCI форматі для контексту підказки.
        move_history = [str(m.get("san") or m.get("uci")) for m in (moves or [])[-12:]]
        # Перетворюємо три найкращі варіанти Stockfish із UCI у SAN.
        multipv_lines: list[dict[str, Any]] = []

        for ln in (eval_snap.get("lines") or [])[:3]:
            pv_san = _pv_uci_to_san(
                board,
                ln.get("pv") or [],
                max_plies=6
            )

            if pv_san:
                multipv_lines.append({
                    "rank": ln.get("multipv"),
                    "move_san": pv_san[0],
                    "cp": ln.get("cp"),
                    "mate": ln.get("mate"),
                    "pv_san": pv_san,
                })

        # Формуємо інформацію про останній хід гравця.
        last_move_eval = None

        if moves:
            last_eval_idx = next(
                (
                    i
                    for i in range(len(moves) - 1, -1, -1)
                    if moves[i].get("quality") is not None
                ),
                len(moves) - 1,
            )
            last_m = moves[last_eval_idx]
            prev_m = moves[last_eval_idx - 1] if last_eval_idx > 0 else None
            prev_eval_cp = prev_m.get("eval_cp") if prev_m else None
            best_prev_san = None
            if last_m.get("bestmove"):
                prev_fen = (
                    prev_m.get("fen")
                    if prev_m and prev_m.get("fen")
                    else initial_fen
                )
                if prev_fen:
                    best_prev_san = ChessBoard(prev_fen).uci_to_san(last_m["bestmove"])

            last_move_eval = {
                "san": last_m.get("san"),
                "color": last_m.get("color"),
                "quality": last_m.get("quality"),
                "cp_loss": last_m.get("cp_loss"),
                "prev_eval_cp": prev_eval_cp,
                "bestmove_uci": last_m.get("bestmove"),
                "bestmove_san": best_prev_san,
                "eval_cp": last_m.get("eval_cp"),
                "note": last_m.get("mistake_note"),
            }

        ctx = {
            "fen": fen,
            "side_to_move": board.current_turn_name(),
            "level": level,
            "mode": mode,
            "question": question,
            "bestmove_uci": best_uci,
            "bestmove_san": best_san,
            "eval_cp": eval_cp,
            "mate": eval_snap.get("mate"),
            "evaluation_source": evaluation_source,
            "move_history": move_history,
            "multipv_lines": multipv_lines,
            "last_move_eval": last_move_eval,
            "conversation_history": conversation_history or [],
            "simulate_error": simulate_error,
            "legal_moves_san": legal_san_all,
            "legal_moves_uci": legal_uci_all,
        }
        return ctx, eval_snap

orchestrator = ChessOrchestrator()


class ChessService:
    def transcribe_audio(
        self, *, audio_base64: str, mime_type: str, user: dict[str, Any], request_id: str
    ) -> dict[str, Any]:
        return speech_transcribe_audio(
            audio_base64=audio_base64, mime_type=mime_type, user=user, request_id=request_id
        )

    def speak_text(
        self, *, text: str, user: dict[str, Any], request_id: str
    ) -> dict[str, Any]:
        return speech_speak_text(text=text, user=user, request_id=request_id)

    def generate_hint(
        self,
        game,
        request_id: str | None = None
    ) -> dict[str, Any]:
        ctx, eval_snap = orchestrator.prepare_context(
            fen=game["fen"],
            level=game.get("level", "intermediate"),
            question="Дай тактичну або позиційну підказку для поточного ходу і поясни, чому вона сильна.",
            mode="hint",
            moves=game.get("moves", []),
            initial_fen=game.get("initial_fen"),
            depth=10,
            request_id=request_id,
        )
        if eval_snap.get("source") != "stockfish-19-local":
            raise ProviderError(
                "stockfish_unavailable",
                "Локальний Stockfish недоступний. Перевірте встановлення рушія та спробуйте ще раз.",
                503,
                True,
            )

        best_uci = eval_snap.get("bestmove")
        hint_move = None
        if best_uci and len(best_uci) >= 4:
            hint_move = {
                "from": best_uci[:2],
                "to": best_uci[2:4],
                "uci": best_uci,
                "san": ctx.get("bestmove_san"),
            }
        best_san = ctx.get("bestmove_san")
        evaluation = eval_snap.get("evaluation")
        mate = eval_snap.get("mate")
        if mate is not None:
            advantage = "білим" if mate > 0 else "чорним"
            eval_text = f"мат у {abs(mate)} на користь {advantage}"
        elif evaluation is not None:
            advantage = "білим" if evaluation > 0 else "чорним" if evaluation < 0 else "обом сторонам однаково"
            eval_text = f"{abs(evaluation):.2f} п. на користь {advantage}"
        else:
            eval_text = "оцінка недоступна"

        move_text = best_san or best_uci or "ходу не знайдено"
        coach = {
            "answer": (
                f"Stockfish 19 проаналізував позицію на глибині {eval_snap.get('depth') or 0}. "
                f"Оцінка: {eval_text}. Найкраще продовження за рушієм: {move_text}."
            ),
            "suggestion": f"Розгляньте хід {move_text}." if best_san or best_uci else "У цій позиції немає доступного ходу.",
            "suggested_move": best_san or best_uci or "",
            "suggestion_valid": bool(best_san),
            "matches_stockfish": bool(best_san),
            "request_id": request_id,
            "has_enough_data": True,
            "missing_information": [],
            "provider": "stockfish",
            "model": "Stockfish 19",
            "fallback_used": False,
            "latency_ms": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cost": 0.0,
            "stockfish_hint": best_san or best_uci,
            "evaluation_source": _evaluation_source_category(eval_snap.get("source")),
        }
        return {
            "hint_move": hint_move,
            "engine_eval": {
                "evaluation": eval_snap.get("evaluation"),
                "mate": eval_snap.get("mate"),
                "bestmove": best_uci,
                "depth": eval_snap.get("depth"),
                "source": eval_snap.get("source"),
            },
            "coach": coach,
        }

    def explain_position(
        self,
        *,
        fen: str,
        level: str,
        question: str,
        moves: list[dict[str, Any]],
        user: dict[str, Any],
        initial_fen: str | None = None,
        conversation_history: list[dict[str, str]] | None = None,
        auto_fallback: bool = True,
        simulate_error: str = "none",
        request_id: str = "-",
    ) -> dict[str, Any]:
        ctx, _ = orchestrator.prepare_context(
            fen=fen,
            level=level,
            question=question,
            mode="explain",
            moves=moves,
            initial_fen=initial_fen,
            conversation_history=conversation_history,
            depth=10,
            simulate_error=simulate_error,
            request_id=request_id,
        )
        return ai_gateway.generate_coach_response(ctx, user=user, auto_fallback=auto_fallback, request_id=request_id)


chess_service = ChessService()
