import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import fundamentals_v2


class FundamentalFreshnessTests(unittest.TestCase):
    def test_deep_refresh_age_uses_the_deep_update_timestamp(self):
        now = pd.Timestamp("2026-11-27T00:00:00Z")
        self.assertTrue(fundamentals_v2.FundamentalEngineV2.deep_data_refresh_due(None, now))
        self.assertFalse(
            fundamentals_v2.FundamentalEngineV2.deep_data_refresh_due(
                "2026-10-29T00:00:00Z", now
            )
        )
        self.assertTrue(
            fundamentals_v2.FundamentalEngineV2.deep_data_refresh_due(
                "2026-10-28T00:00:00Z", now
            )
        )

    def test_legacy_database_records_unknown_deep_refresh_time(self):
        handle, db_path = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        try:
            with closing(sqlite3.connect(db_path)) as conn:
                with conn:
                    conn.execute(
                        """
                        CREATE TABLE fundamentals (
                            symbol TEXT PRIMARY KEY,
                            updated_at TEXT
                        )
                        """
                    )
                    conn.execute(
                        "INSERT INTO fundamentals (symbol, updated_at) VALUES (?, ?)",
                        ("AAA", "2026-11-27 12:00:00"),
                    )

            with patch.object(fundamentals_v2, "DB_PATH", db_path):
                engine = fundamentals_v2.FundamentalEngineV2()
                columns = {
                    row[1]
                    for row in engine.conn.execute(
                        "PRAGMA table_info(fundamentals)"
                    ).fetchall()
                }
                deep_updated_at = engine.conn.execute(
                    "SELECT deep_updated_at FROM fundamentals WHERE symbol = ?",
                    ("AAA",),
                ).fetchone()[0]
                engine.conn.close()

            self.assertIn("deep_updated_at", columns)
            self.assertIsNone(deep_updated_at)
        finally:
            os.remove(db_path)

    def test_update_all_batches_fresh_metrics_and_deep_refreshes(self):
        handle, db_path = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        try:
            with closing(sqlite3.connect(db_path)) as conn:
                with conn:
                    conn.execute(
                        "CREATE TABLE stocks (symbol TEXT PRIMARY KEY)"
                    )
                    conn.executemany(
                        "INSERT INTO stocks (symbol) VALUES (?)",
                        [("AAA",), ("BBB",)],
                    )

            with patch.object(fundamentals_v2, "DB_PATH", db_path):
                engine = fundamentals_v2.FundamentalEngineV2()

            try:
                engine.conn.execute(
                    """
                    INSERT INTO fundamentals (symbol, deep_updated_at)
                    VALUES (?, ?)
                    """,
                    ("AAA", pd.Timestamp.now(tz="UTC").isoformat()),
                )
                engine.conn.commit()

                class FakeTicker:
                    info = {"marketCap": 30000000, "trailingPE": 12}

                deep_data = {
                    "symbol": "BBB",
                    "company": "Beta",
                    "market_cap": 42,
                    "pe": 8,
                    "deep_updated_at": pd.Timestamp.now(tz="UTC").isoformat(),
                }
                with patch.object(
                    fundamentals_v2.yf, "Ticker", return_value=FakeTicker()
                ), patch.object(
                    engine, "get_stock_data", return_value=deep_data
                ):
                    engine.update_all()

                rows = {
                    row[0]: (row[1], row[2])
                    for row in engine.conn.execute(
                        "SELECT symbol, market_cap, pe FROM fundamentals"
                    ).fetchall()
                }
            finally:
                engine.close()

            self.assertEqual(rows["AAA"], (3, 12))
            self.assertEqual(rows["BBB"], (42, 8))
        finally:
            os.remove(db_path)


if __name__ == "__main__":
    unittest.main()
