from __future__ import annotations

import queue
import threading
import time
import unittest
from unittest.mock import patch

from backend.stockfish_engine import LocalStockfishProcess, evaluate_player_move


class BlockingStdout:
    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()

    def __iter__(self):
        return self

    def __next__(self) -> str:
        self.started.set()
        self.release.wait()
        raise StopIteration


class FakeProcess:
    def __init__(self) -> None:
        self.stdout = BlockingStdout()


class InvalidArgumentStream:
    def close(self) -> None:
        raise OSError(22, "Invalid argument")


class ExitedProcess:
    def __init__(self) -> None:
        self.stdin = InvalidArgumentStream()
        self.stdout = InvalidArgumentStream()

    def poll(self) -> int:
        return 0

    def wait(self, timeout: float | None = None) -> int:
        return 0


class StockfishOutputTests(unittest.TestCase):
    def test_post_move_evaluation_is_white_perspective_for_either_player(self) -> None:
        def evaluation(_fen: str, **_kwargs):
            return {"bestmove": "e2e4", "evaluation": 1.25, "mate": None, "lines": []}

        with patch("backend.stockfish_engine.evaluate_position", side_effect=evaluation):
            result = evaluate_player_move(
                "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
                "e2e4", "white", 1,
            )
        self.assertEqual(result["eval_cp"], 125)

        with patch("backend.stockfish_engine.evaluate_position", side_effect=evaluation):
            result = evaluate_player_move(
                "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1",
                "e7e5", "black", 2,
            )
        self.assertEqual(result["eval_cp"], 125)

    def test_mate_score_is_preserved_separately(self) -> None:
        calls = 0

        def evaluation(_fen: str, **_kwargs):
            nonlocal calls
            calls += 1
            return {"bestmove": "e2e4", "evaluation": None if calls == 2 else 0.0,
                    "mate": 3 if calls == 2 else None, "lines": []}

        with patch("backend.stockfish_engine.evaluate_position", side_effect=evaluation):
            result = evaluate_player_move(
                "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
                "e2e4", "white", 1,
            )
        self.assertEqual(result["eval_cp"], 0)
        self.assertEqual(result["mate"], 3)

    def test_waiting_for_engine_output_respects_timeout(self) -> None:
        engine = LocalStockfishProcess()
        proc = FakeProcess()
        lines: queue.Queue[str | None] = queue.Queue()
        reader = threading.Thread(
            target=engine._pump_stdout,
            args=(proc, lines),
            daemon=True,
        )
        reader.start()
        self.assertTrue(proc.stdout.started.wait(timeout=1))

        started = time.monotonic()
        line = engine._next_stdout_line(lines, timeout_s=0.05)
        elapsed = time.monotonic() - started

        proc.stdout.release.set()
        reader.join(timeout=1)

        self.assertIsNone(line)
        self.assertLess(elapsed, 0.5)

    def test_kill_safely_closes_invalid_pipe_handles(self) -> None:
        engine = LocalStockfishProcess()
        engine._proc = ExitedProcess()

        engine._kill()

        self.assertIsNone(engine._proc)
        self.assertIsNone(engine._stdout_lines)
