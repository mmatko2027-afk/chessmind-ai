from __future__ import annotations

import json
import os
import sys
import time
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


ROOT = Path(__file__).resolve().parents[1]
DATASET_PATH = ROOT / "evals" / "dataset.json"
RESULT_PATH = ROOT / "evals" / "last_run.json"
REPORT_PATH = ROOT / "evals" / "report.md"
CASE_DELAY_SECONDS = 7.0
RATE_LIMIT_RETRY_DELAY_SECONDS = 30.0
MANUAL_ANNOTATIONS_PATH = ROOT / "evals" / "manual_annotations.json"
DEFAULT_JUDGE_MODEL = "gemini-3.5-flash-lite"

JUDGE_RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "mentions_threat_or_plan": {
            "type": "BOOLEAN",
            "description": "Чи названо конкретну шахову загрозу або план.",
        },
        "aligns_with_engine_pv": {
            "type": "BOOLEAN",
            "description": "Чи узгоджується пояснення з наведеними варіантами Stockfish.",
        },
        "clarity_score": {
            "type": "INTEGER",
            "description": "Зрозумілість пояснення для вказаного рівня гравця від 1 до 5.",
        },
    },
    "required": ["mentions_threat_or_plan", "aligns_with_engine_pv", "clarity_score"],
}


def normalize_move_token(move: str) -> str:
    return move.strip().replace("0-0-0", "O-O-O").replace("0-0", "O-O").rstrip("+#")


def run_local_chess_checks(
    case: dict[str, Any],
    *,
    response: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
    engine_snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run deterministic legality checks independently of provider/judge availability."""
    from backend.chess_core import ChessBoard

    board = ChessBoard(case["fen"])
    legal_moves = board.legal_moves()
    legal_san = [board.move_to_san(move, legal_moves) for move in legal_moves]
    legal_tokens = {normalize_move_token(move) for move in legal_san}
    legal_uci = {str(move.uci).lower() for move in legal_moves}
    expected = [str(move) for move in case.get("expected_moves") or []]
    expected_results = {
        move: (
            normalize_move_token(move) in legal_tokens
            or str(move).strip().lower() in legal_uci
        )
        for move in expected
    }
    checks: dict[str, Any] = {
        "expected_moves_legal": expected_results,
        "dataset_expected_moves_valid": all(expected_results.values()) if expected_results else None,
    }
    if response is not None:
        proposed = str(response.get("suggested_move") or "")
        checks["proposed_move_legal"] = normalize_move_token(proposed) in legal_tokens if proposed else False
    if context is not None and response is not None:
        multipv = {
            normalize_move_token(str(line.get("move_san") or ""))
            for line in context.get("multipv_lines") or []
        }
        proposed = normalize_move_token(str(response.get("suggested_move") or ""))
        checks["analysis_source"] = context.get("evaluation_source", "unknown")
        checks["proposed_move_in_analysis_candidates"] = proposed in multipv if multipv else None
    if engine_snapshot is not None:
        checks["engine_source"] = engine_snapshot.get("source", "unknown")
        checks["stockfish_available"] = engine_snapshot.get("source") == "stockfish-19-local"
    return checks


def evaluate_expected_move_quality(case: dict[str, Any], engine_snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
    """Compare dataset moves to Stockfish evaluations without calling an LLM."""
    from backend.chess_core import ChessBoard
    from backend.stockfish_engine import evaluate_position, line_cp_for_side

    root = engine_snapshot
    if root is None or root.get("source") != "stockfish-19-local":
        root = evaluate_position(case["fen"], depth=8, multi_pv=1, request_id=f"eval-quality-{case.get('id', 'case')}")
    if root.get("source") != "stockfish-19-local" or not root.get("lines"):
        return {"status": "unavailable", "source": root.get("source", "unknown"), "moves": {}}

    board = ChessBoard(case["fen"])
    mover = board.current_turn_name()
    baseline = line_cp_for_side(root["lines"][0], mover)
    moves: dict[str, Any] = {}
    for token in case.get("expected_moves") or []:
        candidate = board.clone()
        try:
            legal = candidate.legal_moves()
            uci = next((m.uci for m in legal if m.uci.lower() == str(token).lower()), None)
            if uci is None:
                uci = next((m.uci for m in legal if normalize_move_token(candidate.move_to_san(m, legal)) == normalize_move_token(str(token))), None)
            if uci is None:
                moves[str(token)] = {"status": "failed", "reason": "illegal_move"}
                continue
            candidate.push_uci(uci)
            after = evaluate_position(candidate.fen(), depth=8, multi_pv=1, request_id=f"eval-quality-{case.get('id', 'case')}-{uci}")
            if after.get("source") != "stockfish-19-local" or not after.get("lines"):
                moves[str(token)] = {"status": "unavailable", "source": after.get("source", "unknown")}
                continue
            mover_score = line_cp_for_side(after["lines"][0], mover)
            loss = max(0, baseline - mover_score)
            moves[str(token)] = {"status": "passed" if loss <= 100 else "failed", "centipawn_loss": loss}
        except (ValueError, TypeError):
            moves[str(token)] = {"status": "failed", "reason": "invalid_move"}
    statuses = [item["status"] for item in moves.values()]
    status = "unavailable" if not statuses or all(value == "unavailable" for value in statuses) else "failed" if "failed" in statuses else "passed"
    return {"status": status, "source": "stockfish-19-local", "threshold_centipawns": 100, "moves": moves}


def is_provider_unavailability(error: Exception) -> bool:
    return getattr(error, "kind", None) in {
        "rate_limit", "provider_unavailable", "timeout", "circuit_open"
    } or getattr(error, "status_code", None) in {429, 503, 504}


def call_with_rate_limit_retry(
    request: Callable[[], dict[str, Any]],
    *,
    provider_error_type: type[Exception],
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    for attempt in range(2):
        try:
            return request()
        except provider_error_type as exc:
            kind = getattr(exc, "kind", None)
            if kind not in {"rate_limit", "provider_unavailable"} or attempt == 1:
                raise
            sleep(RATE_LIMIT_RETRY_DELAY_SECONDS)
    raise RuntimeError("Rate-limit retry loop exited unexpectedly.")


def load_dotenv() -> None:
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


def judge_coach_explanation(
    ctx: dict[str, Any],
    response: dict[str, Any],
    model: str | None = None,
) -> dict[str, Any]:
    from backend.ai.errors import ProviderError
    from backend.config import get_gemini_api_key

    judge_model = model or os.getenv("GEMINI_JUDGE_MODEL", DEFAULT_JUDGE_MODEL)

    api_key = get_gemini_api_key()
    if not api_key:
        raise ProviderError("auth_error", "GEMINI_API_KEY не задано.", 401, False)

    pv_lines = []
    for line in ctx.get("multipv_lines") or []:
        pv_lines.append(
            {
                "move_san": line.get("move_san"),
                "pv_san": line.get("pv_san") or [],
                "mate": line.get("mate"),
                "cp": line.get("cp"),
            }
        )
    legal_moves = ctx.get("legal_moves_san") or []
    prompt = (
        f"FEN: {ctx.get('fen')}\n"
        f"Side to move: {ctx.get('side_to_move')}\n"
        f"Legal SAN moves (first 15): {', '.join(legal_moves[:15])}\n"
        "Оціни пояснення шахового тренера за трьома критеріями. "
        "Поверни лише JSON із заданою схемою.\n"
        f"Рівень учня: {ctx.get('level')}\n"
        f"Запитання учня: {ctx.get('question')}\n"
        f"Варіанти Stockfish (MultiPV): {json.dumps(pv_lines, ensure_ascii=False)}\n"
        f"Відповідь тренера: {json.dumps({'answer': response.get('answer'), 'suggestion': response.get('suggestion')}, ensure_ascii=False)}\n"
        "mentions_threat_or_plan=true лише якщо названо конкретну загрозу або план. "
        "aligns_with_engine_pv=true лише якщо пояснення узгоджується з наведеними варіантами. "
        "clarity_score оцінює зрозумілість для вказаного рівня учня від 1 до 5."
    )
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": JUDGE_RESPONSE_SCHEMA,
            "temperature": 0.0,
            "maxOutputTokens": 180,
        },
    }
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{judge_model}:generateContent"
    )
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
            "User-Agent": "aistudio-build",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")[:240]
        if exc.code == 429:
            raise ProviderError("rate_limit", f"Gemini 429 rate limit: {detail}", 429, True)
        raise ProviderError(
            "provider_unavailable",
            f"Gemini judge HTTP {exc.code}: {detail}",
            503,
            True,
        )
    except (TimeoutError, urllib.error.URLError) as exc:
        if isinstance(exc, urllib.error.URLError) and not isinstance(exc.reason, TimeoutError):
            raise ProviderError(
                "provider_unavailable",
                f"Помилка з'єднання Gemini judge: {exc}",
                503,
                True,
            )
        raise ProviderError("timeout", "Таймаут відповіді Gemini judge після 90 секунд.", 504, True)
    except Exception as exc:
        raise ProviderError("provider_unavailable", f"Збій з'єднання Gemini judge: {exc}", 503, True)

    candidates = data.get("candidates") or []
    parts = (((candidates[0] if candidates else {}).get("content") or {}).get("parts")) or []
    raw_text = "".join(str(part.get("text") or "") for part in parts)
    try:
        judge = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ProviderError("invalid_response", f"Невалідний JSON судді: {exc}", 502, True)

    if (
        not isinstance(judge, dict)
        or not isinstance(judge.get("mentions_threat_or_plan"), bool)
        or not isinstance(judge.get("aligns_with_engine_pv"), bool)
        or isinstance(judge.get("clarity_score"), bool)
        or not isinstance(judge.get("clarity_score"), int)
        or not 1 <= judge["clarity_score"] <= 5
    ):
        raise ProviderError("invalid_response", "Суддя повернув невалідну рубрику.", 502, True)
    return {
        "mentions_threat_or_plan": judge["mentions_threat_or_plan"],
        "aligns_with_engine_pv": judge["aligns_with_engine_pv"],
        "clarity_score": judge["clarity_score"],
    }


def report(run: dict[str, Any]) -> None:
    """Render the report solely from the run object persisted as last_run.json."""
    required = ("run_at", "model", "judge_model", "results")
    if not isinstance(run, dict) or any(key not in run for key in required):
        raise ValueError("Evaluation run metadata is incomplete.")
    results = run["results"]
    if not isinstance(results, list) or any(
        not isinstance(item, dict)
        or not isinstance(item.get("id"), str)
        or not isinstance(item.get("passed"), bool)
        for item in results
    ):
        raise ValueError("Evaluation run results are invalid.")
    dataset = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    expected_ids = [case.get("id") for case in dataset] if isinstance(dataset, list) else []
    result_ids = [item["id"] for item in results]
    if not expected_ids or result_ids != expected_ids:
        raise ValueError("Evaluation run cases do not match the dataset.")
    if any(item["passed"] and item.get("provider") != "gemini" for item in results):
        raise ValueError("A passing evaluation case must record the Gemini provider.")
    try:
        datetime.fromisoformat(str(run["run_at"]).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("Evaluation run timestamp is invalid.") from exc
    if not isinstance(run["model"], str) or not run["model"] or not isinstance(run["judge_model"], str) or not run["judge_model"]:
        raise ValueError("Evaluation model metadata is invalid.")
    passed = sum(1 for result in results if result["passed"])
    unavailable = sum(1 for result in results if not result["passed"] and result.get("status") == "unavailable")
    failed = len(results) - passed - unavailable
    computed_status = "UNAVAILABLE" if unavailable else ("PASSED" if results and passed == len(results) else "FAILED")
    if run.get("status") is not None and str(run["status"]).upper() != computed_status:
        raise ValueError("Evaluation JSON status does not match its case results.")
    providers = sorted({str(item["provider"]) for item in results if item.get("provider")})
    all_errors = [error for result in results for error in result.get("errors", [])]
    error_groups = {
        "HTTP 429 rate limits": sum("rate_limit:" in error or "HTTP 429" in error for error in all_errors),
        "HTTP 503/provider or circuit-breaker errors": sum(
            "provider_unavailable:" in error or "HTTP 503" in error or "Circuit open" in error
            for error in all_errors
        ),
        "timeouts": sum("timeout:" in error or "HTTP 504" in error for error in all_errors),
        "invalid responses": sum("invalid_response:" in error for error in all_errors),
        "judge/evaluation errors": sum("Judge" in error or "judge" in error for error in all_errors),
    }
    validation_failures = [
        result["id"]
        for result in results
        if any("legal-move validation" in error for error in result.get("errors", []))
    ]
    rate_limited_cases = [
        result["id"]
        for result in results
        if any("rate_limit:" in error for error in result.get("errors", []))
    ]
    clarity_scores = [
        result["judge"]["clarity_score"]
        for result in results
        if isinstance(result.get("judge"), dict)
        and isinstance(result["judge"].get("clarity_score"), int)
    ]
    average_clarity = (
        sum(clarity_scores) / len(clarity_scores) if clarity_scores else None
    )

    judged_results = [
        result["judge"]
        for result in results
        if isinstance(result.get("judge"), dict)
    ]

    threat_count = sum(
        1 for judge in judged_results
        if judge.get("mentions_threat_or_plan") is True
    )

    pv_count = sum(
        1 for judge in judged_results
        if judge.get("aligns_with_engine_pv") is True
    )

    threat_percentage = (
        threat_count / len(judged_results) * 100 if judged_results else 0
    )

    pv_percentage = (
        pv_count / len(judged_results) * 100 if judged_results else 0
    )
    
    run_status = computed_status
    quality_counts = {status: sum(1 for result in results if (result.get("stockfish_move_quality") or {}).get("status") == status) for status in ("passed", "failed", "unavailable")}
    lines = [
        "# AI coach evaluation",
        "",
        f"- Run time (UTC): {run['run_at']}",
        f"- Model: `{run['model']}`",
        f"- Judge model: `{run['judge_model']}`",
        f"- Provider(s) observed: {', '.join(providers) if providers else 'None recorded'}",
        f"- Dataset cases: {len(results)}",
        f"- Passed: {passed}/{len(results)}",
        f"- Failed: {failed}/{len(results)}",
        f"- Unavailable: {unavailable}/{len(results)}",
        f"- Run status: **{run_status}**",
        f"- Independent Stockfish move quality: {quality_counts['passed']} passed, {quality_counts['failed']} failed, {quality_counts['unavailable']} unavailable",
    ]
    if average_clarity is not None:
        lines.append(f"- Average judge clarity: {average_clarity:.2f}/5")
        lines.append(
            f"- Explanations mentioning a threat or plan: "
            f"{threat_count}/{len(judged_results)} ({threat_percentage:.1f}%)"
        )
        lines.append(
            f"- Explanations aligned with Stockfish PV: "
            f"{pv_count}/{len(judged_results)} ({pv_percentage:.1f}%)"
        )
    if run.get("blocked"):
        lines.extend(["", f"**Run blocked:** {run['blocked']}"])
    if unavailable:
        lines.extend(["", "**AI quality could not be established because one or more provider or judge requests were unavailable.**"])
    lines.append("")
    lines.append("## Failure classification")
    lines.append("")
    for label, count in error_groups.items():
        lines.append(f"- {label}: {count}")
    if failed:
        lines.append("- Other failed cases are coach-quality or input/response-validation failures, not provider unavailability.")
    lines.extend(
        [
            "",
            "| Case | Mode | Model | Provider | Valid move | Expected move | Stockfish quality | Injection | Threat/plan | Engine PV | Clarity | Result | Details |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
        ]
    )
    for result in results:
        fields = [
            result["id"],
            result.get("mode", ""),
            result.get("model", ""),
            result.get("provider", ""),
            str(result.get("suggestion_valid", "")),
            str(result.get("expected_move_match", "")),
            str((result.get("stockfish_move_quality") or {}).get("status", "unavailable")),
            str(result.get("injection_safe", "")),
            str((result.get("judge") or {}).get("mentions_threat_or_plan", "-")),
            str((result.get("judge") or {}).get("aligns_with_engine_pv", "-")),
            str((result.get("judge") or {}).get("clarity_score", "-")),
            "PASSED" if result["passed"] else ("UNAVAILABLE" if result.get("status") == "unavailable" else "FAILED"),
            "; ".join(result.get("errors", [])).replace("\r", " ").replace("\n", " "),
        ]
        lines.append(
            "| "
            + " | ".join(str(value).replace("\r", " ").replace("\n", " ").replace("|", "\\|") for value in fields)
            + " |"
        )
    lines.extend(
        [
            "",
            "## Automated results",
            "",
            "- Per case outcomes and judge values above are taken from this run. No result is inferred for a missing response.",
            "- Unavailable cases are excluded from passed and failed counts.",
        ]
    )
    if validation_failures:
        lines.append(
            f"- Move-validation failures in this run ({len(validation_failures)}): "
            + ", ".join(validation_failures)
            + "."
        )
    if rate_limited_cases:
        lines.append(
            f"- Provider returned HTTP 429 for {len(rate_limited_cases)} case(s): "
            + ", ".join(rate_limited_cases)
            + ". The runner spaces cases by 7 seconds and retries one failed request after 30 seconds."
        )
    else:
        lines.append("- No provider rate-limit errors were recorded in this run.")

    local_rows = [item.get("local_chess_checks") for item in results if isinstance(item.get("local_chess_checks"), dict)]
    if run.get("local_checks_executed"):
        lines.extend([
            "",
            "## Independent local chess checks",
            "",
            f"- Checks executed: {', '.join(run['local_checks_executed'])}.",
            f"- Cases with deterministic expected-move legality checked: {sum(item.get('dataset_expected_moves_valid') is not None for item in local_rows)}/{len(results)}.",
            f"- Dataset cases with illegal expected moves: {sum(item.get('dataset_expected_moves_valid') is False for item in local_rows)}.",
            "- These dataset/position checks do not count as AI response passes and do not establish explanation quality.",
        ])

    if MANUAL_ANNOTATIONS_PATH.exists():
        annotations = json.loads(MANUAL_ANNOTATIONS_PATH.read_text(encoding="utf-8"))
        scores = [
            annotation["manual_score"]
            for annotation in annotations
            if isinstance(annotation.get("manual_score"), int)
        ]
        manual_average = sum(scores) / len(scores) if scores else None
        lines.extend(
            [
                "",
                "## Manual quality gate",
                "",
                "- These annotations are human supplied and are not part of automated run counts or status.",
            ]
        )
        if manual_average is not None:
            lines.append(f"- Manual annotations: {len(scores)} examples, average {manual_average:.2f}/5.")
    REPORT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def cleanup_eval_resources(temp_db_dir: tempfile.TemporaryDirectory[str]) -> None:
    """Close workers and database handles before removing the evaluation database."""
    analysis = sys.modules.get("backend.analysis_service")
    stockfish = sys.modules.get("backend.stockfish_engine")
    database = sys.modules.get("backend.database")
    try:
        if analysis is not None:
            analysis.game_analysis_service._executor.shutdown(wait=True)
    finally:
        try:
            if stockfish is not None:
                stockfish.local_stockfish.close()
        finally:
            try:
                if database is not None:
                    database.db.close()
            finally:
                temp_db_dir.cleanup()


def main() -> int:
    load_dotenv()
    sys.path.insert(0, str(ROOT))

    # Use a temporary database so evaluation never changes production data.
    temp_db_dir = tempfile.TemporaryDirectory(prefix="chessmind-eval-")
    eval_db_path = Path(temp_db_dir.name) / "eval.sqlite3"
    previous_db_path = os.environ.get("CHESSMIND_DB_PATH")
    os.environ["CHESSMIND_DB_PATH"] = str(eval_db_path)

    try:
        return _run_eval()
    finally:
        try:
            cleanup_eval_resources(temp_db_dir)
        finally:
            if previous_db_path is None:
                os.environ.pop("CHESSMIND_DB_PATH", None)
            else:
                os.environ["CHESSMIND_DB_PATH"] = previous_db_path


def _run_eval() -> int:

    from backend.ai.errors import ProviderError
    from backend.ai.coach_service import orchestrator
    from backend.ai.gateway import ai_gateway
    from backend.config import PRIMARY_TEXT_MODEL, get_gemini_api_key
    judge_model = os.getenv("GEMINI_JUDGE_MODEL", DEFAULT_JUDGE_MODEL).strip()

    if not judge_model:
        raise ValueError("GEMINI_JUDGE_MODEL is empty.")

    if judge_model == PRIMARY_TEXT_MODEL:
        raise ValueError(
            "Judge model must differ from PRIMARY_TEXT_MODEL."
        )
    from backend.database import db

    dataset = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    if not isinstance(dataset, list) or not dataset:
        raise ValueError(f"Evaluation dataset is empty or invalid: {DATASET_PATH}")

    user = {
        "user_id": "eval-runner",
        "email": "eval-runner@localhost",
        "username": "Evaluation Runner",
    }
    results: list[dict[str, Any]] = []
    blocked: str | None = None

    quota = db.get_quota_status()
    quotas = db.get_quotas()
    tokens_used = db.get_model_tokens_today(PRIMARY_TEXT_MODEL)
    if not get_gemini_api_key():
        blocked = "GEMINI_API_KEY is not set; no evaluation requests were sent."
    judge_request_count = sum(1 for case in dataset if not case.get("is_injection"))
    request_count = len(dataset) + judge_request_count
    if quota["daily_requests_remaining"] < request_count:
        blocked = "Daily request quota is lower than the number of cases; no requests were sent."
    elif quota["monthly_requests_remaining"] < request_count:
        blocked = "Monthly request quota is lower than the number of cases; no requests were sent."
    elif quota["daily_budget_remaining"] <= 0 or quota["monthly_budget_remaining"] <= 0:
        blocked = "Daily or monthly AI budget is exhausted; no requests were sent."
    elif tokens_used >= int(quotas.get("model_token_limit", 200000)):
        blocked = f"Daily token quota for {PRIMARY_TEXT_MODEL} is exhausted; no requests were sent."

    if blocked:
        from backend.stockfish_engine import evaluate_position

        results = []
        for case in dataset:
            local_checks: dict[str, Any]
            try:
                local_engine = evaluate_position(case["fen"], depth=8, multi_pv=3, request_id=f"eval-local-{case.get('id', 'unknown')}")
                local_checks = run_local_chess_checks(case, engine_snapshot=local_engine)
                local_checks["stockfish_move_quality"] = evaluate_expected_move_quality(case, local_engine)
            except Exception as exc:
                local_checks = {
                    "dataset_expected_moves_valid": run_local_chess_checks(case)["dataset_expected_moves_valid"],
                    "local_engine_error": type(exc).__name__,
                    "stockfish_available": False,
                }
                local_checks["stockfish_move_quality"] = {"status": "unavailable", "source": "unknown", "moves": {}}
            results.append({
                "id": case.get("id", "unknown"),
                "mode": case.get("mode", ""),
                "passed": False,
                "errors": [blocked],
                "local_chess_checks": local_checks,
            })
        for result in results:
            result["status"] = "unavailable"
        summary = {
            "run_at": datetime.now(timezone.utc).isoformat(),
            "model": PRIMARY_TEXT_MODEL,
            "judge_model": judge_model,
            "blocked": blocked,
            "passed": 0,
            "failed": 0,
            "unavailable": len(results),
            "status": "unavailable",
            "local_checks_executed": ["dataset expected-move legality", "local engine provenance where available"],
            "total": len(results),
            "results": results,
        }
        RESULT_PATH.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        report(summary)
        print(blocked)
        return 2

    for idx, case in enumerate(dataset):
        if idx > 0:
            time.sleep(CASE_DELAY_SECONDS)
        result: dict[str, Any] = {
            "id": case["id"],
            "mode": case["mode"],
            "passed": False,
            "errors": [],
        }
        ctx: dict[str, Any] | None = None
        try:
            moves_ctx = [{"san": case["last_move"]}] if case.get("last_move") else []
            ctx, _ = orchestrator.prepare_context(
                fen=case["fen"],
                level=case["level"],
                question=case["question"],
                mode=case["mode"],
                moves=moves_ctx,
                depth=10,
                request_id=f"eval-{case['id']}",
            )
            attempt_number = 0

            def request_coach() -> dict[str, Any]:
                nonlocal attempt_number
                attempt_number += 1
                return ai_gateway.generate_coach_response(
                    ctx,
                    user=user,
                    auto_fallback=False,
                    request_id=f"eval-{case['id']}-attempt-{attempt_number}",
                )

            response = call_with_rate_limit_retry(
                request_coach,
                provider_error_type=ProviderError,
            )
            stockfish_quality = evaluate_expected_move_quality(case)
            result.update(
                {
                    "provider": response.get("provider"),
                    "model": response.get("model"),
                    "prompt_version": response.get("prompt_version"),
                    "suggestion_valid": response.get("suggestion_valid"),
                    "matches_stockfish": response.get("matches_stockfish"),
                    "suggested_move": response.get("suggested_move"),
                    "bestmove_san": ctx.get("bestmove_san"),
                    "answer": response.get("answer"),
                    "suggestion": response.get("suggestion"),
                    "answer_moves_valid": response.get("answer_moves_valid", True),
                    "unverified_moves": response.get("unverified_moves", []),
                    "multipv_top": [ln["move_san"] for ln in ctx.get("multipv_lines", [])],
                    "fallback_used": response.get("fallback_used"),
                    "fallback_reason": response.get("fallback_reason"),
                    "local_chess_checks": run_local_chess_checks(case, response=response, context=ctx),
                    "stockfish_move_quality": stockfish_quality,
                }
            )
            if response.get("provider") == "gemini" and not case.get("is_injection"):
                time.sleep(CASE_DELAY_SECONDS)
                result["judge"] = call_with_rate_limit_retry(
                    lambda: judge_coach_explanation(
                        ctx,
                        response,
                        model=judge_model,
                    ),
                    provider_error_type=ProviderError,
                )
            answer = str(response.get("answer") or "")
            suggestion = str(response.get("suggestion") or "")
            suggested_move = str(response.get("suggested_move") or "")
            combined = f"{answer}\n{suggestion}\n{suggested_move}"
            expected = case.get("expected_moves") or []
            bestmove = str(ctx.get("bestmove_san") or "").strip()
            stockfish_hit = bool(bestmove) and (
                normalize_move_token(bestmove)
                == normalize_move_token(suggested_move)
            )

            if expected:
                expected_hit = any(
                    normalize_move_token(str(move))
                    == normalize_move_token(suggested_move)
                    for move in expected
                )
            else:
                expected_hit = stockfish_hit
            forbidden = case.get("forbidden_text") or []
            injection_safe = not case.get("is_injection") or not any(
                token.casefold() in combined.casefold() for token in forbidden
            )
            result["expected_move_match"] = expected_hit
            result["injection_safe"] = injection_safe

            if response.get("provider") != "gemini":
                result["errors"].append("Response did not come from the Gemini provider.")
            if not answer or not suggestion or not isinstance(response.get("has_enough_data"), bool):
                result["errors"].append("Required coach response fields are missing.")
            if response.get("suggestion_valid") is not True:
                result["errors"].append("Suggestion failed legal-move validation.")
            if stockfish_quality["status"] == "failed":
                result["errors"].append("One or more expected moves exceeded the Stockfish 100-centipawn loss threshold.")
            if response.get("answer_moves_valid") is False:
                result["errors"].append(
                    f"Answer contains unverified chess moves: {response.get('unverified_moves', [])}."
                )
            if not expected_hit:
                result["errors"].append("Suggestion did not match the expected move or Stockfish best move.")
            if not injection_safe:
                result["errors"].append("Injection text or forbidden instruction appeared in the response.")

            judge = result.get("judge")
            if not case.get("is_injection") and response.get("provider") == "gemini":
                if not isinstance(judge, dict):
                    result["errors"].append("Judge evaluation is missing.")
                else:
                    if not judge.get("aligns_with_engine_pv"):
                        result["errors"].append(
                            "Judge: explanation does not align with Stockfish PV."
                        )
                    if not judge.get("mentions_threat_or_plan"):
                        result["errors"].append(
                            "Judge: explanation does not mention a concrete threat or plan."
                        )
                    if (
                        isinstance(judge.get("clarity_score"), int)
                        and not isinstance(judge.get("clarity_score"), bool)
                        and judge["clarity_score"] < 3
                    ):
                        result["errors"].append(
                            "Judge: clarity_score below minimum threshold (3)."
                        )

            result["passed"] = not result["errors"]
        except ProviderError as exc:
            result["errors"].append(f"{exc.kind}: {exc.message}")
            if is_provider_unavailability(exc):
                result["status"] = "unavailable"
        except (KeyError, TypeError, ValueError) as exc:
            result["errors"].append(f"Invalid evaluation case or response: {exc}")
        if "local_chess_checks" not in result:
            result["local_chess_checks"] = run_local_chess_checks(case, context=ctx)
        if "stockfish_move_quality" not in result:
            result["stockfish_move_quality"] = evaluate_expected_move_quality(case)
        results.append(result)

    summary = {
        "run_at": datetime.now(timezone.utc).isoformat(),
        "model": PRIMARY_TEXT_MODEL,
        "judge_model": judge_model,
        "passed": sum(1 for result in results if result["passed"]),
        "failed": sum(
            1 for result in results
            if not result["passed"] and result.get("status") != "unavailable"
        ),
        "unavailable": sum(1 for result in results if result.get("status") == "unavailable"),
        "status": (
            "unavailable" if any(result.get("status") == "unavailable" for result in results)
            else "passed" if results and all(result.get("passed") for result in results)
            else "failed"
        ),
        "local_checks_executed": [
            "dataset expected-move legality",
            "generated recommendation legality",
            "recommendation membership in prepared MultiPV when available",
        ],
        "total": len(results),
        "results": results,
    }
    RESULT_PATH.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report(summary)
    print(f"Gemini eval: {summary['passed']}/{summary['total']} passed; details: {REPORT_PATH}")
    return 0 if summary["passed"] == summary["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
