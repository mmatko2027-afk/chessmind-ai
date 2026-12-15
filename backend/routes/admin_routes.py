from __future__ import annotations

import json
import queue
import re
import urllib.parse
from typing import Any

from ..ai_gateway import provider_manager
from ..config import (
    GEMINI_STT_MODEL,
    GEMINI_TTS_MODEL,
    GEMINI_VOICE_MODEL,
    PRIMARY_ADMIN_EMAIL,
    PRIMARY_TEXT_MODEL,
    validate_model_configuration,
)
from ..database import db
from ..telemetry import (
    clear_telemetry_logs,
    get_runtime_metrics,
    get_telemetry_logs,
    is_shutdown,
    register_sse_client,
    unregister_sse_client,
    update_active_models,
)


def handle_admin_routes(handler, method: str, path: str, qs: dict[str, list[str]], user: dict[str, Any] | None, req_id: str) -> bool:
    if path.startswith("/api/admin") or path.startswith("/api/telemetry"):
        if user["role"] != "admin":
            handler._send_error(403, "forbidden", "Доступ дозволено лише адміністратору.", req_id)
            return True
        if path == "/api/telemetry/logs" and method == "GET":
            handler._send_json(
                200,
                {"logs": get_telemetry_logs(), "usage": db.get_usage_snapshot()},
                request_id=req_id,
            )
            return True
        if path == "/api/telemetry/logs" and method == "DELETE":
            clear_telemetry_logs()
            db.add_audit_log(
                actor_id=user["user_id"],
                actor_email=user["email"],
                actor_name=user["username"],
                action="CLEAR_TELEMETRY_LOGS",
                details="Admin cleared telemetry logs",
                request_id=req_id,
            )
            handler._send_json(
                200,
                {"cleared": True, "logs": get_telemetry_logs(), "usage": db.get_usage_snapshot()},
                request_id=req_id,
            )
            return True
        if path == "/api/telemetry/stream" and method == "GET":
            try:
                q = register_sse_client()
            except RuntimeError:
                handler._send_error(
                    503,
                    "sse_capacity_exceeded",
                    "Досягнуто максимальну кількість активних SSE-клієнтів.",
                    req_id,
                    retryable=True,
                )
                return True
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream")
            handler.send_header("Cache-Control", "no-cache")
            handler.send_header("Connection", "keep-alive")
            handler.send_header("X-Request-ID", req_id)
            handler.end_headers()
            try:
                # Send initial heartbeat comment
                handler.wfile.write(b": connected\n\n")
                handler.wfile.flush()
                while not is_shutdown():
                    try:
                        entry = q.get(timeout=15.0)
                        chunk = f"data: {json.dumps(entry, ensure_ascii=False)}\n\n".encode("utf-8")
                        handler.wfile.write(chunk)
                        handler.wfile.flush()
                    except queue.Empty:
                        if is_shutdown():
                            break
                        handler.wfile.write(b": ping\n\n")
                        handler.wfile.flush()
            except Exception:
                pass
            finally:
                unregister_sse_client(q)
            return True
        if path == "/api/admin/settings" and method == "POST":
            body = handler._read_json()
            lim = body.get("model_token_limit")
            if isinstance(lim, (int, float)) and lim >= 100:
                db.update_quotas({"model_token_limit": int(lim)})
            if body.get("reset_active_model"):
                cfg = db.get_routing_config()
                update_active_models(active_model=cfg["primary_model"] or PRIMARY_TEXT_MODEL)
            db.add_audit_log(
                actor_id=user["user_id"],
                actor_email=user["email"],
                actor_name=user["username"],
                action="UPDATE_AI_SETTINGS",
                details=f"Updated settings: {json.dumps(body)}",
                request_id=req_id,
            )
            handler._send_json(
                200,
                {"usage": db.get_usage_snapshot(), "quotas": db.get_quotas()},
                request_id=req_id,
            )
            return True
        if path == "/api/admin/ai-config" and method == "GET":
            config = db.get_routing_config()
            configured_models = [config["primary_model"], config["fallback_model"], GEMINI_STT_MODEL, GEMINI_TTS_MODEL, GEMINI_VOICE_MODEL]
            configured_models.extend(item.get("model", "") for item in config.get("secondary_fallbacks", []))
            handler._send_json(
                200,
                {
                    "config": config,
                    "providers": provider_manager.list_capabilities(),
                    "circuits": provider_manager.circuits.list_statuses(),
                    "model_configuration_warnings": validate_model_configuration(configured_models),
                    "model_availability_checked": False,
                },
                request_id=req_id,
            )
            return True
        if path == "/api/admin/ai-config" and method == "PATCH":
            body = handler._read_json()
            try:
                updated = db.update_routing_config(body)
            except ValueError as exc:
                handler._send_error(422, "validation_error", str(exc), req_id)
                return True
            update_active_models(
                active_model=updated["primary_model"],
                primary_model=updated["primary_model"],
                fallback_model=updated["fallback_model"],
            )
            db.add_audit_log(
                actor_id=user["user_id"],
                actor_email=user["email"],
                actor_name=user["username"],
                action="UPDATE_AI_ROUTING_CONFIG",
                details=f"primary={updated['primary_provider']}/{updated['primary_model']}",
                request_id=req_id,
            )
            handler._send_json(
                200,
                {
                    "config": updated,
                    "providers": provider_manager.list_capabilities(),
                    "circuits": provider_manager.circuits.list_statuses(),
                },
                request_id=req_id,
            )
            return True
        if path == "/api/admin/ai-config/reset-circuits" and method == "POST":
            body = handler._read_json()
            key = str(body.get("key") or "").strip() or None
            provider_manager.circuits.reset(key)
            db.add_audit_log(
                actor_id=user["user_id"],
                actor_email=user["email"],
                actor_name=user["username"],
                action="RESET_CIRCUIT_BREAKER",
                details=f"Reset circuit {key or 'ALL'}",
                request_id=req_id,
            )
            handler._send_json(
                200,
                {"circuits": provider_manager.circuits.list_statuses()},
                request_id=req_id,
            )
            return True
        if path == "/api/admin/usage/dashboard" and method == "GET":
            period = (qs.get("period") or ["today"])[0]
            if period not in ("today", "week", "month", "all"):
                period = "today"
            uid = (qs.get("user_id") or [None])[0]
            prov = (qs.get("provider") or [None])[0]
            handler._send_json(
                200,
                db.get_usage_dashboard(period=period, user_id=uid, provider=prov),
                request_id=req_id,
            )
            return True
        if path == "/api/admin/usage/limits" and method == "PATCH":
            body = handler._read_json()
            updated_q = db.update_quotas(body)
            db.add_audit_log(
                actor_id=user["user_id"],
                actor_email=user["email"],
                actor_name=user["username"],
                action="UPDATE_USAGE_QUOTAS",
                details=f"Updated quotas: {json.dumps(updated_q)}",
                request_id=req_id,
            )
            handler._send_json(
                200,
                {"quotas": updated_q, "quota_status": db.get_quota_status()},
                request_id=req_id,
            )
            return True
        if path == "/api/admin/users" and method == "GET":
            handler._send_json(
                200,
                {"users": db.list_users(), "primary_admin_email": PRIMARY_ADMIN_EMAIL},
                request_id=req_id,
            )
            return True
        m_role = re.fullmatch(r"/api/admin/users/([^/]+)/role", path)
        if m_role and method == "PATCH":
            target_id = urllib.parse.unquote(m_role.group(1))
            body = handler._read_json()
            next_role = str(body.get("role") or "")
            if next_role not in ("admin", "player"):
                handler._send_error(422, "validation_error", "Допустимі ролі: admin або player.", req_id)
                return True
            target = db.find_user_by_id(target_id)
            if not target:
                handler._send_error(404, "user_not_found", "Користувача не знайдено.", req_id)
                return True
            if target["email"].lower() == PRIMARY_ADMIN_EMAIL and next_role != "admin":
                handler._send_error(403, "protected_admin", "Неможливо знизити роль головного адміністратора.", req_id)
                return True
            if target["user_id"] == user["user_id"] and next_role != "admin":
                handler._send_error(400, "self_demotion_blocked", "Неможливо зняти роль адміністратора з себе.", req_id)
                return True
            updated_u = db.update_user_role(target_id, next_role)
            db.add_audit_log(
                actor_id=user["user_id"],
                actor_email=user["email"],
                actor_name=user["username"],
                action="CHANGE_USER_ROLE",
                target_id=target_id,
                details=f"{target['email']} -> {next_role}",
                request_id=req_id,
            )
            handler._send_json(
                200,
                {"user": db.to_public_user(updated_u) if updated_u else None},
                request_id=req_id,
            )
            return True
        if path == "/api/admin/audit-logs" and method == "GET":
            handler._send_json(200, {"logs": db.list_audit_logs(200)}, request_id=req_id)
            return True
        if path == "/api/admin/activity" and method == "GET":
            all_g = db.list_all_games(500)
            total_g = len(all_g)
            comp_g = sum(1 for g in all_g if g["status"] != "active")
            tot_moves = sum(len(g.get("moves", [])) for g in all_g)
            by_level = {"beginner": 0, "intermediate": 0, "advanced": 0, "expert": 0}
            for g in all_g:
                lv = g.get("level", "intermediate")
                by_level[lv] = by_level.get(lv, 0) + 1
            recent = [db.to_history_item(g, db.get_analysis_job(g["game_id"])) for g in all_g[:20]]
            handler._send_json(
                200,
                {
                    "total_users": len(db.list_users()),
                    "total_games": total_g,
                    "completed_games": comp_g,
                    "active_games": total_g - comp_g,
                    "total_moves": tot_moves,
                    "by_level": by_level,
                    "recent_games": recent,
                },
                request_id=req_id,
            )
            return True
    return False
