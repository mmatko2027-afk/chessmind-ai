import unittest
from unittest.mock import Mock

from backend.ai.errors import ProviderError
from evals.run_eval import (
    RATE_LIMIT_RETRY_DELAY_SECONDS,
    call_with_rate_limit_retry,
    is_provider_unavailability,
)


class EvalRetryTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
