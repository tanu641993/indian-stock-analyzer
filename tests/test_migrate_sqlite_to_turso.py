import os
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import migrate_sqlite_to_turso


class MigrateSqliteToTursoTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.source_path = os.path.join(self.temp_dir.name, "source.db")
        self.target_path = os.path.join(self.temp_dir.name, "target.db")
        source = sqlite3.connect(self.source_path)
        try:
            source.execute(
                "CREATE TABLE stocks (symbol TEXT PRIMARY KEY, company TEXT)"
            )
            source.execute(
                "CREATE TABLE price_history (symbol TEXT, date TEXT, close REAL)"
            )
            source.execute(
                "CREATE INDEX idx_price_history "
                "ON price_history(symbol, date)"
            )
            source.executemany(
                "INSERT INTO stocks VALUES (?, ?)",
                [("AAA", "Alpha"), ("BBB", "Beta")],
            )
            source.executemany(
                "INSERT INTO price_history VALUES (?, ?, ?)",
                [("AAA", "2024-01-01", 10.0), ("BBB", "2024-01-02", 20.0)],
            )
            source.commit()
        finally:
            source.close()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_migrates_tables_and_indexes_to_empty_target(self):
        def connect_target(_path):
            return sqlite3.connect(self.target_path)

        with patch.object(migrate_sqlite_to_turso, "uses_remote_database", return_value=True), patch.object(
            migrate_sqlite_to_turso, "connect", side_effect=connect_target
        ):
            migrate_sqlite_to_turso.migrate(self.source_path)

        target = sqlite3.connect(self.target_path)
        try:
            self.assertEqual(
                target.execute("SELECT COUNT(*) FROM stocks").fetchone()[0], 2
            )
            self.assertEqual(
                target.execute("SELECT COUNT(*) FROM price_history").fetchone()[0],
                2,
            )
            self.assertIsNotNone(
                target.execute(
                    """
                    SELECT name FROM sqlite_master
                    WHERE type = 'index' AND name = 'idx_price_history'
                    """
                ).fetchone()
            )
        finally:
            target.close()

    def test_refuses_to_migrate_over_existing_remote_tables(self):
        target = sqlite3.connect(self.target_path)
        try:
            target.execute("CREATE TABLE existing_data (value TEXT)")
        finally:
            target.close()

        def connect_target(_path):
            return sqlite3.connect(self.target_path)

        with patch.object(migrate_sqlite_to_turso, "uses_remote_database", return_value=True), patch.object(
            migrate_sqlite_to_turso, "connect", side_effect=connect_target
        ):
            with self.assertRaisesRegex(RuntimeError, "database is not empty"):
                migrate_sqlite_to_turso.migrate(self.source_path)


if __name__ == "__main__":
    unittest.main()
