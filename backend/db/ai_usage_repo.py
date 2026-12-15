from __future__ import annotations

import copy
import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from ..config import AI_RESERVATION_TTL_SECONDS, DB_PATH, DEFAULT_QUOTAS, DEFAULT_ROUTING_CONFIG, FALLBACK_TEXT_MODEL, MODEL_PRICING_PER_1M, PRIMARY_TEXT_MODEL, SECONDARY_TEXT_MODEL
from ..telemetry import emit_telemetry, get_runtime_metrics, utc_month_key, utc_now_iso, utc_today_key


class AiUsageRepoMixin:
    def add_audit_log(
            self,
            *,
            actor_id: str,
            actor_email: str,
            actor_name: str,
            action: str,
            details: str,
            request_id: str,
            target_id: str | None = None,
        ) -> dict[str, Any]:
            entry = {
                "id": str(uuid.uuid4()),
                "timestamp": utc_now_iso(),
                "actor_id": actor_id,
                "actor_email": actor_email,
                "actor_name": actor_name,
                "action": action,
                "target_id": target_id,
                "details": details,
                "request_id": request_id or "-",
                
            }
            with self._lock:
                self._conn.execute(
                    """
                    INSERT INTO audit_logs (id, timestamp, actor_id, actor_email, actor_name, action, target_id, details, request_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry["id"],
                        entry["timestamp"],
                        entry["actor_id"],
                        entry["actor_email"],
                        entry["actor_name"],
                        entry["action"],
                        entry["target_id"],
                        entry["details"],
                        entry["request_id"],

                    ),
                )
                self._conn.commit()
            return entry

    def list_audit_logs(self, limit: int = 200) -> list[dict[str, Any]]:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT * FROM audit_logs ORDER BY timestamp DESC LIMIT ?", (limit,)
                ).fetchall()
                return [dict(r) for r in rows]

    def get_routing_config(self) -> dict[str, Any]:
            with self._lock:
                row = self._conn.execute("SELECT routing_json FROM ai_config WHERE id = 1").fetchone()
                cfg = copy.deepcopy(DEFAULT_ROUTING_CONFIG)
                if row and row["routing_json"]:
                    cfg.update(json.loads(row["routing_json"]))
                return cfg

    def update_routing_config(self, patch: dict[str, Any]) -> dict[str, Any]:
            with self._lock:
                cfg = self.get_routing_config()
                for k in (
                    "primary_provider",
                    "primary_model",
                    "fallback_provider",
                    "fallback_model",
                    "secondary_fallbacks",
                    "fallback_enabled",
                    "allow_local_fallback",
                    "max_retries",
                    "timeout_ms",
                    "circuit_breaker_threshold",
                    "circuit_breaker_cooldown_ms",
                ):
                    if k in patch and patch[k] is not None:
                        cfg[k] = patch[k]
                provider_prefixes = {"gemini": ("gemini-",), "openai": ("gpt-",), "anthropic": ("claude-",), "mock": ("chessmind-mock",)}
                def validate_pair(provider: Any, model: Any) -> None:
                    if provider not in provider_prefixes or not isinstance(model, str):
                        raise ValueError("Unsupported provider/model routing configuration.")
                    if not model.startswith(provider_prefixes[provider]) or model not in MODEL_PRICING_PER_1M:
                        raise ValueError("Provider/model pair is unsupported or has no configured pricing.")
                validate_pair(cfg["primary_provider"], cfg["primary_model"])
                validate_pair(cfg["fallback_provider"], cfg["fallback_model"])
                fallbacks = cfg.get("secondary_fallbacks", [])
                if not isinstance(fallbacks, list):
                    raise ValueError("secondary_fallbacks must be a list.")
                for item in fallbacks:
                    if not isinstance(item, dict):
                        raise ValueError("Each secondary fallback must be a provider/model object.")
                    validate_pair(item.get("provider"), item.get("model"))
                quotas = self.get_quotas()
                self._conn.execute(
                    "UPDATE ai_config SET routing_json = ?, quotas_json = ?, updated_at = ? WHERE id = 1",
                    (json.dumps(cfg, ensure_ascii=False), json.dumps(quotas, ensure_ascii=False), utc_now_iso()),
                )
                self._conn.commit()
                return cfg

    def get_quotas(self) -> dict[str, Any]:
            with self._lock:
                row = self._conn.execute("SELECT quotas_json FROM ai_config WHERE id = 1").fetchone()
                q = copy.deepcopy(DEFAULT_QUOTAS)
                if row and row["quotas_json"]:
                    q.update(json.loads(row["quotas_json"]))
                return q

    def update_quotas(self, patch: dict[str, Any]) -> dict[str, Any]:
            with self._lock:
                q = self.get_quotas()
                for key, min_val in (
                    ("daily_request_limit", 1),
                    ("daily_budget_usd", 0.0),
                    ("monthly_request_limit", 1),
                    ("monthly_budget_usd", 0.0),
                    ("model_token_limit", 100),
                    ("per_user_daily_request_limit", 1),
                    ("per_user_daily_budget_usd", 0.0),
                ):
                    if key in patch and patch[key] is not None:
                        val = float(patch[key]) if "budget" in key else int(patch[key])
                        q[key] = max(min_val, val)
                routing = self.get_routing_config()
                self._conn.execute(
                    "UPDATE ai_config SET routing_json = ?, quotas_json = ?, updated_at = ? WHERE id = 1",
                    (json.dumps(routing, ensure_ascii=False), json.dumps(q, ensure_ascii=False), utc_now_iso()),
                )
                self._conn.commit()
                return q

    def record_ai_usage(self, ev: dict[str, Any]) -> None:
            now = utc_now_iso()
            today = utc_today_key()
            month = utc_month_key()
            with self._lock:
                self._conn.execute("BEGIN IMMEDIATE")
                try:
                    self._conn.execute(
                        """
                    INSERT OR IGNORE INTO ai_usage_events (
                        id, timestamp, usage_date, month_key, user_id, user_email, username,
                        provider, model, task_type, input_tokens, output_tokens, total_tokens,
                        cost, usage_basis, latency_ms, success, error_kind, retry_count, switched_from_model,
                        fallback_used, request_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ev.get("id") or str(uuid.uuid4()),
                        now,
                        today,
                        month,
                        ev.get("user_id", "system"),
                        ev.get("user_email"),
                        ev.get("username"),
                        ev["provider"],
                        ev["model"],
                        ev.get("task_type", "text"),
                        int(ev.get("input_tokens", 0)),
                        int(ev.get("output_tokens", 0)),
                        int(ev.get("total_tokens", 0)),
                        float(ev.get("cost", 0.0)),
                        ev.get("usage_basis", "unknown"),
                        int(ev.get("latency_ms", 0)),
                        1 if ev.get("success", True) else 0,
                        ev.get("error_kind"),
                        int(ev.get("retry_count", 0)),
                        ev.get("switched_from_model"),
                        1 if ev.get("fallback_used", False) else 0,
                        ev.get("request_id", "-"),
                    ),
                    )
                    if ev.get("id"):
                        self._conn.execute(
                            "DELETE FROM ai_quota_reservations WHERE reservation_id = ?",
                            (ev["id"],),
                        )
                    self._conn.commit()
                except Exception:
                    self._conn.rollback()
                    raise

    def reserve_ai_quota(self, user_id: str, reservation_id: str) -> tuple[bool, str | None]:
            """Atomically reserve one request and its remaining budget until settled."""
            today, month = utc_today_key(), utc_month_key()
            with self._lock:
                try:
                    self._conn.execute("BEGIN IMMEDIATE")
                    expired_before = (datetime.now(timezone.utc) - timedelta(seconds=AI_RESERVATION_TTL_SECONDS)).isoformat().replace("+00:00", "Z")
                    self._conn.execute(
                        "DELETE FROM ai_quota_reservations WHERE created_at < ?",
                        (expired_before,),
                    )
                    if self._conn.execute(
                        "SELECT 1 FROM ai_quota_reservations WHERE reservation_id = ?",
                        (reservation_id,),
                    ).fetchone():
                        self._conn.commit()
                        return False, "This AI request is already in progress."
                    if self._conn.execute(
                        "SELECT 1 FROM ai_usage_events WHERE id=?", (reservation_id,)
                    ).fetchone():
                        self._conn.commit()
                        return False, "This AI request has already been recorded."

                    quotas = self.get_quotas()
                    usage = self._conn.execute(
                        "SELECT "
                        "SUM(CASE WHEN usage_date=? AND success=1 THEN 1 ELSE 0 END) d_count, "
                        "SUM(CASE WHEN usage_date=? THEN cost ELSE 0 END) d_cost, "
                        "SUM(CASE WHEN month_key=? AND success=1 THEN 1 ELSE 0 END) m_count, "
                        "SUM(CASE WHEN month_key=? THEN cost ELSE 0 END) m_cost "
                        "FROM ai_usage_events WHERE provider!='mock'",
                        (today, today, month, month),
                    ).fetchone()
                    reserved = self._conn.execute(
                        "SELECT "
                        "SUM(CASE WHEN usage_date=? THEN 1 ELSE 0 END) d_cnt, "
                        "SUM(CASE WHEN usage_date=? THEN budget_usd ELSE 0 END) d_cost, "
                        "SUM(CASE WHEN month_key=? THEN 1 ELSE 0 END) m_cnt, "
                        "SUM(CASE WHEN month_key=? THEN budget_usd ELSE 0 END) m_cost, "
                        "SUM(CASE WHEN user_id=? AND usage_date=? THEN 1 ELSE 0 END) u_cnt, "
                        "SUM(CASE WHEN user_id=? AND usage_date=? THEN budget_usd ELSE 0 END) u_cost "
                        "FROM ai_quota_reservations",
                        (today, today, month, month, user_id, today, user_id, today),
                    ).fetchone()
                    user_usage = self._conn.execute(
                        "SELECT SUM(CASE WHEN success=1 THEN 1 ELSE 0 END) cnt, COALESCE(SUM(cost),0) cost FROM ai_usage_events "
                        "WHERE usage_date=? AND user_id=? AND provider!='mock'",
                        (today, user_id),
                    ).fetchone()
                    d_count = int(usage["d_count"] or 0) + int(reserved["d_cnt"] or 0)
                    m_count = int(usage["m_count"] or 0) + int(reserved["m_cnt"] or 0)
                    u_count = int(user_usage["cnt"] or 0) + int(reserved["u_cnt"] or 0)
                    d_remaining = float(quotas["daily_budget_usd"]) - float(usage["d_cost"] or 0) - float(reserved["d_cost"] or 0)
                    m_remaining = float(quotas["monthly_budget_usd"]) - float(usage["m_cost"] or 0) - float(reserved["m_cost"] or 0)
                    u_remaining = float(quotas["per_user_daily_budget_usd"]) - float(user_usage["cost"] or 0) - float(reserved["u_cost"] or 0)
                    if d_count >= int(quotas["daily_request_limit"]) or d_remaining <= 0:
                        raise ValueError("daily")
                    if m_count >= int(quotas["monthly_request_limit"]) or m_remaining <= 0:
                        raise ValueError("monthly")
                    if u_count >= int(quotas["per_user_daily_request_limit"]) or u_remaining <= 0:
                        raise ValueError("user")
                    # Bound each in-flight operation so one session cannot lock
                    # the shared daily/monthly budget while it is still running.
                    per_request_cap = float(quotas["daily_budget_usd"]) / max(1, int(quotas["daily_request_limit"]))
                    reserve_cost = min(d_remaining, m_remaining, u_remaining, per_request_cap)
                    self._conn.execute(
                        "INSERT INTO ai_quota_reservations VALUES (?, ?, ?, ?, ?, ?)",
                        (reservation_id, user_id, today, month, reserve_cost, utc_now_iso()),
                    )
                    self._conn.commit()
                    return True, None
                except ValueError as exc:
                    self._conn.rollback()
                    message = {
                        "daily": "Daily AI request or budget limit reached.",
                        "monthly": "Monthly AI request or budget limit reached.",
                        "user": "Per-user daily AI request or budget limit reached.",
                    }.get(str(exc), "AI quota exceeded.")
                    return False, message
                except Exception:
                    self._conn.rollback()
                    raise

    def release_ai_quota(self, reservation_id: str, user_id: str | None = None) -> None:
            with self._lock:
                if user_id:
                    self._conn.execute("DELETE FROM ai_quota_reservations WHERE reservation_id=? AND user_id=?", (reservation_id, user_id))
                else:
                    self._conn.execute("DELETE FROM ai_quota_reservations WHERE reservation_id=?", (reservation_id,))
                self._conn.commit()

    def cleanup_expired_ai_reservations(self, ttl_seconds: int = 300) -> int:
            cutoff = (datetime.now(timezone.utc) - timedelta(seconds=max(1, ttl_seconds))).isoformat().replace("+00:00", "Z")
            with self._lock:
                self._conn.execute("BEGIN IMMEDIATE")
                cur = self._conn.execute(
                    "DELETE FROM ai_quota_reservations WHERE created_at < ?", (cutoff,)
                )
                deleted = cur.rowcount
                self._conn.commit()
                return deleted

    def cleanup_expired_audit_logs(self, retention_days: int = 365) -> int:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=max(30, retention_days))).isoformat().replace("+00:00", "Z")
            with self._lock:
                self._conn.execute("BEGIN IMMEDIATE")
                cur = self._conn.execute("DELETE FROM audit_logs WHERE timestamp < ?", (cutoff,))
                deleted = cur.rowcount
                self._conn.commit()
                return deleted

    def get_ai_reservation_budget(self, reservation_id: str, user_id: str) -> float | None:
            with self._lock:
                row = self._conn.execute(
                    "SELECT budget_usd FROM ai_quota_reservations WHERE reservation_id=? AND user_id=?",
                    (reservation_id, user_id),
                ).fetchone()
                return float(row["budget_usd"]) if row else None

    def get_model_tokens_today(self, model: str) -> int:
            today = utc_today_key()
            with self._lock:
                row = self._conn.execute(
                    "SELECT COALESCE(SUM(total_tokens), 0) AS tok FROM ai_usage_events WHERE usage_date = ? AND model = ? AND success = 1 AND provider != 'mock'",
                    (today, model),
                ).fetchone()
                return int(row["tok"]) if row else 0

    def get_user_quota_status(self, user_id: str) -> dict[str, Any]:
        quotas = self.get_quotas()
        today = utc_today_key()
        with self._lock:
            row = self._conn.execute(
                "SELECT SUM(CASE WHEN success=1 THEN 1 ELSE 0 END) AS cnt, COALESCE(SUM(cost), 0.0) AS cost "
                "FROM ai_usage_events WHERE usage_date = ? AND user_id = ? AND provider != 'mock'",
                (today, user_id),
            ).fetchone()
        cnt = int(row["cnt"] or 0) if row else 0
        cost = round(float(row["cost"]), 6) if row else 0.0
        req_lim = int(quotas.get("per_user_daily_request_limit", 40))
        bud_lim = float(quotas.get("per_user_daily_budget_usd", 0.50))
        return {
            "daily_requests_used": cnt,
            "daily_requests_remaining": max(0, req_lim - cnt),
            "daily_cost_used": cost,
            "daily_budget_remaining": round(max(0.0, bud_lim - cost), 6),
        }
    def get_quota_status(self) -> dict[str, Any]:
            quotas = self.get_quotas()
            today = utc_today_key()
            month = utc_month_key()
            with self._lock:
                d_row = self._conn.execute(
                    "SELECT SUM(CASE WHEN success=1 THEN 1 ELSE 0 END) AS cnt, COALESCE(SUM(cost), 0.0) AS cost FROM ai_usage_events WHERE usage_date = ? AND provider != 'mock'",
                    (today,),
                ).fetchone()
                m_row = self._conn.execute(
                    "SELECT SUM(CASE WHEN success=1 THEN 1 ELSE 0 END) AS cnt, COALESCE(SUM(cost), 0.0) AS cost FROM ai_usage_events WHERE month_key = ? AND provider != 'mock'",
                    (month,),
                ).fetchone()
            d_cnt = int(d_row["cnt"] or 0) if d_row else 0
            d_cost = round(float(d_row["cost"]), 6) if d_row else 0.0
            m_cnt = int(m_row["cnt"] or 0) if m_row else 0
            m_cost = round(float(m_row["cost"]), 6) if m_row else 0.0
            return {
                "daily_requests_used": d_cnt,
                "daily_requests_remaining": max(0, quotas["daily_request_limit"] - d_cnt),
                "daily_cost_used": d_cost,
                "daily_budget_remaining": round(max(0.0, quotas["daily_budget_usd"] - d_cost), 6),
                "monthly_requests_used": m_cnt,
                "monthly_requests_remaining": max(0, quotas["monthly_request_limit"] - m_cnt),
                "monthly_cost_used": m_cost,
                "monthly_budget_remaining": round(max(0.0, quotas["monthly_budget_usd"] - m_cost), 6),
            }

    def get_usage_snapshot(self) -> dict[str, Any]:
            quotas = self.get_quotas()
            routing = self.get_routing_config()
            rt = get_runtime_metrics()
            today = utc_today_key()
            with self._lock:
                rows = self._conn.execute(
                    "SELECT model, COUNT(*) AS req, COALESCE(SUM(input_tokens),0) AS inp, COALESCE(SUM(output_tokens),0) AS outp, COALESCE(SUM(cost),0.0) AS cost, COALESCE(SUM(latency_ms),0) AS lat FROM ai_usage_events WHERE usage_date = ? AND success = 1 AND provider != 'mock' GROUP BY model",
                    (today,),
                ).fetchall()
            by_model: dict[str, dict[str, Any]] = {}
            req_count = 0
            in_tok = 0
            out_tok = 0
            tot_cost = 0.0
            tot_lat = 0
            for r in rows:
                c = int(r["req"])
                req_count += c
                in_tok += int(r["inp"])
                out_tok += int(r["outp"])
                tot_cost += float(r["cost"])
                tot_lat += int(r["lat"])
                by_model[r["model"]] = {
                    "requests": c,
                    "input_tokens": int(r["inp"]),
                    "output_tokens": int(r["outp"]),
                    "cost": round(float(r["cost"]), 6),
                }
            return {
                "usage_date": today,
                "request_count": req_count,
                "total_cost": round(tot_cost, 6),
                "input_tokens": in_tok,
                "output_tokens": out_tok,
                "daily_ai_request_limit": quotas["daily_request_limit"],
                "daily_ai_budget": quotas["daily_budget_usd"],
                "avg_latency_ms": round(tot_lat / req_count, 1) if req_count else 0.0,
                "total_http_requests": rt["total_http_requests"],
                "error_count": rt["error_count"],
                "active_model": rt["active_model"],
                "primary_model": routing["primary_model"],
                "fallback_model": routing["fallback_model"],
                "model_token_limit": quotas["model_token_limit"],
                "fallback_triggered_count": rt["fallback_triggered_count"],
                "by_model": by_model,
            }

    def get_usage_dashboard(
            self,
            *,
            period: str = "today",
            user_id: str | None = None,
            provider: str | None = None,
        ) -> dict[str, Any]:
            quotas = self.get_quotas()
            quota_status = self.get_quota_status()
            now = datetime.now(timezone.utc)
            clauses: list[str] = []
            params: list[Any] = []
            if period == "today":
                clauses.append("usage_date = ?")
                params.append(utc_today_key())
            elif period == "week":
                cutoff = (now - timedelta(days=7)).isoformat().replace("+00:00", "Z")
                clauses.append("timestamp >= ?")
                params.append(cutoff)
            elif period == "month":
                clauses.append("month_key = ?")
                params.append(utc_month_key())
            if user_id:
                clauses.append("user_id = ?")
                params.append(user_id)
            if provider:
                clauses.append("provider = ?")
                params.append(provider)

            where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
            with self._lock:
                rows = self._conn.execute(
                    f"SELECT * FROM ai_usage_events {where} ORDER BY timestamp DESC",
                    tuple(params),
                ).fetchall()
                avail_rows = self._conn.execute("SELECT DISTINCT provider FROM ai_usage_events").fetchall()

            events = [dict(r) for r in rows]
            for ev in events:
                ev["success"] = bool(ev["success"])
                ev["fallback_used"] = bool(ev["fallback_used"])

            total_req = len(events)
            ok_req = sum(1 for e in events if e["success"])
            err_req = total_req - ok_req
            in_tok = sum(int(e["input_tokens"]) for e in events)
            out_tok = sum(int(e["output_tokens"]) for e in events)
            tot_tok = sum(int(e["total_tokens"]) for e in events)
            tot_cost = round(sum(float(e["cost"]) for e in events), 6)
            tot_lat = sum(int(e["latency_ms"]) for e in events)
            retries = sum(int(e["retry_count"]) for e in events)
            switches = sum(1 for e in events if e.get("switched_from_model"))

            by_model_map: dict[tuple[str, str], dict[str, Any]] = {}
            by_provider_map: dict[str, dict[str, Any]] = {}
            by_user_map: dict[str, dict[str, Any]] = {}

            for e in events:
                mk = (e["model"], e["provider"])
                m = by_model_map.setdefault(
                    mk,
                    {
                        "model": e["model"],
                        "provider": e["provider"],
                        "requests": 0,
                        "input_tokens": 0,
                        "output_tokens": 0,
                        "total_tokens": 0,
                        "cost": 0.0,
                        "errors": 0,
                        "retries": 0,
                        "switches_to_model": 0,
                        "_lat": 0,
                    },
                )
                m["requests"] += 1
                m["input_tokens"] += int(e["input_tokens"])
                m["output_tokens"] += int(e["output_tokens"])
                m["total_tokens"] += int(e["total_tokens"])
                m["cost"] = round(m["cost"] + float(e["cost"]), 6)
                m["errors"] += 0 if e["success"] else 1
                m["retries"] += int(e["retry_count"])
                m["switches_to_model"] += 1 if e.get("switched_from_model") else 0
                m["_lat"] += int(e["latency_ms"])

                p = by_provider_map.setdefault(
                    e["provider"],
                    {
                        "provider": e["provider"],
                        "requests": 0,
                        "input_tokens": 0,
                        "output_tokens": 0,
                        "total_tokens": 0,
                        "cost": 0.0,
                        "errors": 0,
                        "_lat": 0,
                    },
                )
                p["requests"] += 1
                p["input_tokens"] += int(e["input_tokens"])
                p["output_tokens"] += int(e["output_tokens"])
                p["total_tokens"] += int(e["total_tokens"])
                p["cost"] = round(p["cost"] + float(e["cost"]), 6)
                p["errors"] += 0 if e["success"] else 1
                p["_lat"] += int(e["latency_ms"])

                uid = e["user_id"]
                u = by_user_map.setdefault(
                    uid,
                    {
                        "user_id": uid,
                        "username": e.get("username") or "Гравець",
                        "email": e.get("user_email") or "",
                        "requests": 0,
                        "total_tokens": 0,
                        "cost": 0.0,
                        "errors": 0,
                    },
                )
                u["requests"] += 1
                u["total_tokens"] += int(e["total_tokens"])
                u["cost"] = round(u["cost"] + float(e["cost"]), 6)
                u["errors"] += 0 if e["success"] else 1

            by_model = []
            for item in by_model_map.values():
                lat = item.pop("_lat")
                item["avg_latency_ms"] = round(lat / item["requests"], 1) if item["requests"] else 0.0
                by_model.append(item)

            by_provider = []
            for item in by_provider_map.values():
                lat = item.pop("_lat")
                item["avg_latency_ms"] = round(lat / item["requests"], 1) if item["requests"] else 0.0
                by_provider.append(item)

            providers_set = sorted({r["provider"] for r in avail_rows} | {"gemini", "openai", "anthropic", "mock"})

            return {
                "period": period,
                "filters": {"user_id": user_id, "provider": provider},
                "quotas": quotas,
                "quota_status": quota_status,
                "summary": {
                    "requests": total_req,
                    "successful_requests": ok_req,
                    "error_count": err_req,
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                    "total_tokens": tot_tok,
                    "total_cost": tot_cost,
                    "avg_latency_ms": round(tot_lat / total_req, 1) if total_req else 0.0,
                    "retry_count": retries,
                    "switch_count": switches,
                },
                "by_model": by_model,
                "by_provider": by_provider,
                "by_user": list(by_user_map.values()),
                "available_providers": providers_set,
                "recent_events": events[:50],
            }
