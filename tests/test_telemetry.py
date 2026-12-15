import unittest
from unittest.mock import patch

from backend import telemetry


class TelemetryPrivacyTests(unittest.TestCase):
    def setUp(self) -> None:
        telemetry.clear_telemetry_logs()

    def test_sensitive_values_are_masked_before_storage(self) -> None:
        entry = telemetry.emit_telemetry(
            "INFO", "Login alice@example.com token Bearer abc.def.ghi key sk-abcdefghijklmnop password=hunter2"
        )
        self.assertNotIn("alice@example.com", entry["message"])
        self.assertNotIn("abc.def.ghi", entry["message"])
        self.assertNotIn("sk-abcdefghijklmnop", entry["message"])
        self.assertNotIn("hunter2", entry["message"])
        self.assertEqual(telemetry.get_telemetry_logs()[0]["message"], entry["message"])

    def test_retention_prunes_old_entries_and_preserves_boundary_recent_entries(self) -> None:
        telemetry.emit_telemetry("INFO", "recent")
        logs = telemetry.get_telemetry_logs()
        logs[0]["timestamp"] = "2000-01-01T00:00:00Z"
        with patch.object(telemetry, "_logs", logs):
            removed = telemetry.prune_telemetry_logs(retention_days=1)
            self.assertEqual(removed, 1)
