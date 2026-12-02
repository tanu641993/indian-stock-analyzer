import os
import sqlite3
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from db_connection import DB_PATH, connect, uses_remote_database


class DatabaseConnectionTests(unittest.TestCase):
    def test_non_primary_database_stays_local(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "user_state.db")
            with patch.dict(
                os.environ,
                {
                    "TURSO_DATABASE_URL": "libsql://example.turso.io",
                    "TURSO_AUTH_TOKEN": "test-token",
                },
                clear=False,
            ):
                conn = connect(path)
                try:
                    self.assertIsInstance(conn, sqlite3.Connection)
                finally:
                    conn.close()

    def test_partial_turso_credentials_are_rejected(self):
        with patch.dict(
            os.environ,
            {"TURSO_DATABASE_URL": "libsql://example.turso.io"},
            clear=False,
        ):
            with self.assertRaisesRegex(RuntimeError, "Both TURSO_DATABASE_URL"):
                connect(DB_PATH)

    def test_primary_database_uses_turso_when_configured(self):
        remote_connect = lambda url, auth_token: (url, auth_token)
        fake_driver = SimpleNamespace(connect=remote_connect)
        with patch.dict(
            os.environ,
            {
                "TURSO_DATABASE_URL": "libsql://example.turso.io",
                "TURSO_AUTH_TOKEN": "test-token",
            },
            clear=True,
        ), patch.dict(sys.modules, {"turso_serverless": fake_driver}):
            self.assertTrue(uses_remote_database(DB_PATH))
            self.assertEqual(
                connect(DB_PATH),
                ("libsql://example.turso.io", "test-token"),
            )

    def test_github_actions_requires_turso_credentials(self):
        with patch.dict(
            os.environ,
            {"GITHUB_ACTIONS": "true"},
            clear=False,
        ):
            with self.assertRaisesRegex(RuntimeError, "Configure TURSO_DATABASE_URL"):
                connect(DB_PATH)


if __name__ == "__main__":
    unittest.main()
