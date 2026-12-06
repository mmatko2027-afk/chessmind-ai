from __future__ import annotations

from typing import Any

from ..analysis_service import player_stats_service
from ..pdf_service import generate_player_stats_pdf


def handle_stats_routes(handler, method: str, path: str, qs: dict[str, list[str]], user: dict[str, Any] | None, req_id: str) -> bool:
    if path == "/api/stats/me" and method == "GET":
        period = (qs.get("period") or ["all"])[0]
        if period not in ("today", "week", "month", "all"):
            period = "all"
        handler._send_json(200, player_stats_service.get_dashboard(user, period), request_id=req_id)
        return True
    if path == "/api/stats/mistake-patterns" and method == "GET":
        period = (qs.get("period") or ["all"])[0]
        if period not in ("today", "week", "month", "all"):
            period = "all"
        dash = player_stats_service.get_dashboard(user, period)
        handler._send_json(200, {"period": period, "mistake_patterns": dash["mistake_patterns"]}, request_id=req_id)
        return True
    if path == "/api/stats/export/pdf" and method == "GET":
        period = (qs.get("period") or ["all"])[0]
        if period not in ("today", "week", "month", "all"):
            period = "all"
        dash = player_stats_service.get_dashboard(user, period)
        pdf_bytes = generate_player_stats_pdf(user, dash)
        handler._send_bytes(
            200,
            pdf_bytes,
            content_type="application/pdf",
            disposition=f'attachment; filename="chessmind-stats-{period}.pdf"',
            request_id=req_id,
        )
        return True
    return False
