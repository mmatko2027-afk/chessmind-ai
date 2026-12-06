from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.database import Database


class UserRepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test.db"
        self.db_path_patch = patch("backend.db.schema.DB_PATH", self.db_path)
        self.db_path_patch.start()
        self.database = Database()

    def tearDown(self) -> None:
        self.database._conn.close()
        self.db_path_patch.stop()
        self.temp_dir.cleanup()

    def test_registration_creates_user_and_public_profile(self) -> None:
        created = self.database.upsert_user(
            username="Test Player",
            email="player@example.test",
            role="player",
            auth_provider="local",
            email_verified=False,
            password_hash="test-hash",
        )

        self.assertEqual(created["email"], "player@example.test")
        self.assertEqual(created["daily_challenge"]["target"], 3)
        self.assertEqual(
            self.database.to_public_user(created)["recommended_level"],
            "intermediate",
        )

    def test_login_can_load_existing_user(self) -> None:
        self.database.upsert_user(
            username="Test Player",
            email="player@example.test",
            role="player",
            auth_provider="local",
            email_verified=False,
            password_hash="test-hash",
        )

        found = self.database.find_user_by_email("PLAYER@example.test")

        self.assertIsNotNone(found)
        self.assertEqual(found["username"], "Test Player")
