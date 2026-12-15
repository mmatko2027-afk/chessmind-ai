# Функція telemetry.py відповідає за збір та обробку телеметричних даних у бекенді. Вона включає функції для ведення журналів, реєстрації клієнтів SSE (Server-Sent Events), а також для збору та оновлення метрик виконання.
from __future__ import annotations

import queue
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from .config import FALLBACK_TEXT_MODEL, PRIMARY_TEXT_MODEL, TELEMETRY_RETENTION_DAYS

STARTED_AT = time.time()

_lock = threading.Lock()
_shutdown_event = threading.Event()
MAX_SSE_CLIENTS = 20
_logs: list[dict[str, Any]] = []
_sse_clients: set[queue.Queue[dict[str, Any]]] = set()
_EMAIL_RE = re.compile(r"(?i)\b([A-Z0-9._%+-])[A-Z0-9._%+-]*@([A-Z0-9.-]+\.[A-Z]{2,})\b")
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~-]+")
_KEY_RE = re.compile(r"\b(?:AIza[0-9A-Za-z_-]{20,}|sk-[A-Za-z0-9_-]{16,})\b")
_SECRET_FIELD_RE = re.compile(r"(?i)\b(password|access[_-]?token|refresh[_-]?token|api[_-]?key|secret)\s*[:=]\s*[^\s,;]+")


def _mask_sensitive_text(value: str) -> str:
    value = _EMAIL_RE.sub(r"\1***@\2", value)
    value = _BEARER_RE.sub("Bearer [REDACTED]", value)
    value = _SECRET_FIELD_RE.sub(r"\1=[REDACTED]", value)
    return _KEY_RE.sub("[REDACTED_KEY]", value)


def prune_telemetry_logs(retention_days: int = TELEMETRY_RETENTION_DAYS) -> int:
    cutoff = datetime.now(timezone.utc).timestamp() - max(1, retention_days) * 86400
    with _lock:
        before = len(_logs)
        _logs[:] = [
            entry for entry in _logs
            if _parse_timestamp(entry.get("timestamp")) >= cutoff
        ]
        return before - len(_logs)


def _parse_timestamp(value: Any) -> float:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return 0.0

_runtime_metrics: dict[str, Any] = {
    "total_http_requests": 0,
    "error_count": 0,
    "total_latency_ms": 0.0,
    "active_model": PRIMARY_TEXT_MODEL,
    "primary_model": PRIMARY_TEXT_MODEL,
    "fallback_model": FALLBACK_TEXT_MODEL,
    "fallback_triggered_count": 0,
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def utc_today_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def utc_month_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def emit_telemetry(
    level: str,
    message: str,
    request_id: str = "-",
    *,
    component: str = "service",
    method: str | None = None,
    path: str | None = None,
    status_code: int | None = None,
    duration_ms: int | None = None,
) -> dict[str, Any]:
    now_iso = utc_now_iso()
    message = _mask_sensitive_text(str(message))
    entry: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "timestamp": now_iso,
        "level": level if level in ("INFO", "WARNING", "ERROR") else "INFO",
        "request_id": request_id or "-",
        "message": message,
        "formatted": f"[{now_iso}] [{level}] [{component}] (req:{request_id or '-'}) {message}",
        "component": component,
    }
    if method is not None:
        entry["method"] = method
    if path is not None:
        entry["path"] = path
    if status_code is not None:
        entry["status_code"] = status_code
    if duration_ms is not None:
        entry["duration_ms"] = duration_ms

    with _lock:
        _logs.append(entry)
        if len(_logs) > 350:
            del _logs[: len(_logs) - 350]
        clients = list(_sse_clients)

    for q in clients:
        try:
            q.put_nowait(entry)
        except queue.Full:
            pass
    return entry


def record_http_metric(status_code: int, duration_ms: int) -> None:
    with _lock:
        _runtime_metrics["total_http_requests"] += 1
        _runtime_metrics["total_latency_ms"] += max(0, duration_ms)
        if status_code >= 400:
            _runtime_metrics["error_count"] += 1


def update_active_models(
    *,
    active_model: str | None = None,
    primary_model: str | None = None,
    fallback_model: str | None = None,
    increment_fallback: bool = False,
) -> None:
    with _lock:
        if active_model:
            _runtime_metrics["active_model"] = active_model
        if primary_model:
            _runtime_metrics["primary_model"] = primary_model
        if fallback_model:
            _runtime_metrics["fallback_model"] = fallback_model
        if increment_fallback:
            _runtime_metrics["fallback_triggered_count"] += 1


def get_runtime_metrics() -> dict[str, Any]:
    with _lock:
        return dict(_runtime_metrics)


def get_telemetry_logs() -> list[dict[str, Any]]:
    prune_telemetry_logs()
    with _lock:
        return list(_logs)


def clear_telemetry_logs() -> None:
    with _lock:
        _logs.clear()


def register_sse_client() -> queue.Queue[dict[str, Any]]:
    with _lock:
        if len(_sse_clients) >= MAX_SSE_CLIENTS:
            raise RuntimeError("Maximum SSE client count reached.")
    q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=200)
    with _lock:
        _sse_clients.add(q)
    return q


def unregister_sse_client(q: queue.Queue[dict[str, Any]]) -> None:
    with _lock:
        _sse_clients.discard(q)


def set_shutdown_event() -> None:
    _shutdown_event.set()


def is_shutdown() -> bool:
    return _shutdown_event.is_set()
