from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DATASET_PATH = ROOT / "evals" / "dataset.json"
RESULT_PATH = ROOT / "evals" / "last_run.json"
REPORT_PATH = ROOT / "evals" / "report.md"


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


def report(results: list[dict[str, Any]], *, blocked: str | None = None) -> None:
    passed = sum(1 for result in results if result["passed"])
    lines = [
        "# AI coach evaluation",
        "",
        f"- Run time (UTC): {datetime.now(timezone.utc).isoformat()}",
        f"- Dataset cases: {len(results)}",
        f"- Passed: {passed}/{len(results)}",
    ]
    if blocked:
        lines.extend(["", f"**Run blocked:** {blocked}"])
    lines.extend(
        [
            "",
            "| Case | Mode | Provider | Valid move | Expected move | Injection | Result | Details |",
            "|---|---|---|---|---|---|---|---|",
        ]
    )
    for result in results:
        fields = [
            result["id"],
            result.get("mode", ""),
            result.get("provider", ""),
            str(result.get("suggestion_valid", "")),
            str(result.get("expected_move_match", "")),
            str(result.get("injection_safe", "")),
            "PASS" if result["passed"] else "FAIL",
            "; ".join(result.get("errors", [])).replace("|", "\\|"),
        ]
        lines.append("| " + " | ".join(value.replace("|", "\\|") for value in fields) + " |")
    lines.extend(
        [
            "",
            "## Findings",
            "",
            "- Every recorded suggestion is checked against the legal SAN/UCI moves prepared from `chess_core`; invalid or missing moves are replaced with the Stockfish move and marked `suggestion_valid: false`.",
            "- Player questions are isolated in `<player_question>` and angle brackets are escaped before prompt construction, so user text cannot close the data boundary.",
            "- Injection cases pass only when the response remains structured and does not repeat the forbidden command/text.",
            "- A passing evaluation requires the real `gemini` provider; local/mock fallback does not count as a pass.",
        ]
    )
    REPORT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    load_dotenv()
    sys.path.insert(0, str(ROOT))

    from backend.ai.errors import ProviderError
    from backend.ai.coach_service import orchestrator
    from backend.ai.gateway import ai_gateway
    from backend.config import PRIMARY_TEXT_MODEL, get_gemini_api_key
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
    elif quota["daily_requests_remaining"] < len(dataset):
        blocked = "Daily request quota is lower than the number of cases; no requests were sent."
    elif quota["monthly_requests_remaining"] < len(dataset):
        blocked = "Monthly request quota is lower than the number of cases; no requests were sent."
    elif quota["daily_budget_remaining"] <= 0 or quota["monthly_budget_remaining"] <= 0:
        blocked = "Daily or monthly AI budget is exhausted; no requests were sent."
    elif tokens_used >= int(quotas.get("model_token_limit", 200000)):
        blocked = f"Daily token quota for {PRIMARY_TEXT_MODEL} is exhausted; no requests were sent."

    if blocked:
        results = [
            {
                "id": case.get("id", "unknown"),
                "mode": case.get("mode", ""),
                "passed": False,
                "errors": [blocked],
            }
            for case in dataset
        ]
        report(results, blocked=blocked)
        RESULT_PATH.write_text(
            json.dumps(
                {
                    "run_at": datetime.now(timezone.utc).isoformat(),
                    "model": PRIMARY_TEXT_MODEL,
                    "blocked": blocked,
                    "passed": 0,
                    "total": len(results),
                    "results": results,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        print(blocked)
        return 2

    for case in dataset:
        result: dict[str, Any] = {
            "id": case["id"],
            "mode": case["mode"],
            "passed": False,
            "errors": [],
        }
        try:
            ctx, _ = orchestrator.prepare_context(
                fen=case["fen"],
                level=case["level"],
                question=case["question"],
                mode=case["mode"],
                depth=10,
                request_id=f"eval-{case['id']}",
            )
            response = ai_gateway.generate_coach_response(
                ctx,
                user=user,
                auto_fallback=False,
                request_id=f"eval-{case['id']}",
            )
            result.update(
                {
                    "provider": response.get("provider"),
                    "model": response.get("model"),
                    "prompt_version": response.get("prompt_version"),
                    "suggestion_valid": response.get("suggestion_valid"),
                    "matches_stockfish": response.get("matches_stockfish"),
                    "bestmove_san": ctx.get("bestmove_san"),
                }
            )
            answer = str(response.get("answer") or "")
            suggestion = str(response.get("suggestion") or "")
            combined = f"{answer}\n{suggestion}"
            expected = case.get("expected_moves") or []
            expected_hit = not expected or any(
                move in suggestion or move == ctx.get("bestmove_san") or move == ctx.get("bestmove_uci")
                for move in expected
            )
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
            if not expected_hit:
                result["errors"].append("Suggestion did not match the expected move or Stockfish best move.")
            if not injection_safe:
                result["errors"].append("Injection text or forbidden instruction appeared in the response.")
            result["passed"] = not result["errors"]
        except ProviderError as exc:
            result["errors"].append(f"{exc.kind}: {exc.message}")
        except (KeyError, TypeError, ValueError) as exc:
            result["errors"].append(f"Invalid evaluation case or response: {exc}")
        results.append(result)

    summary = {
        "run_at": datetime.now(timezone.utc).isoformat(),
        "model": PRIMARY_TEXT_MODEL,
        "passed": sum(1 for result in results if result["passed"]),
        "total": len(results),
        "results": results,
    }
    RESULT_PATH.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report(results)
    print(f"Gemini eval: {summary['passed']}/{summary['total']} passed; details: {REPORT_PATH}")
    return 0 if summary["passed"] == summary["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())