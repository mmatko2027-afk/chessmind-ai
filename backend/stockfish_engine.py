# Функції для взаємодії з локальним рушієм Stockfish 19, включаючи запуск процесу, аналіз позицій, оцінку ходів гравця та обчислення відповіді AI на основі стилю гри та рівня складності.
from __future__ import annotations

import atexit
from collections import OrderedDict
from copy import deepcopy
import json
import math
import queue
import random
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .chess_core import ChessBoard, LegalMove, PIECE_VALUES
from .config import ROOT_DIR
from .telemetry import emit_telemetry

INFO_LINE_RE = re.compile(r"\bdepth\s+(\d+).*?\bmultipv\s+(\d+).*?\bscore\s+(cp|mate)\s+(-?\d+).*?\bpv\s+(.+)$")
EVALUATION_CACHE_MAX_SIZE = 256
_evaluation_cache: OrderedDict[tuple[str, int, int, bool, int | None], dict[str, Any]] = OrderedDict()
_evaluation_cache_lock = threading.Lock()


class LocalStockfishProcess:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._stdout_lines: queue.Queue[str | None] | None = None
        self._stdout_reader: threading.Thread | None = None
        self._ready = False
        self._disabled = False

    def _find_engine_script(self) -> Path | None:
        bin_dir = ROOT_DIR / "node_modules" / "stockfish" / "bin"
        if not bin_dir.exists():
            return None
        for pattern in ("stockfish-*-lite-single.js", "stockfish-*-single.js", "stockfish-*-asm.js"):
            matches = sorted(bin_dir.glob(pattern))
            if matches:
                return matches[0]
        return None

    def _kill(self) -> None:
        proc = self._proc
        if proc is not None:
            try:
                if proc.poll() is None:
                    try:
                        proc.kill()
                    except ProcessLookupError:
                        pass
                try:
                    proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    if proc.poll() is None:
                        try:
                            proc.kill()
                        except ProcessLookupError:
                            pass
                    proc.wait()
            finally:
                reader = self._stdout_reader
                if reader is not None:
                    reader.join(timeout=1)
                if reader is None or not reader.is_alive():
                    for stream in (proc.stdin, proc.stdout):
                        if stream is not None:
                            try:
                                stream.close()
                            except (OSError, ValueError):
                                pass
                self._proc = None
                self._stdout_lines = None
                self._stdout_reader = None
        self._ready = False

    def close(self) -> None:
        with self._lock:
            self._kill()

    @staticmethod
    def _pump_stdout(proc: subprocess.Popen[str], lines: queue.Queue[str | None]) -> None:
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                lines.put(line)
        except OSError:
            if proc.poll() is None:
                raise
        finally:
            lines.put(None)

    @staticmethod
    def _next_stdout_line(lines: queue.Queue[str | None], timeout_s: float) -> str | None:
        try:
            return lines.get(timeout=max(0.0, timeout_s))
        except queue.Empty:
            return None

    def _ensure_ready(self) -> subprocess.Popen[str]:
        if self._disabled:
            raise RuntimeError("Local Stockfish disabled after failure")
        if self._proc is not None and self._proc.poll() is None and self._ready:
            return self._proc

        node_bin = shutil.which("node")
        script = self._find_engine_script()
        if not node_bin or not script:
            self._disabled = True
            raise RuntimeError("Stockfish 19 WASM binary or Node runtime not found")

        self._kill()
        proc = subprocess.Popen(
            [node_bin, str(script)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        self._proc = proc
        assert proc.stdin is not None and proc.stdout is not None
        output_lines: queue.Queue[str | None] = queue.Queue()
        self._stdout_lines = output_lines
        reader = threading.Thread(
            target=self._pump_stdout,
            args=(proc, output_lines),
            daemon=True,
        )
        self._stdout_reader = reader
        reader.start()
        proc.stdin.write("uci\n")
        proc.stdin.flush()

        deadline = time.monotonic() + 6.0
        saw_uciok = False
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            line = self._next_stdout_line(output_lines, remaining)
            if line is None:
                break
            trimmed = line.strip()
            if trimmed == "uciok":
                saw_uciok = True
                proc.stdin.write("isready\n")
                proc.stdin.flush()
            elif trimmed == "readyok" and saw_uciok:
                self._ready = True
                emit_telemetry("INFO", f"Python Stockfish 19 UCI booted ({script.name})", "boot", component="stockfish")
                return proc

        self._kill()
        raise RuntimeError("Stockfish UCI boot timeout")
# Функція analyze виконує аналіз шахової позиції у форматі FEN за допомогою локального рушія Stockfish, з можливістю обмеження глибини пошуку, кількості варіантів MultiPV, обмеження сили рушія та встановлення рейтингу ELO. Повертає словник з результатами аналізу, включаючи найкращий хід, оцінку позиції та інформацію про лінії ходів.
    def analyze(
        self,
        fen: str,
        *,
        depth: int = 10,
        multi_pv: int = 1,
        limit_strength: bool = False,
        elo: int | None = None,
        timeout_s: float = 6.5,
    ) -> dict[str, Any]:
        with self._lock:
            proc = self._ensure_ready()
            assert proc.stdin is not None and proc.stdout is not None
            output_lines = self._stdout_lines
            if output_lines is None:
                raise RuntimeError("Stockfish stdout reader is not initialized")

            is_black = fen.strip().split(" ")[1:2] == ["b"]
            flip = -1 if is_black else 1

            cmds = [
                f"setoption name MultiPV value {max(1, min(5, multi_pv))}",
                f"setoption name UCI_LimitStrength value {'true' if limit_strength else 'false'}",
            ]
            if limit_strength and elo is not None:
                clamped_elo = max(1320, min(3190, int(round(elo))))
                cmds.append(f"setoption name UCI_Elo value {clamped_elo}")
            cmds.append(f"position fen {fen}")
            cmds.append(f"go depth {max(1, min(20, depth))}")

            for c in cmds:
                proc.stdin.write(c + "\n")
            proc.stdin.flush()

            lines_by_pv: dict[int, dict[str, Any]] = {}
            bestmove: str | None = None
            max_depth = 0
            deadline = time.monotonic() + timeout_s
            timed_out = False

            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
                    break
                line = self._next_stdout_line(output_lines, remaining)
                if not line:
                    timed_out = proc.poll() is None
                    break
                trimmed = line.strip()
                if not trimmed:
                    continue

                if trimmed.startswith("info ") and " pv " in trimmed and " score " in trimmed:
                    m = INFO_LINE_RE.search(trimmed)
                    if m:
                        d_val = int(m.group(1))
                        pv_idx = int(m.group(2))
                        score_kind = m.group(3)
                        score_raw = int(m.group(4))
                        pv_moves = [tok for tok in m.group(5).strip().split() if tok]
                        if pv_moves:
                            cp = score_raw * flip if score_kind == "cp" else None
                            mate = score_raw * flip if score_kind == "mate" else None
                            max_depth = max(max_depth, d_val)
                            lines_by_pv[pv_idx] = {
                                "multipv": pv_idx,
                                "uci": pv_moves[0],
                                "pv": pv_moves,
                                "cp": cp,
                                "mate": mate,
                                "depth": d_val,
                            }
                elif trimmed.startswith("bestmove "):
                    parts = trimmed.split()
                    if len(parts) >= 2 and parts[1] != "(none)":
                        bestmove = parts[1]
                    break
            if timed_out:
                # Timeout reached: ask Stockfish to stop cleanly
                try:
                    proc.stdin.write("stop\n")
                    proc.stdin.flush()
                    stop_end = time.monotonic() + 0.8
                    got_bestmove = False
                    while True:
                        remaining = stop_end - time.monotonic()
                        if remaining <= 0:
                            break
                        line = self._next_stdout_line(output_lines, remaining)
                        if not line:
                            break
                        if line.strip().startswith("bestmove "):
                            parts = line.strip().split()
                            if len(parts) >= 2 and parts[1] != "(none)":
                                bestmove = parts[1]
                            got_bestmove = True
                            break
                    if not got_bestmove:
                        self._kill()
                except OSError:
                    self._kill()

            sorted_lines = [lines_by_pv[k] for k in sorted(lines_by_pv.keys())]
            top = sorted_lines[0] if sorted_lines else None
            eval_pawns = round(top["cp"] / 100.0, 2) if (top and top["cp"] is not None) else None
            mate_val = top["mate"] if top else None
            return {
                "bestmove": bestmove or (top["uci"] if top else None),
                "evaluation": eval_pawns,
                "mate": mate_val,
                "depth": max_depth or depth,
                "lines": sorted_lines,
                "source": "stockfish-19-local",
            }


local_stockfish = LocalStockfishProcess()
atexit.register(local_stockfish.close)


def _query_lichess_cloud_eval(fen: str, multi_pv: int = 3) -> dict[str, Any] | None:
    try:
        url = (
            "https://lichess.org/api/cloud-eval?"
            + urllib.parse.urlencode({"fen": fen, "multiPv": max(1, min(5, multi_pv))})
        )
        req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "ChessMind-Python/1.0"})
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            if resp.status != 200:
                return None
            data = json.loads(resp.read().decode("utf-8"))
        pvs = data.get("pvs") or []
        if not pvs:
            return None
        lines: list[dict[str, Any]] = []
        for idx, pv in enumerate(pvs, start=1):
            moves_str = str(pv.get("moves") or "").strip()
            tokens = moves_str.split()
            if not tokens:
                continue
            cp = int(pv["cp"]) if "cp" in pv and pv["cp"] is not None else None
            mate = int(pv["mate"]) if "mate" in pv and pv["mate"] is not None else None
            lines.append(
                {
                    "multipv": idx,
                    "uci": tokens[0],
                    "pv": tokens,
                    "cp": cp,
                    "mate": mate,
                    "depth": int(data.get("depth") or 18),
                }
            )
        if not lines:
            return None
        top = lines[0]
        return {
            "bestmove": top["uci"],
            "evaluation": round(top["cp"] / 100.0, 2) if top["cp"] is not None else None,
            "mate": top["mate"],
            "depth": int(data.get("depth") or 18),
            "lines": lines,
            "source": "lichess-cloud-eval",
        }
    except Exception:
        return None


def _heuristic_eval(fen: str) -> dict[str, Any]:
    board = ChessBoard(fen)
    legal = board.legal_moves()
    if not legal:
        return {"bestmove": None, "evaluation": 0.0, "mate": None, "depth": 1, "lines": [], "source": "python-heuristic"}

    is_white = board.turn == "w"
    scored: list[tuple[int, LegalMove]] = []
    for mv in legal:
        c = board.clone()
        c._apply_raw(mv)
        mat = c.material_eval_cp()
        score_for_mover = mat if is_white else -mat
        if c.is_in_check():
            score_for_mover += 45
        if mv.captured:
            score_for_mover += PIECE_VALUES.get(mv.captured.lower(), 100) // 2
        scored.append((score_for_mover, mv))

    scored.sort(key=lambda x: x[0], reverse=True)
    lines = []
    for idx, (sc, mv) in enumerate(scored[:5], start=1):
        cp_white = sc if is_white else -sc
        lines.append({"multipv": idx, "uci": mv.uci, "pv": [mv.uci], "cp": cp_white, "mate": None, "depth": 1})
    top = lines[0]
    return {
        "bestmove": top["uci"],
        "evaluation": round(top["cp"] / 100.0, 2),
        "mate": None,
        "depth": 1,
        "lines": lines,
        "source": "python-heuristic",
    }

# функція для оцінки позиції за допомогою локального рушія Stockfish або, у разі помилки, через хмарний API Lichess або евристичну оцінку.
def evaluate_position(
    fen: str,
    *,
    depth: int = 10,
    multi_pv: int = 1,
    limit_strength: bool = False,
    elo: int | None = None,
    request_id: str = "-",
) -> dict[str, Any]:
    cache_key = (fen, depth, multi_pv, limit_strength, elo)
    with _evaluation_cache_lock:
        cached = _evaluation_cache.get(cache_key)
        if cached is not None:
            _evaluation_cache.move_to_end(cache_key)
            return deepcopy(cached)
    try:
        result = local_stockfish.analyze(
            fen,
            depth=depth,
            multi_pv=multi_pv,
            limit_strength=limit_strength,
            elo=elo,
        )
    except Exception as exc:
        emit_telemetry("WARNING", f"Local Stockfish fallback triggered: {exc}", request_id, component="stockfish")
        cloud = _query_lichess_cloud_eval(fen, multi_pv=multi_pv)
        if cloud:
            result = cloud
        else:
            result = _heuristic_eval(fen)
    with _evaluation_cache_lock:
        _evaluation_cache[cache_key] = deepcopy(result)
        _evaluation_cache.move_to_end(cache_key)
        while len(_evaluation_cache) > EVALUATION_CACHE_MAX_SIZE:
            _evaluation_cache.popitem(last=False)
    return result


def line_cp_for_side(line: dict[str, Any], side: str) -> int:
    sign = 1 if side == "white" else -1
    if line.get("mate") is not None:
        m = int(line["mate"]) * sign
        return (30000 - abs(m) * 100) if m > 0 else (-30000 + abs(m) * 100)
    return int(line.get("cp") or 0) * sign


def evaluate_player_move(
    fen_before: str,
    uci_move: str,
    player_color: str,
    ply: int,
    request_id: str = "-",
) -> dict[str, Any]:
    board = ChessBoard(fen_before)
    pre_eval = evaluate_position(fen_before, depth=8, multi_pv=1, request_id=request_id)
    bestmove = pre_eval.get("bestmove")
    best_line = (pre_eval.get("lines") or [None])[0]
    best_cp = line_cp_for_side(best_line, player_color) if best_line else 0

    try:
        mv_obj, san = board.push_uci(uci_move)
    except Exception:
        return {
            "ply": ply,
            "move": uci_move,
            "quality": "good",
            "cp_loss": 0,
            "eval_cp": best_cp if player_color == "white" else -best_cp,
            "mate": pre_eval.get("mate"),
            "bestmove": bestmove,
            "note": "Хід прийнято.",
        }

    after_fen = board.fen()
    post_eval = evaluate_position(after_fen, depth=8, multi_pv=1, request_id=request_id)
    post_line = (post_eval.get("lines") or [None])[0]
    after_cp = line_cp_for_side(post_line, player_color) if post_line else 0

    if bestmove and mv_obj.uci == bestmove:
        cp_loss = 0
    else:
        cp_loss = max(0, best_cp - after_cp)

    if cp_loss <= 18 or (bestmove and mv_obj.uci == bestmove):
        quality = "best"
        note = f"Чудовий точний хід {san}."
    elif cp_loss <= 55:
        quality = "good"
        note = f"Надійний хід {san}."
    elif cp_loss <= 125:
        quality = "inaccuracy"
        note = f"Неточність {san} (-{(cp_loss / 100):.2f} п.). Краще було розглянути {bestmove or 'інший розвиток'}."
    elif cp_loss <= 260:
        quality = "mistake"
        note = f"Помилка {san} (-{(cp_loss / 100):.2f} п.). Сильніший ресурс: {bestmove or 'кращий захист'}."
    else:
        quality = "blunder"
        note = f"Грубий зівок {san} (-{(cp_loss / 100):.2f} п.)! Найкращим був хід {bestmove or '—'}."

    # evaluate_position normalizes UCI scores to White's perspective even
    # when the resulting position has Black to move.
    eval_white_cp = int(round((post_eval.get("evaluation") or 0.0) * 100))
    return {
        "ply": ply,
        "move": san,
        "quality": quality,
        "cp_loss": int(cp_loss),
        "eval_cp": eval_white_cp,
        "mate": post_eval.get("mate"),
        "bestmove": bestmove,
        "note": note,
        "eval_snapshot": post_eval,
    }


def _score_candidate(
    board_before: ChessBoard,
    line: dict[str, Any],
    *,
    ai_color: str,
    playstyle: str,
    recent_moves: list[dict[str, Any]],
) -> float:
    base = float(line_cp_for_side(line, ai_color))
    uci = line["uci"]
    try:
        probe = board_before.clone()
        mv, _ = probe.push_uci(uci)
    except Exception:
        return base

    bonus = 0.0
    if playstyle == "aggressive":
        if mv.captured:
            bonus += 24
        if probe.is_in_check():
            bonus += 32
        if mv.piece.lower() in ("q", "n", "b") and mv.to_sq[1] in ("4", "5", "6", "7", "3", "2"):
            bonus += 10
    elif playstyle == "defensive":
        if mv.is_castling:
            bonus += 42
        if mv.captured:
            bonus += 14
        if not probe.is_in_check():
            bonus += 8
    elif playstyle == "tactical":
        if mv.captured or probe.is_in_check() or mv.promotion:
            bonus += 35
    elif playstyle == "positional":
        if mv.is_castling:
            bonus += 25
        if mv.to_sq in ("d4", "e4", "d5", "e5", "c4", "c5", "f4", "f5"):
            bonus += 18
        if mv.piece.lower() in ("n", "b") and mv.from_sq[1] in ("1", "8"):
            bonus += 16

    # Anti-repetition penalty (-160cp) for shuffling the same piece back & forth
    ai_recent = [m for m in recent_moves if m.get("color") == ai_color][-3:]
    if ai_recent:
        last_ai = ai_recent[-1]
        if last_ai.get("to") == mv.from_sq and last_ai.get("from") == mv.to_sq:
            bonus -= 160.0
        elif any(m.get("uci") == uci for m in ai_recent):
            bonus -= 95.0

    # Also penalize repeating board position unless tactically forced
    rep_key = probe._rep_key()
    if board_before.position_counts.get(rep_key, 0) >= 1 and base < 150:
        bonus -= 140.0

    return base + bonus


def _softmax_sample(candidates: list[tuple[float, dict[str, Any]]], temperature: float, window_cp: int) -> dict[str, Any]:
    if len(candidates) == 1 or temperature <= 0:
        return candidates[0][1]
    best_score = max(sc for sc, _ in candidates)
    pool = [(sc, ln) for sc, ln in candidates if (best_score - sc) <= window_cp]
    if not pool:
        pool = [candidates[0]]
    weights = [math.exp(max(-20.0, (sc - best_score) / temperature)) for sc, _ in pool]
    total_w = sum(weights)
    if total_w <= 0:
        return pool[0][1]
    r = random.random() * total_w
    acc = 0.0
    for (sc, ln), w in zip(pool, weights):
        acc += w
        if r <= acc:
            return ln
    return pool[-1][1]


def compute_engine_reply(game: dict[str, Any], request_id: str = "-") -> dict[str, Any]:
    fen = game["fen"]
    level = game.get("level", "intermediate")
    playstyle = game.get("resolved_playstyle", "balanced")
    custom_elo = game.get("custom_elo")
    adaptive_elo = int(game.get("adaptive_elo", 1200))
    ai_color = "black" if game.get("player_color") == "white" else "white"

    if custom_elo is not None:
        depth = 4 if custom_elo < 1300 else (8 if custom_elo < 1750 else 13)
        multi_pv = 3 if custom_elo < 1600 else 1
        limit_strength = True
        uci_elo = int(custom_elo)
        temperature = 140.0 if custom_elo < 1350 else (45.0 if custom_elo < 1850 else 0.0)
        window_cp = 180 if custom_elo < 1500 else 45
        engine_label = f"Stockfish 19 (Custom {custom_elo})"
    elif level == "beginner":
        depth = 1
        multi_pv = 5
        limit_strength = True
        uci_elo = 1320
        temperature = 340.0
        window_cp = 450
        engine_label = "Maia-style / Stockfish 19 (Початківець)"
    elif level == "intermediate":
        depth = 3
        multi_pv = 5
        limit_strength = True
        uci_elo = max(1320, min(1600, adaptive_elo))
        temperature = 200.0
        window_cp = 250
        engine_label = f"Maia-style / Stockfish 19 ({adaptive_elo})"
    elif level == "advanced":
        depth = 13
        multi_pv = 2
        limit_strength = True
        uci_elo = 1980
        temperature = 22.0
        window_cp = 25
        engine_label = "Stockfish 19 (Високий ~1980)"
    else:
        depth = 16
        multi_pv = 1
        limit_strength = False
        uci_elo = None
        temperature = 0.0
        window_cp = 0
        engine_label = "Stockfish 19 (Експерт 2500+)"

    res = evaluate_position(
        fen,
        depth=depth,
        multi_pv=multi_pv,
        limit_strength=limit_strength,
        elo=uci_elo,
        request_id=request_id,
    )
    lines = res.get("lines") or []
    board = ChessBoard(fen)
    if not lines:
        legal = board.legal_moves()
        if not legal:
            return {"uci": None, "engine_label": engine_label, "eval_snapshot": res}
        return {"uci": legal[0].uci, "engine_label": engine_label, "eval_snapshot": res}

    scored = [
        (
            _score_candidate(
                board,
                ln,
                ai_color=ai_color,
                playstyle=playstyle,
                recent_moves=game.get("moves", []),
            ),
            ln,
        )
        for ln in lines
    ]
    scored.sort(key=lambda x: x[0], reverse=True)
    chosen = scored[0][1] if temperature <= 0 else _softmax_sample(scored, temperature, window_cp)
    return {
        "uci": chosen["uci"],
        "engine_label": engine_label,
        "eval_snapshot": res,
    }
