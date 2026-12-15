import unittest
import tempfile
import json
from pathlib import Path
from unittest.mock import Mock, patch

from backend.ai.errors import ProviderError
from evals.run_eval import (
    RATE_LIMIT_RETRY_DELAY_SECONDS,
    call_with_rate_limit_retry,
    cleanup_eval_resources,
    evaluate_expected_move_quality,
    is_provider_unavailability,
    judge_coach_explanation,
    report,
    run_local_chess_checks,
)


class EvalRetryTests(unittest.TestCase):
    def test_stockfish_move_quality_pass_fail_and_unavailable_are_distinct(self):
        case = {"id": "opening", "fen": "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1", "expected_moves": ["e4", "d4"]}
        root = {"source": "stockfish-19-local", "lines": [{"cp": 50}]}
        with patch("backend.stockfish_engine.evaluate_position", side_effect=[
            {"source": "stockfish-19-local", "lines": [{"cp": -30}]},
            {"source": "stockfish-19-local", "lines": [{"cp": -200}]},
        ]):
            result = evaluate_expected_move_quality(case, root)
        self.assertEqual(result["moves"]["e4"]["status"], "passed")
        self.assertEqual(result["moves"]["d4"]["status"], "failed")
        self.assertEqual(result["status"], "failed")
        with patch("backend.stockfish_engine.evaluate_position", return_value={"source": "lichess-cloud-eval", "lines": []}):
            result = evaluate_expected_move_quality(case, {"source": "lichess-cloud-eval", "lines": []})
        self.assertEqual(result["status"], "unavailable")

    def test_local_chess_check_detects_legal_and_illegal_dataset_moves(self):
        case = {
            "fen": "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
            "expected_moves": ["e4", "Qh5"],
        }
        checks = run_local_chess_checks(case)
        self.assertEqual(checks["expected_moves_legal"], {"e4": True, "Qh5": False})
        self.assertFalse(checks["dataset_expected_moves_valid"])

    def test_local_chess_check_accepts_legal_uci_expected_moves(self):
        case = {
            "fen": "r1bqkb1r/pppp1ppp/2n2n2/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 4 4",
            "expected_moves": ["Qxf7#", "h5f7"],
        }
        checks = run_local_chess_checks(case)
        self.assertEqual(checks["expected_moves_legal"], {"Qxf7#": True, "h5f7": True})
        self.assertTrue(checks["dataset_expected_moves_valid"])

    def test_report_rejects_status_metadata_that_disagrees_with_results(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.md"
            dataset = Path(directory) / "dataset.json"
            dataset.write_text(json.dumps([{"id": "case"}]), encoding="utf-8")
            run = {"run_at": "2026-12-15T00:00:00+00:00", "model": "m", "judge_model": "j",
                   "status": "passed", "results": [{"id": "case", "passed": False, "errors": []}]}
            with patch("evals.run_eval.REPORT_PATH", output), patch("evals.run_eval.DATASET_PATH", dataset):
                with self.assertRaisesRegex(ValueError, "status does not match"):
                    report(run)

    def test_provider_outages_are_unavailability_not_coach_failures(self) -> None:
        for kind in ("rate_limit", "provider_unavailable", "timeout", "circuit_open"):
            self.assertTrue(is_provider_unavailability(ProviderError(kind, "offline", 503)))
        self.assertFalse(is_provider_unavailability(ProviderError("invalid_response", "bad coach output", 502)))

    def test_retries_rate_limit_once_after_delay(self) -> None:
        request = Mock(
            side_effect=[
                ProviderError("rate_limit", "Too many requests", 429),
                {"answer": "ok"},
            ]
        )
        sleep = Mock()

        result = call_with_rate_limit_retry(
            request,
            provider_error_type=ProviderError,
            sleep=sleep,
        )

        self.assertEqual(result, {"answer": "ok"})
        self.assertEqual(request.call_count, 2)
        sleep.assert_called_once_with(RATE_LIMIT_RETRY_DELAY_SECONDS)

    def test_does_not_retry_other_provider_errors(self) -> None:
        request = Mock(side_effect=ProviderError("auth_error", "Missing key", 401, False))
        sleep = Mock()

        with self.assertRaises(ProviderError):
            call_with_rate_limit_retry(
                request,
                provider_error_type=ProviderError,
                sleep=sleep,
            )

        request.assert_called_once()
        sleep.assert_not_called()

    def test_unavailable_cases_are_not_counted_as_passed(self) -> None:
        results = [
            {"id": "quota", "passed": False, "status": "unavailable", "errors": ["rate_limit: 429"]},
            {"id": "quality", "passed": False, "errors": ["Suggestion did not match expected move"]},
            {"id": "ok", "passed": True, "provider": "gemini", "errors": []},
        ]
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.md"
            dataset = Path(directory) / "dataset.json"
            dataset.write_text(json.dumps([{"id": row["id"]} for row in results]), encoding="utf-8")
            with patch("evals.run_eval.REPORT_PATH", output), patch("evals.run_eval.DATASET_PATH", dataset):
                report({"run_at": "2026-12-15T00:00:00+00:00", "model": "coach", "judge_model": "judge", "results": results})
            content = output.read_text(encoding="utf-8")
        self.assertIn("- Passed: 1/3", content)
        self.assertIn("- Failed: 1/3", content)
        self.assertIn("- Unavailable: 1/3", content)
        self.assertIn("HTTP 429 rate limits: 1", content)
        self.assertIn("judge/evaluation errors: 0", content)
        self.assertIn("| quota |  |  |  |  |  | unavailable |  | - | - | - | UNAVAILABLE |", content)
        self.assertIn("AI quality could not be established", content)

    def _render(self, results, **metadata):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.md"
            dataset = Path(directory) / "dataset.json"
            dataset.write_text(json.dumps([{"id": row["id"]} for row in results]), encoding="utf-8")
            with patch("evals.run_eval.REPORT_PATH", output), patch("evals.run_eval.DATASET_PATH", dataset):
                report({"run_at": "2026-12-14T23:59:00+00:00", "model": "actual-model",
                        "judge_model": "actual-judge", "results": results, **metadata})
            return output.read_text(encoding="utf-8")

    def test_zero_passed_eighteen_unavailable_is_not_success(self):
        content = self._render([{"id": str(i), "passed": False, "status": "unavailable", "errors": []} for i in range(18)])
        self.assertIn("Passed: 0/18", content)
        self.assertIn("Unavailable: 18/18", content)
        self.assertIn("Run status: **UNAVAILABLE**", content)
        self.assertNotIn("Passed: 18/18", content)

    def test_eighteen_passed_renders_success(self):
        content = self._render([{"id": str(i), "passed": True, "provider": "gemini", "model": "actual-model", "errors": []} for i in range(18)])
        self.assertIn("Passed: 18/18", content)
        self.assertIn("Failed: 0/18", content)
        self.assertIn("Unavailable: 0/18", content)
        self.assertIn("Run status: **PASSED**", content)

    def test_mixed_results_and_actual_metadata_are_rendered(self):
        content = self._render([
            {"id": "p", "passed": True, "provider": "gemini", "model": "case-model", "errors": []},
            {"id": "f", "passed": False, "errors": ["quality error"]},
            {"id": "u", "passed": False, "status": "unavailable", "errors": ["offline"]},
        ])
        self.assertIn("Run time (UTC): 2026-12-14T23:59:00+00:00", content)
        self.assertIn("Model: `actual-model`", content)
        self.assertIn("Judge model: `actual-judge`", content)
        self.assertIn("Provider(s) observed: gemini", content)
        self.assertIn("Passed: 1/3", content)
        self.assertIn("Failed: 1/3", content)
        self.assertIn("Unavailable: 1/3", content)
        self.assertIn("| p |  | case-model | gemini |", content)

    def test_invalid_or_missing_run_metadata_is_rejected(self):
        for data in ({}, {"run_at": "bad", "model": "m", "judge_model": "j", "results": []},
                     {"run_at": "2026-01-01T00:00:00Z", "model": "m", "judge_model": "j", "results": [{"passed": 1}]}):
            with self.assertRaises(ValueError):
                report(data)

    def test_truncated_or_mock_success_run_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            dataset = Path(directory) / "dataset.json"
            dataset.write_text(json.dumps([{"id": "one"}, {"id": "two"}]), encoding="utf-8")
            valid_meta = {"run_at": "2026-01-01T00:00:00Z", "model": "m", "judge_model": "j"}
            with patch("evals.run_eval.DATASET_PATH", dataset):
                with self.assertRaises(ValueError):
                    report({**valid_meta, "results": [{"id": "one", "passed": True, "provider": "gemini"}]})
                with self.assertRaises(ValueError):
                    report({**valid_meta, "results": [
                        {"id": "one", "passed": True, "provider": "mock"},
                        {"id": "two", "passed": True, "provider": "gemini"},
                    ]})

    def test_cleanup_waits_for_workers_then_closes_sqlite_before_removal(self) -> None:
        import sys
        import sqlite3
        from types import SimpleNamespace

        events = []

        class WorkerPool:
            def shutdown(self, *, wait):
                self.assert_wait = wait
                events.append("workers")

        class Handle:
            def __init__(self, connection):
                self.connection = connection

            def close(self):
                self.connection.close()
                events.append("database")

        previous = {name: sys.modules.get(name) for name in (
            "backend.analysis_service", "backend.stockfish_engine", "backend.database"
        )}
        try:
            for _ in range(3):
                sys.modules["backend.analysis_service"] = SimpleNamespace(
                    game_analysis_service=SimpleNamespace(_executor=WorkerPool())
                )
                sys.modules["backend.stockfish_engine"] = SimpleNamespace(
                    local_stockfish=SimpleNamespace(close=lambda: events.append("stockfish"))
                )
                temp = tempfile.TemporaryDirectory(prefix="chessmind-eval-test-")
                path = Path(temp.name)
                connection = sqlite3.connect(path / "eval.sqlite3")
                connection.execute("CREATE TABLE lifecycle_check (id INTEGER)")
                sys.modules["backend.database"] = SimpleNamespace(db=Handle(connection))
                cleanup_eval_resources(temp)
                self.assertFalse(path.exists())
            self.assertEqual(events, ["workers", "stockfish", "database"] * 3)
        finally:
            for name, module in previous.items():
                if module is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = module

    def test_judge_default_and_threat_plan_gate_are_preserved(self) -> None:
        from evals.run_eval import DEFAULT_JUDGE_MODEL, JUDGE_RESPONSE_SCHEMA

        self.assertEqual(DEFAULT_JUDGE_MODEL, "gemini-3.5-flash-lite")
        self.assertIn("mentions_threat_or_plan", JUDGE_RESPONSE_SCHEMA["required"])
        source = Path(__file__).parents[1] / "evals" / "run_eval.py"
        self.assertIn("model=judge_model", source.read_text(encoding="utf-8"))
        self.assertIn("does not mention a concrete threat or plan", source.read_text(encoding="utf-8"))

    def test_selected_judge_model_and_full_position_context_reach_request(self) -> None:
        response = Mock()
        response.read.return_value = json.dumps({
            "candidates": [{"content": {"parts": [{"text": json.dumps({
                "mentions_threat_or_plan": True,
                "aligns_with_engine_pv": True,
                "clarity_score": 4,
            })}]}}]
        }).encode("utf-8")
        manager = Mock()
        manager.__enter__ = Mock(return_value=response)
        manager.__exit__ = Mock(return_value=False)
        ctx = {"fen": "fen-value", "side_to_move": "w", "legal_moves_san": ["e4"],
               "level": "beginner", "question": "why", "multipv_lines": []}
        coach_response = {"answer": "A plan", "suggestion": "Develop", "suggested_move": "e4"}
        with patch("backend.config.get_gemini_api_key", return_value="test-key"), \
             patch("urllib.request.urlopen", return_value=manager) as open_url:
            result = judge_coach_explanation(ctx, coach_response, model="selected-judge")
        self.assertTrue(result["mentions_threat_or_plan"])
        request = open_url.call_args.args[0]
        self.assertIn("/models/selected-judge:generateContent", request.full_url)
        payload = json.loads(request.data)
        prompt = payload["contents"][0]["parts"][0]["text"]
        self.assertIn("fen-value", prompt)
        self.assertIn("e4", prompt)

    def test_runner_exception_still_invokes_temporary_database_cleanup(self) -> None:
        from evals import run_eval

        temp = tempfile.TemporaryDirectory(prefix="chessmind-eval-exception-")
        path = Path(temp.name)
        original_db_path = run_eval.os.environ.get("CHESSMIND_DB_PATH")
        with patch.object(run_eval.tempfile, "TemporaryDirectory", return_value=temp), \
             patch.object(run_eval, "_run_eval", side_effect=RuntimeError("evaluation failed")), \
             patch.object(run_eval, "cleanup_eval_resources", side_effect=lambda directory: directory.cleanup()):
            with self.assertRaisesRegex(RuntimeError, "evaluation failed"):
                run_eval.main()
        self.assertFalse(path.exists())
        self.assertEqual(run_eval.os.environ.get("CHESSMIND_DB_PATH"), original_db_path)


if __name__ == "__main__":
    unittest.main()
