from __future__ import annotations

import queue
import threading
import time
import unittest

from backend.stockfish_engine import LocalStockfishProcess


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
