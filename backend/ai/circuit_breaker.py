from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any


@dataclass
class CircuitState:
    key: str
    state: str = "closed"
    failure_count: int = 0
    last_error: str | None = None
    opened_at: int | None = None
    next_attempt_at: int | None = None


class CircuitBreakerRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._circuits: dict[str, CircuitState] = {}

    def can_attempt(self, key: str) -> bool:
        with self._lock:
            c = self._circuits.get(key)
            if not c or c.state == "closed":
                return True
            now_ms = int(time.time() * 1000)
            if c.state == "open" and c.next_attempt_at and now_ms >= c.next_attempt_at:
                c.state = "half-open"
                return True
            return c.state == "half-open"

    def record_success(self, key: str) -> None:
        with self._lock:
            self._circuits[key] = CircuitState(key=key, state="closed", failure_count=0)

    def record_failure(self, key: str, error_msg: str, threshold: int, cooldown_ms: int) -> None:
        with self._lock:
            c = self._circuits.setdefault(key, CircuitState(key=key))
            c.failure_count += 1
            c.last_error = error_msg[:240]
            if c.failure_count >= max(1, threshold):
                now_ms = int(time.time() * 1000)
                c.state = "open"
                c.opened_at = now_ms
                c.next_attempt_at = now_ms + max(5000, cooldown_ms)

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            if key:
                self._circuits.pop(key, None)
            else:
                self._circuits.clear()

    def list_statuses(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    "key": c.key,
                    "state": c.state,
                    "failureCount": c.failure_count,
                    "lastError": c.last_error,
                    "openedAt": c.opened_at,
                    "nextAttemptAt": c.next_attempt_at,
                }
                for c in self._circuits.values()
            ]