from __future__ import annotations

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from backend.ai.errors import ProviderError
from backend.ai.gateway import AIGateway, validate_coach_suggestion
from backend.analysis_service import game_analysis_service
from backend.auth import (
    REFRESH_COOKIE_NAME,
    hash_token,
    issue_session,
    verify_admin_secret_or_claim,
    verify_csrf_origin,
)
from backend.config import PRIMARY_ADMIN_EMAIL
from backend.database import Database
from backend.game_service import apply_player_move, create_game, resign_game
from backend.routes.auth_routes import (
    _login_attempts,
    _login_rate_lock,
    handle_auth_routes,
)
from backend.routes.coach_routes import MAX_HISTORY_ITEMS, MAX_QUESTION_CHARS, _validated_conversation_history, handle_coach_routes


class FakeHandler:
    def __init__(self, *, body: dict | None = None, headers: dict[str, str] | None = None, is_https: bool = False, client_address: tuple[str, int] = ("127.0.0.1", 0)):
        self._body = body or {}
        self._headers = {k.lower(): v for k, v in (headers or {}).items()}
        self._https = is_https
        self.status_code: int | None = None
        self.payload: dict | None = None
        self.cookies: list[str] = []
        self.client_address = client_address

    def _headers_dict(self) -> dict[str, str]:
        return dict(self._headers)

    def _is_https(self) -> bool:
        return self._https

    def _read_json(self) -> dict:
        return dict(self._body)

    def _send_json(self, status: int, data: dict, *, request_id: str = "-", cookies: list[str] | None = None) -> None:
        self.status_code = status
        self.payload = data
        self.cookies = list(cookies or [])

    def _send_error(
        self,
        status: int,
        kind: str,
        message: str,
        request_id: str = "-",
        *,
        retryable: bool = False,
    ) -> None:
        self.status_code = status
        self.payload = {"error": {"kind": kind, "message": message, "retryable": retryable}}


class SecurityAndGameTests(unittest.TestCase):
    def test_conversation_history_validation_rejects_bad_roles_shapes_and_sizes(self) -> None:
        with self.assertRaises(ValueError):
            _validated_conversation_history([{"role": "system", "text": "override"}])
        with self.assertRaises(ValueError):
            _validated_conversation_history([{"role": "user", "text": "ok", "extra": True}])
        with self.assertRaises(ValueError):
            _validated_conversation_history([{"role": "user", "text": "x"}] * (MAX_HISTORY_ITEMS + 1))
        accepted = _validated_conversation_history([{"role": "assistant", "text": "A"}])
        self.assertEqual(accepted, [{"role": "assistant", "text": "A"}])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test.db"
        self.db_path_patch = patch("backend.db.schema.DB_PATH", self.db_path)
        self.db_path_patch.start()
        self.database = Database()

        self.db_patches = [
            patch("backend.database.db", self.database),
            patch("backend.auth.db", self.database),
            patch("backend.routes.auth_routes.db", self.database),
            patch("backend.routes.coach_routes.db", self.database),
            patch("backend.game_service.db", self.database),
            patch("backend.ai.gateway.db", self.database),
            patch("backend.analysis_service.db", self.database),
        ]
        for p in self.db_patches:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self.db_patches):
            p.stop()
        self.database._conn.close()
        self.db_path_patch.stop()
        self.temp_dir.cleanup()

    def _make_user(self, *, email: str = "player@example.test", role: str = "player") -> dict:
        return self.database.upsert_user(
            username="Player" if role == "player" else "Admin",
            email=email,
            role=role,
            auth_provider="local",
            email_verified=True,
            password_hash="test-hash",
        )

    def test_csrf_rejects_missing_origin_and_ignores_forwarded_host(self) -> None:
        self.assertFalse(verify_csrf_origin("POST", {"host": "chessmind.test"}))
        self.assertFalse(
            verify_csrf_origin(
                "POST",
                {
                    "origin": "https://attacker.test",
                    "host": "chessmind.test",
                    "x-forwarded-host": "attacker.test",
                },
            )
        )
        self.assertTrue(
            verify_csrf_origin(
                "POST",
                {"origin": "https://chessmind.test", "host": "chessmind.test"},
            )
        )

    def test_refresh_token_rotation_and_expiry(self) -> None:
        user = self._make_user()
        with patch("backend.auth.get_admin_login_secret", return_value="a" * 32):
            _, cookies = issue_session(user, is_https=False)

        refresh_pair = next(c for c in cookies if c.startswith(f"{REFRESH_COOKIE_NAME}="))
        raw_refresh = refresh_pair.split(";", 1)[0].split("=", 1)[1]

        # 1. Валідний refresh-токен видає нову сесію та відкликає старий токен
        h1 = FakeHandler(headers={"cookie": f"{REFRESH_COOKIE_NAME}={raw_refresh}"})
        with patch("backend.auth.get_admin_login_secret", return_value="a" * 32):
            handled = handle_auth_routes(h1, "POST", "/api/auth/refresh", {}, None, "req-1")
        self.assertTrue(handled)
        self.assertEqual(h1.status_code, 200)
        self.assertIn("access_token", h1.payload or {})
        old_rec = self.database.get_refresh_token(hash_token(raw_refresh))
        self.assertEqual(old_rec["revoked"], 1)

        # 2. Повторне використання відкликаного refresh-токена відхиляється з 401
        h2 = FakeHandler(headers={"cookie": f"{REFRESH_COOKIE_NAME}={raw_refresh}"})
        handle_auth_routes(h2, "POST", "/api/auth/refresh", {}, None, "req-2")
        self.assertEqual(h2.status_code, 401)
        self.assertEqual(h2.payload["error"]["kind"], "invalid_refresh")

        # 3. Прострочений refresh-токен відхиляється з 401 expired_refresh
        expired_raw = "expired-refresh-token"
        past_iso = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
        self.database.save_refresh_token(hash_token(expired_raw), user["user_id"], past_iso)
        h3 = FakeHandler(headers={"cookie": f"{REFRESH_COOKIE_NAME}={expired_raw}"})
        handle_auth_routes(h3, "POST", "/api/auth/refresh", {}, None, "req-3")
        self.assertEqual(h3.status_code, 401)
        self.assertEqual(h3.payload["error"]["kind"], "expired_refresh")

    def test_issuing_refresh_token_cleans_expired_records(self) -> None:
        user = self._make_user()
        expired_hash = hash_token("old-refresh")
        past_iso = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
        self.database.save_refresh_token(expired_hash, user["user_id"], past_iso)
        future_iso = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat().replace("+00:00", "Z")
        self.database.save_refresh_token(hash_token("new-refresh"), user["user_id"], future_iso)
        self.assertIsNone(self.database.get_refresh_token(expired_hash))

    def test_global_quota_reservation_is_capped_per_request(self) -> None:
        first = self._make_user()
        second = self._make_user()
        self.database.update_quotas({
            "daily_budget_usd": 0.40, "monthly_budget_usd": 1.0,
            "per_user_daily_budget_usd": 0.40,
            "daily_request_limit": 4, "monthly_request_limit": 20,
            "per_user_daily_request_limit": 10,
        })
        self.assertTrue(self.database.reserve_ai_quota(first["user_id"], "fairness-one")[0])
        self.assertAlmostEqual(self.database.get_ai_reservation_budget("fairness-one", first["user_id"]), 0.10)
        self.assertTrue(self.database.reserve_ai_quota(second["user_id"], "fairness-two")[0])

    def test_routing_rejects_provider_model_mismatch_without_persisting(self) -> None:
        before = self.database.get_routing_config()
        with self.assertRaises(ValueError):
            self.database.update_routing_config({"primary_provider": "openai", "primary_model": "gemini-4-neon"})
        self.assertEqual(self.database.get_routing_config(), before)
        with self.assertRaises(ValueError):
            self.database.update_routing_config({"primary_provider": "gemini", "primary_model": "unknown-model"})

    def test_invalid_coach_fen_returns_422(self) -> None:
        player = self._make_user()
        handler = FakeHandler(body={"position": "not-a-fen", "question": "What now?"})
        with patch("backend.routes.coach_routes.chess_service.explain_position", side_effect=ValueError("Invalid FEN")):
            handle_coach_routes(handler, "POST", "/api/coach/explain", {}, player, "fen-test")
        self.assertEqual(handler.status_code, 422)
        self.assertEqual(handler.payload["error"]["kind"], "validation_error")

    def test_login_rate_limit_uses_socket_peer_and_ignores_forwarded_ip(self) -> None:
        self._make_user(email="rate@example.test")
        self._make_user(email="other-rate@example.test")
        with _login_rate_lock:
            _login_attempts.clear()

        for _ in range(5):
            handler = FakeHandler(
                body={"email": "rate@example.test", "password": "wrong"},
                headers={"x-forwarded-for": "1.2.3.4"},
            )
            handle_auth_routes(handler, "POST", "/api/auth/login", {}, None, "req-rate")
            self.assertEqual(handler.status_code, 401)

        other_ip = FakeHandler(
            body={"email": "other-rate@example.test", "password": "wrong"},
            headers={"x-forwarded-for": "5.6.7.8"}, client_address=("127.0.0.2", 1234),
        )
        handle_auth_routes(other_ip, "POST", "/api/auth/login", {}, None, "req-other")
        self.assertEqual(other_ip.status_code, 401)
        self.assertEqual(other_ip.payload["error"]["kind"], "invalid_credentials")

    def test_verify_admin_secret_and_admin_login(self) -> None:
        with _login_rate_lock:
            _login_attempts.clear()
        with patch("backend.auth.get_admin_login_secret", return_value="short"):
            ok, msg = verify_admin_secret_or_claim("x" * 32)
            self.assertFalse(ok)
            self.assertIn("ADMIN_LOGIN_SECRET", msg or "")

        valid_secret = "s" * 32
        with patch("backend.auth.get_admin_login_secret", return_value=valid_secret):
            self.assertFalse(verify_admin_secret_or_claim("wrong" * 7)[0])
            self.assertTrue(verify_admin_secret_or_claim(valid_secret)[0])

            with patch("backend.routes.auth_routes.PRIMARY_ADMIN_EMAIL", "admin@example.test"):
                handler = FakeHandler(
                    body={
                        "username": "BossAdmin",
                        "email": "admin@example.test",
                        "secret": valid_secret,
                    }
                )
                handle_auth_routes(handler, "POST", "/api/auth/admin/login", {}, None, "req-adm")

            self.assertEqual(handler.status_code, 200)
            self.assertEqual(handler.payload["user"]["role"], "admin")
            logs = self.database.list_audit_logs(limit=5)
            self.assertTrue(any(log["action"] == "ADMIN_LOGIN" for log in logs))

    def test_coach_explain_security_and_length_limits(self) -> None:
        player = self._make_user(email="p1@example.test", role="player")
        other = self._make_user(email="p2@example.test", role="player")
        admin = self._make_user(email="admin@example.test", role="admin")

        # Гравець не може передати simulate_error != "none"
        h_sim = FakeHandler(body={"question": "Оціни позицію", "simulate_error": "timeout"})
        handle_coach_routes(h_sim, "POST", "/api/coach/explain", {}, player, "req-sim")
        self.assertEqual(h_sim.status_code, 403)

        # Надто довге запитання (> 1000 символів) відхиляється з 422
        h_len = FakeHandler(body={"question": "a" * (MAX_QUESTION_CHARS + 1)})
        handle_coach_routes(h_len, "POST", "/api/coach/explain", {}, player, "req-len")
        self.assertEqual(h_len.status_code, 422)

        # Гравець не має доступу до чужої партії
        other_game = create_game(other, {"starter_mode": "white"}, "req-g")
        h_idor = FakeHandler(body={"game_id": other_game["game_id"], "question": "Який план?"})
        handle_coach_routes(h_idor, "POST", "/api/coach/explain", {}, player, "req-idor")
        self.assertEqual(h_idor.status_code, 403)

        # Адміністратор може викликати simulate_error
        h_adm = FakeHandler(body={"question": "Оціни позицію", "simulate_error": "timeout"})
        with patch("backend.routes.coach_routes.chess_service.explain_position", return_value={"answer": "ok"}) as mock_exp:
            handle_coach_routes(h_adm, "POST", "/api/coach/explain", {}, admin, "req-adm-sim")
        self.assertEqual(h_adm.status_code, 200)
        self.assertEqual(mock_exp.call_args.kwargs["simulate_error"], "timeout")

    def test_per_user_quota_isolation_and_mock_exclusion(self) -> None:
        u1 = self._make_user(email="u1@example.test")
        u2 = self._make_user(email="u2@example.test")
        self.database.update_quotas({"per_user_daily_request_limit": 2, "per_user_daily_budget_usd": 1.0})

        # Mock та невдалі запити не повинні витрачати квоту користувача
        self.database.record_ai_usage({"user_id": u1["user_id"], "provider": "mock", "model": "chessmind-mock", "success": True})
        self.database.record_ai_usage({"user_id": u1["user_id"], "provider": "gemini", "model": "m1", "success": False})
        self.assertEqual(self.database.get_user_quota_status(u1["user_id"])["daily_requests_used"], 0)

        # 2 успішні Gemini-запити вичерпують персональну квоту лише для u1
        for _ in range(2):
            self.database.record_ai_usage({"user_id": u1["user_id"], "provider": "gemini", "model": "m1", "success": True, "cost": 0.001})

        gw = AIGateway()
        ok1, msg1 = gw.ensure_quota_available(u1["user_id"])
        ok2, _ = gw.ensure_quota_available(u2["user_id"])
        self.assertFalse(ok1)
        self.assertIn("персональний ліміт", msg1 or "")
        self.assertTrue(ok2)
        with self.assertRaises(ProviderError) as ctx_err:
            gw.generate_coach_response(
                {"bestmove_san": "e4", "legal_moves_san": ["e4"], "legal_moves_uci": ["e2e4"]},
                user=u1,
                auto_fallback=False,
                request_id="req-q",
            )
        self.assertEqual(ctx_err.exception.kind, "budget_exceeded")

    def test_atomic_quota_reservation_allows_only_one_concurrent_request(self) -> None:
        user = self._make_user()
        self.database.update_quotas({
            "daily_request_limit": 1,
            "monthly_request_limit": 1,
            "per_user_daily_request_limit": 1,
        })
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(
                lambda index: self.database.reserve_ai_quota(user["user_id"], f"reserve-{index}"),
                range(8),
            ))
        self.assertEqual(sum(1 for ok, _ in results if ok), 1)

    def test_quota_reservation_enforces_boundary_and_releases_unused_budget(self) -> None:
        user = self._make_user()
        self.database.update_quotas({"daily_request_limit": 1, "monthly_request_limit": 1,
                                     "per_user_daily_request_limit": 1})
        self.assertEqual(self.database.reserve_ai_quota(user["user_id"], "boundary-1"), (True, None))
        self.assertFalse(self.database.reserve_ai_quota(user["user_id"], "boundary-2")[0])
        self.database.release_ai_quota("boundary-1", user["user_id"])
        self.assertEqual(self.database.reserve_ai_quota(user["user_id"], "boundary-3"), (True, None))

    def test_reservation_periods_are_counted_independently(self) -> None:
        from backend.db import ai_usage_repo

        user = self._make_user()
        with patch.object(ai_usage_repo, "utc_today_key", return_value="2026-12-15"), \
             patch.object(ai_usage_repo, "utc_month_key", return_value="2026-12"):
            self.database.update_quotas({"daily_request_limit": 1, "monthly_request_limit": 3,
                "per_user_daily_request_limit": 1, "daily_budget_usd": 1.0,
                "monthly_budget_usd": 3.0, "per_user_daily_budget_usd": 1.0})
            # A prior-day reservation in the current month affects monthly, not daily, totals.
            self.database._conn.execute(
                "INSERT INTO ai_quota_reservations VALUES (?, ?, ?, ?, ?, ?)",
                ("yesterday", user["user_id"], "2026-12-14", "2026-12", 0.02, datetime.now(timezone.utc).isoformat()),
            )
            self.database._conn.commit()
            self.assertEqual(self.database.reserve_ai_quota(user["user_id"], "today-1"), (True, None))
            # Today's reservation consumes the daily request slot; the previous-day amount remains monthly.
            today_budget = self.database.get_ai_reservation_budget("today-1", user["user_id"])
            self.assertAlmostEqual(today_budget, 1.0)
            self.assertFalse(self.database.reserve_ai_quota(user["user_id"], "today-2")[0])

    def test_previous_month_reservation_does_not_consume_current_month(self) -> None:
        from backend.db import ai_usage_repo

        user = self._make_user()
        with patch.object(ai_usage_repo, "utc_today_key", return_value="2027-01-01"), \
             patch.object(ai_usage_repo, "utc_month_key", return_value="2027-01"):
            self.database.update_quotas({"daily_request_limit": 2, "monthly_request_limit": 1,
                "per_user_daily_request_limit": 2, "daily_budget_usd": 0.03,
                "monthly_budget_usd": 0.02, "per_user_daily_budget_usd": 0.03})
            self.database._conn.execute(
                "INSERT INTO ai_quota_reservations VALUES (?, ?, ?, ?, ?, ?)",
                ("last-month", user["user_id"], "2026-12-31", "2026-12", 0.02, datetime.now(timezone.utc).isoformat()),
            )
            self.database._conn.commit()
            self.assertEqual(self.database.reserve_ai_quota(user["user_id"], "new-month"), (True, None))

    def test_current_month_reservation_enforces_monthly_request_and_budget(self) -> None:
        from backend.db import ai_usage_repo

        user = self._make_user()
        with patch.object(ai_usage_repo, "utc_today_key", return_value="2026-12-15"), \
             patch.object(ai_usage_repo, "utc_month_key", return_value="2026-12"):
            self.database.update_quotas({"daily_request_limit": 3, "monthly_request_limit": 2,
                "per_user_daily_request_limit": 3, "daily_budget_usd": 0.10,
                "monthly_budget_usd": 0.02, "per_user_daily_budget_usd": 0.10})
            self.database._conn.execute(
                "INSERT INTO ai_quota_reservations VALUES (?, ?, ?, ?, ?, ?)",
                ("earlier-this-month", user["user_id"], "2026-12-01", "2026-12", 0.02, datetime.now(timezone.utc).isoformat()),
            )
            self.database._conn.commit()
            self.assertFalse(self.database.reserve_ai_quota(user["user_id"], "over-month")[0])

    def test_duplicate_usage_recording_is_idempotent_and_settles_reservation(self) -> None:
        user = self._make_user()
        self.assertTrue(self.database.reserve_ai_quota(user["user_id"], "duplicate-1")[0])
        event = {"id": "duplicate-1", "user_id": user["user_id"], "provider": "gemini",
                 "model": "m1", "cost": 0.001, "success": True, "request_id": "duplicate"}
        self.database.record_ai_usage(event)
        self.database.record_ai_usage(event)
        self.assertEqual(self.database.get_user_quota_status(user["user_id"])["daily_requests_used"], 1)
        self.assertIsNone(self.database.get_ai_reservation_budget("duplicate-1", user["user_id"]))

    def test_actual_cost_above_reservation_is_recorded_and_blocks_later_requests(self) -> None:
        user = self._make_user()
        self.database.update_quotas({
            "daily_request_limit": 10, "monthly_request_limit": 10,
            "per_user_daily_request_limit": 10, "daily_budget_usd": 0.01,
            "monthly_budget_usd": 0.01, "per_user_daily_budget_usd": 0.01,
        })
        self.assertEqual(self.database.reserve_ai_quota(user["user_id"], "overage-1"), (True, None))
        self.database.record_ai_usage({
            "id": "overage-1", "user_id": user["user_id"], "provider": "gemini",
            "model": "test", "input_tokens": 10, "output_tokens": 10,
            "total_tokens": 20, "cost": 0.02, "success": True,
        })
        self.assertEqual(self.database.get_user_quota_status(user["user_id"])["daily_cost_used"], 0.02)
        self.assertFalse(self.database.reserve_ai_quota(user["user_id"], "overage-2")[0])

    def test_below_and_equal_cost_settlements_preserve_remaining_quota(self) -> None:
        user = self._make_user()
        self.database.update_quotas({"daily_request_limit": 3, "monthly_request_limit": 3,
            "per_user_daily_request_limit": 3, "daily_budget_usd": 0.01,
            "monthly_budget_usd": 0.01, "per_user_daily_budget_usd": 0.01})
        self.assertTrue(self.database.reserve_ai_quota(user["user_id"], "settle-low")[0])
        self.database.record_ai_usage({"id": "settle-low", "user_id": user["user_id"],
            "provider": "gemini", "model": "test", "cost": 0.005, "success": True})
        self.assertTrue(self.database.reserve_ai_quota(user["user_id"], "settle-equal")[0])
        self.database.record_ai_usage({"id": "settle-equal", "user_id": user["user_id"],
            "provider": "gemini", "model": "test", "cost": 0.005, "success": True})
        self.assertFalse(self.database.reserve_ai_quota(user["user_id"], "settle-over-limit")[0])

    def test_unavailable_live_usage_can_settle_reserved_ceiling_without_fake_tokens(self) -> None:
        user = self._make_user()
        self.database.update_quotas({"daily_budget_usd": 0.01, "monthly_budget_usd": 0.01,
            "per_user_daily_budget_usd": 0.01})
        self.assertTrue(self.database.reserve_ai_quota(user["user_id"], "live-unknown")[0])
        ceiling = self.database.get_ai_reservation_budget("live-unknown", user["user_id"])
        self.database.record_ai_usage({"id": "live-unknown", "user_id": user["user_id"],
            "provider": "gemini", "model": "live", "task_type": "voice", "input_tokens": 0,
            "output_tokens": 0, "total_tokens": 0, "cost": ceiling, "usage_basis": "unavailable",
            "success": True})
        row = self.database._conn.execute(
            "SELECT input_tokens, output_tokens, cost, usage_basis FROM ai_usage_events WHERE id='live-unknown'"
        ).fetchone()
        self.assertEqual(tuple(row), (0, 0, ceiling, "unavailable"))

    def test_speech_gateway_settles_full_modality_cost_and_blocks_after_overage(self) -> None:
        from backend.ai.providers import provider_manager

        user = self._make_user()
        self.database.update_quotas({"daily_request_limit": 10, "monthly_request_limit": 10,
            "per_user_daily_request_limit": 10, "daily_budget_usd": 0.01,
            "monthly_budget_usd": 0.01, "per_user_daily_budget_usd": 0.01})
        gateway = AIGateway()
        with patch.object(provider_manager.circuits, "can_attempt", return_value=True), \
             patch.object(provider_manager.circuits, "record_success"):
            result = gateway.run_speech_task(
                user=user, task_type="stt", model="gemini-3.5-transcribe",
                request_id="speech-overage",
                call_fn=lambda: {"input_tokens": 1_000_000, "output_tokens": 100_000,
                    "tokens_reported": True, "usage_basis": "provider", "text": "recognized"},
            )
        self.assertEqual(result["usage_basis"], "provider")
        row = self.database._conn.execute(
            "SELECT id, cost, input_tokens, output_tokens, usage_basis FROM ai_usage_events WHERE request_id=?",
            ("speech-overage",),
        ).fetchone()
        self.assertEqual(tuple(row)[1:], (3.2, 1_000_000, 100_000, "provider"))
        event_id = row[0]
        self.assertRegex(event_id, r"^[0-9a-f]{32}$")
        self.assertIsNone(self.database.get_ai_reservation_budget(event_id, user["user_id"]))
        self.assertFalse(self.database.reserve_ai_quota(user["user_id"], "speech-after-overage")[0])

    def test_speech_provider_exception_settles_zero_and_releases_reservation(self) -> None:
        from backend.ai.providers import provider_manager

        user = self._make_user()
        gateway = AIGateway()
        with patch.object(provider_manager.circuits, "can_attempt", return_value=True), \
             patch.object(provider_manager.circuits, "record_failure"):
            with self.assertRaises(ProviderError):
                gateway.run_speech_task(
                    user=user, task_type="tts", model="gemini-3.8-flash-lite-tts",
                    request_id="speech-provider-error",
                    call_fn=lambda: (_ for _ in ()).throw(ProviderError("provider_unavailable", "offline", 503, True)),
                )
        row = self.database._conn.execute(
            "SELECT id, cost, success FROM ai_usage_events WHERE request_id=?", ("speech-provider-error",)
        ).fetchone()
        self.assertEqual(tuple(row)[1:], (0.0, 0))
        self.assertRegex(row[0], r"^[0-9a-f]{32}$")
        self.assertIsNone(self.database.get_ai_reservation_budget(row[0], user["user_id"]))

    def test_expired_reservation_cleanup_is_repeatable_and_concurrent(self) -> None:
        user = self._make_user()
        self.database._conn.execute(
            "INSERT INTO ai_quota_reservations VALUES (?, ?, ?, ?, ?, ?)",
            ("expired-cleanup", user["user_id"], "2020-01-01", "2020-01", 0.1, "2020-01-01T00:00:00Z"),
        )
        self.database._conn.commit()
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.database.cleanup_expired_ai_reservations(300), range(4)))
        self.assertEqual(sum(results), 1)
        self.assertIsNone(self.database.get_ai_reservation_budget("expired-cleanup", user["user_id"]))

    def test_audit_retention_removes_old_records_and_keeps_recent_records(self) -> None:
        self.database._conn.executemany(
            "INSERT INTO audit_logs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("audit-old", "2020-01-01T00:00:00Z", "u", "a@example.test", "A", "login", None, "old", "r1"),
                ("audit-recent", datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"), "u", "b@example.test", "B", "login", None, "recent", "r2"),
            ],
        )
        self.database._conn.commit()
        self.assertEqual(self.database.cleanup_expired_audit_logs(365), 1)
        self.assertEqual(self.database.cleanup_expired_audit_logs(365), 0)
        self.assertEqual([row["id"] for row in self.database.list_audit_logs()], ["audit-recent"])

    def test_routing_persistence_and_answer_move_validation(self) -> None:
        saved = self.database.update_routing_config(
            {
                "primary_model": "gemini-3.1-flash-lite",
                "secondary_fallbacks": [{"provider": "gemini", "model": "gemini-4-hydrogen"}],
            }
        )
        reloaded = self.database.get_routing_config()
        self.assertEqual(saved["secondary_fallbacks"], reloaded["secondary_fallbacks"])
        self.assertEqual(reloaded["secondary_fallbacks"][0]["model"], "gemini-4-hydrogen")

        ctx = {
            "legal_moves_san": ["e4", "d4", "Nf3"],
            "legal_moves_uci": ["e2e4", "d2d4", "g1f3"],
            "bestmove_san": "e4",
            "bestmove_uci": "e2e4",
            "multipv_lines": [{"rank": 1, "move_san": "e4", "pv_san": ["e4", "e5", "Nf3"]}],
        }
        bad = validate_coach_suggestion(
            {
                "answer": "Краще зіграти Qh5 або Bf8 для атаки.",
                "suggestion": "Зіграйте e4.",
                "suggested_move": "e4",
                "has_enough_data": True,
                "missing_information": None,
            },
            ctx,
        )
        self.assertFalse(bad["answer_moves_valid"])
        self.assertEqual(bad["unverified_moves"], ["Qh5", "Bf8"])

        good = validate_coach_suggestion(
            {
                "answer": "Після e4 чорні часто відповідають e5, далі Nf3.",
                "suggestion": "Зіграйте e4.",
                "suggested_move": "e4",
                "has_enough_data": True,
                "missing_information": None,
            },
            ctx,
        )
        self.assertTrue(good["answer_moves_valid"])
        self.assertEqual(good["unverified_moves"], [])

    def test_blitz_clock_timeout_and_increment(self) -> None:
        user = self._make_user()
        created = create_game(user, {"game_mode": "blitz", "starter_mode": "white"}, "req-clk")
        game = self.database.get_game(created["game_id"])
        assert game is not None
        game["clocks"]["white_ms"] = 100
        game["clocks"]["last_tick_at"] = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat().replace("+00:00", "Z")
        self.database.save_game(game)

        with patch("backend.game_service.game_analysis_service.enqueue_analysis"):
            res = apply_player_move(game, "e2e4", user["user_id"], "req-clk-move")

        self.assertEqual(res["status"], "timeout")
        self.assertEqual(res["winner"], "black")
        self.assertEqual(res["clocks"]["white_ms"], 0)

    def test_concurrent_move_uses_latest_game_snapshot(self) -> None:
        user = self._make_user()
        created = create_game(user, {"game_mode": "classic", "starter_mode": "white"}, "req-race")
        first_snapshot = self.database.get_game(created["game_id"])
        second_snapshot = self.database.get_game(created["game_id"])
        assert first_snapshot is not None and second_snapshot is not None

        feedback = {
            "eval_cp": 0,
            "mate": None,
            "bestmove": "e2e4",
            "quality": "best",
            "cp_loss": 0,
            "note": "Good move",
            "eval_snapshot": {"evaluation": 0.0, "mate": None, "bestmove": "e2e4", "depth": 8},
        }
        ai_reply = {
            "uci": "e7e5",
            "engine_label": "Test engine",
            "eval_snapshot": {"evaluation": 0.0, "mate": None, "bestmove": "g1f3", "depth": 8},
        }
        with patch("backend.game_service.evaluate_player_move", return_value=feedback), patch(
            "backend.game_service.compute_engine_reply", return_value=ai_reply
        ), patch(
            "backend.game_service.evaluate_position",
            return_value={"evaluation": 0.0, "mate": None, "bestmove": "g1f3", "depth": 8},
        ):
            apply_player_move(first_snapshot, "e2e4", user["user_id"], "req-race-first")
            with self.assertRaises(ValueError):
                apply_player_move(second_snapshot, "e2e4", user["user_id"], "req-race-duplicate")

        persisted = self.database.get_game(created["game_id"])
        assert persisted is not None
        self.assertEqual([move["uci"] for move in persisted["moves"]], ["e2e4", "e7e5"])

    def test_puzzle_hides_solution_until_solved(self) -> None:
        user = self._make_user()
        created = create_game(user, {"game_mode": "puzzle", "puzzle_index": 0}, "req-puz")
        self.assertNotIn("solution_uci", created["puzzle_meta"])

        game = self.database.get_game(created["game_id"])
        assert game is not None
        fake_feedback = {
            "eval_cp": 900,
            "mate": 1,
            "bestmove": "d1d8",
            "quality": "best",
            "cp_loss": 0,
            "note": "Мат!",
            "eval_snapshot": {"evaluation": 9.0, "mate": 1, "bestmove": "d1d8", "depth": 10, "source": "stockfish"},
        }
        with patch("backend.game_service.evaluate_player_move", return_value=fake_feedback), patch(
            "backend.game_service.game_analysis_service.enqueue_analysis"
        ):
            solved_res = apply_player_move(game, "d1d8", user["user_id"], "req-puz-solve")

        self.assertTrue(solved_res["puzzle_meta"]["solved"])
        self.assertIn("solution_uci", solved_res["puzzle_meta"])
        self.assertEqual(solved_res["winner"], "white")

    def test_custom_fen_initial_fen_preserved_for_analysis(self) -> None:
        user = self._make_user()
        custom_fen = "6k1/5ppp/8/8/8/8/5PPP/R3R1K1 w - - 0 1"
        created = create_game(
            user,
            {"game_mode": "custom", "custom_fen": custom_fen, "starter_mode": "white"},
            "req-cust",
        )
        self.assertEqual(created["initial_fen"], custom_fen)

        game = self.database.get_game(created["game_id"])
        assert game is not None
        with patch("backend.game_service.game_analysis_service.enqueue_analysis") as mock_enq:
            resign_game(game, user["user_id"], "req-cust-resign")

        mock_enq.assert_called_once()
        self.assertEqual(mock_enq.call_args.kwargs["initial_fen"], custom_fen)

    def test_force_analysis_is_forwarded_to_background_job(self) -> None:
        with patch.object(game_analysis_service._executor, "submit") as submit:
            job = game_analysis_service.enqueue_analysis(
                game_id="force-test",
                owner_id="owner",
                moves=[],
                player_color="white",
                force=True,
                request_id="force-test",
            )

        self.assertEqual(job["status"], "pending")
        self.assertTrue(submit.call_args.kwargs["force"])
