import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from datetime import date

import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from download_all_prices import StockData, history_start_date


def history(dates, closes):
    return pd.DataFrame(
        {
            "Open": closes,
            "High": closes,
            "Low": closes,
            "Close": closes,
            "Volume": [1000] * len(closes),
        },
        index=pd.DatetimeIndex(dates, name="Date"),
    )


class FakeTicker:
    def __init__(self):
        self.calls = []

    def history(self, start, end=None, auto_adjust=True):
        self.calls.append({"start": start, "end": end, "auto_adjust": auto_adjust})
        if end:
            return history(["2016-12-01"], [10])
        return history(["2026-11-25", "2026-11-30"], [105, 110])


class DownloadAllPricesTests(unittest.TestCase):
    def setUp(self):
        handle, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        with closing(sqlite3.connect(self.db_path)) as conn:
            with conn:
                conn.execute("CREATE TABLE stocks (symbol TEXT PRIMARY KEY)")
                conn.execute("INSERT INTO stocks (symbol) VALUES ('AAA')")
                conn.execute(
                    """
                    CREATE TABLE price_history (
                        symbol TEXT, date TEXT, open REAL, high REAL, low REAL,
                        close REAL, volume INTEGER
                    )
                    """
                )
                conn.executemany(
                    """
                    INSERT INTO price_history
                        (symbol, date, open, high, low, close, volume)
                    VALUES ('AAA', ?, 1, 1, 1, ?, 1)
                    """,
                    [
                        ("2020-01-02 00:00:00", 20),
                        ("2020-01-02 00:00:00+05:30", 21),
                        ("2026-11-25 00:00:00", 100),
                    ],
                )

    def tearDown(self):
        os.remove(self.db_path)

    def test_existing_rows_are_deduplicated_and_recent_window_is_upserted(self):
        ticker = FakeTicker()
        stock_data = StockData(
            db_path=self.db_path,
            ticker_factory=lambda symbol: ticker,
        )
        try:
            stock_data.update_all_stocks(today=date(2026, 12, 1))
        finally:
            stock_data.close()

        self.assertEqual(
            ticker.calls,
            [
                {
                    "start": "2016-12-01",
                    "end": "2020-01-02",
                    "auto_adjust": True,
                },
                {
                    "start": "2026-11-18",
                    "end": None,
                    "auto_adjust": True,
                },
            ],
        )
        with closing(sqlite3.connect(self.db_path)) as conn:
            rows = conn.execute(
                "SELECT date, close FROM price_history WHERE symbol = 'AAA' "
                "ORDER BY date"
            ).fetchall()
            duplicate_count = conn.execute(
                """
                SELECT COUNT(*) FROM (
                    SELECT symbol, date
                    FROM price_history
                    GROUP BY symbol, date
                    HAVING COUNT(*) > 1
                )
                """
            ).fetchone()[0]

        by_date = dict(rows)
        self.assertEqual(by_date["2020-01-02"], 21)
        self.assertEqual(by_date["2026-11-25"], 105)
        self.assertEqual(by_date["2026-11-30"], 110)
        self.assertEqual(by_date["2016-12-01"], 10)
        self.assertEqual(duplicate_count, 0)

    def test_history_window_is_ten_calendar_years(self):
        self.assertEqual(
            history_start_date(date(2026, 12, 1)),
            date(2016, 12, 1),
        )
        self.assertEqual(
            history_start_date(date(2024, 2, 29)),
            date(2014, 2, 28),
        )

    def test_upsert_splits_large_history_into_safe_batches(self):
        stock_data = StockData(db_path=self.db_path)
        try:
            dates = pd.date_range("2010-01-01", periods=501, freq="D")
            rows_saved = stock_data._save_history(
                "AAA",
                history(dates, list(range(501))),
            )
        finally:
            stock_data.close()

        with closing(sqlite3.connect(self.db_path)) as conn:
            row_count = conn.execute(
                "SELECT COUNT(*) FROM price_history WHERE date < '2020-01-01'"
            ).fetchone()[0]
        self.assertEqual(rows_saved, 501)
        self.assertEqual(row_count, 501)

    def test_symbol_history_requests_run_concurrently(self):
        with closing(sqlite3.connect(self.db_path)) as conn:
            with conn:
                conn.executemany(
                    "INSERT INTO stocks (symbol) VALUES (?)",
                    [(f"STOCK{i}",) for i in range(6)],
                )

        state = {"active": 0, "maximum": 0}
        lock = threading.Lock()

        class SlowTicker:
            def history(self, start, end=None, auto_adjust=True):
                with lock:
                    state["active"] += 1
                    state["maximum"] = max(state["maximum"], state["active"])
                try:
                    time.sleep(0.1)
                    return history(["2026-11-30"], [10])
                finally:
                    with lock:
                        state["active"] -= 1

        stock_data = StockData(
            db_path=self.db_path,
            ticker_factory=lambda _symbol: SlowTicker(),
        )
        try:
            stock_data.update_all_stocks(today=date(2026, 12, 1))
        finally:
            stock_data.close()

        self.assertGreater(state["maximum"], 1)


if __name__ == "__main__":
    unittest.main()
