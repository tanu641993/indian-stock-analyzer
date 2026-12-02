import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta

import pandas as pd
import yfinance as yf

from db_connection import connect


DB_PATH = os.path.join(os.path.dirname(__file__), "..", "database", "stocks.db")
HISTORY_YEARS = 10
RECENT_REFRESH_DAYS = 7
PRICE_COLUMNS = ("symbol", "date", "open", "high", "low", "close", "volume")
UNIQUE_PRICE_INDEX = "idx_price_history_symbol_date_unique"
PRICE_DOWNLOAD_WORKERS = 8


def history_start_date(today=None):
    today = today or datetime.today().date()
    try:
        return today.replace(year=today.year - HISTORY_YEARS)
    except ValueError:
        return today.replace(year=today.year - HISTORY_YEARS, day=28)


class StockData:
    def __init__(self, db_path=DB_PATH, ticker_factory=None):
        self.conn = connect(db_path)
        self.ticker_factory = ticker_factory or yf.Ticker
        self._prepare_price_history()

    def _prepare_price_history(self):
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS price_history (
                symbol TEXT,
                date TEXT,
                open REAL,
                high REAL,
                low REAL,
                close REAL,
                volume INTEGER
            )
            """
        )
        indexes = {
            row[1]: row[2]
            for row in self.conn.execute("PRAGMA index_list(price_history)")
        }
        if UNIQUE_PRICE_INDEX not in indexes:
            self.conn.execute(
                """
                UPDATE price_history
                SET date = substr(date, 1, 10)
                WHERE date IS NOT NULL AND date != substr(date, 1, 10)
                """
            )
            self.conn.execute(
                """
                DELETE FROM price_history
                WHERE rowid NOT IN (
                    SELECT MAX(rowid)
                    FROM price_history
                    WHERE symbol IS NOT NULL AND date IS NOT NULL
                    GROUP BY symbol, date
                )
                AND symbol IS NOT NULL
                AND date IS NOT NULL
                """
            )
            self.conn.execute(
                f"""
                CREATE UNIQUE INDEX {UNIQUE_PRICE_INDEX}
                ON price_history (symbol, date)
                """
            )
        self.conn.commit()

    def _save_history(self, symbol, history):
        if history.empty:
            return 0

        frame = history.copy()
        frame = frame.loc[~frame.index.duplicated(keep="last")]
        frame = frame.reset_index()
        date_column = "Date" if "Date" in frame.columns else frame.columns[0]
        frame["date"] = pd.to_datetime(
            frame[date_column], errors="coerce"
        ).dt.strftime("%Y-%m-%d")
        frame = frame.dropna(subset=["date"])
        frame["symbol"] = str(symbol)
        frame = frame.rename(
            columns={
                "Open": "open",
                "High": "high",
                "Low": "low",
                "Close": "close",
                "Volume": "volume",
            }
        )
        frame = frame.drop_duplicates(subset=["date"], keep="last")
        rows = []
        for row in frame.loc[:, list(PRICE_COLUMNS)].itertuples(
            index=False, name=None
        ):
            rows.append(
                tuple(
                    None if pd.isna(value) else (
                        value.item() if hasattr(value, "item") else value
                    )
                    for value in row
                )
            )

        insert_sql = """
            INSERT INTO price_history
                (symbol, date, open, high, low, close, volume)
            VALUES
        """
        row_values = "(?, ?, ?, ?, ?, ?, ?)"
        for start in range(0, len(rows), 500):
            batch = rows[start : start + 500]
            self.conn.execute(
                insert_sql
                + ", ".join(row_values for _ in batch)
                + """
            ON CONFLICT (symbol, date) DO UPDATE SET
                open = excluded.open,
                high = excluded.high,
                low = excluded.low,
                close = excluded.close,
                volume = excluded.volume
                """,
                tuple(value for row in batch for value in row),
            )
        self.conn.commit()
        return len(rows)

    def _fetch_history_for_symbol(
        self, symbol, first_date_str, last_date_str, target_start, today
    ):
        ticker = self.ticker_factory(f"{symbol}.NS")
        history_frames = []

        if first_date_str:
            first_date = date.fromisoformat(str(first_date_str)[:10])
            last_date = date.fromisoformat(str(last_date_str)[:10])
            if first_date > target_start:
                older = ticker.history(
                    start=target_start.isoformat(),
                    end=first_date.isoformat(),
                    auto_adjust=True,
                )
                if not older.empty:
                    history_frames.append(older)

            recent_start = max(
                target_start,
                last_date - timedelta(days=RECENT_REFRESH_DAYS),
            )
            if recent_start < today:
                recent = ticker.history(
                    start=recent_start.isoformat(),
                    auto_adjust=True,
                )
                if not recent.empty:
                    history_frames.append(recent)
        else:
            history = ticker.history(
                start=target_start.isoformat(),
                auto_adjust=True,
            )
            if not history.empty:
                history_frames.append(history)

        return pd.concat(history_frames) if history_frames else None

    def update_all_stocks(self, today=None):
        today = today or datetime.today().date()
        target_start = history_start_date(today)
        symbols = self.conn.execute(
            """
            SELECT s.symbol, MIN(p.date), MAX(p.date)
            FROM stocks AS s
            LEFT JOIN price_history AS p ON p.symbol = s.symbol
            GROUP BY s.symbol
            ORDER BY s.symbol
            """
        ).fetchall()
        failures = []
        completed = 0

        with ThreadPoolExecutor(max_workers=PRICE_DOWNLOAD_WORKERS) as executor:
            futures = {
                executor.submit(
                    self._fetch_history_for_symbol,
                    symbol,
                    first_date,
                    last_date,
                    target_start,
                    today,
                ): symbol
                for symbol, first_date, last_date in symbols
            }
            for future in as_completed(futures):
                symbol = futures[future]
                completed += 1
                try:
                    history = future.result()
                    if history is None:
                        message = f"{symbol}: provider returned no price history"
                        failures.append(message)
                        print(f"[{completed}/{len(symbols)}] {message}")
                        continue

                    saved_rows = self._save_history(symbol, history)
                    print(
                        f"[{completed}/{len(symbols)}] "
                        f"Saved or refreshed {saved_rows} rows for {symbol}"
                    )
                except Exception as exc:
                    self.conn.rollback()
                    message = f"{symbol}: {exc}"
                    failures.append(message)
                    print(f"[{completed}/{len(symbols)}] Error updating {message}")

        if failures:
            summary = (
                f"Price history update was incomplete for {len(failures)} "
                f"of {len(symbols)} symbols: {'; '.join(failures)}"
            )
            if os.environ.get("GITHUB_ACTIONS") == "true":
                print(f"::warning::{summary}")
            print(summary)

    def close(self):
        self.conn.close()


if __name__ == "__main__":
    stock_data = StockData()
    try:
        stock_data.update_all_stocks()
    finally:
        stock_data.close()
