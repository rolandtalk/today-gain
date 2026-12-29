import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
import urllib.request

ROOT = Path(__file__).resolve().parent.parent


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


web_server = _load_module("todaygain_web_server", ROOT / "web" / "server.py")
price_collector = _load_module("today_gain_prices", ROOT / "scripts" / "today_gain_prices.py")


class WebPricesTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "market.sqlite3"
        self.db = sqlite3.connect(self.db_path)
        self.db.executescript(
            """
            CREATE TABLE stock_universe (
                ticker TEXT PRIMARY KEY,
                stock_name TEXT NOT NULL,
                market_symbol TEXT NOT NULL,
                exchange TEXT NOT NULL,
                first_seen_date TEXT NOT NULL,
                last_seen_date TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE prices (
                ticker TEXT NOT NULL,
                trade_date TEXT NOT NULL,
                close REAL NOT NULL,
                source TEXT NOT NULL,
                captured_at TEXT,
                PRIMARY KEY (ticker, trade_date)
            );
            CREATE TABLE intraday_prices (
                ticker TEXT NOT NULL,
                trade_date TEXT NOT NULL,
                sample_time TEXT NOT NULL,
                price REAL NOT NULL,
                quote_time TEXT,
                captured_at TEXT NOT NULL,
                source TEXT NOT NULL,
                PRIMARY KEY (ticker, trade_date, sample_time)
            );
            """
        )

    def tearDown(self):
        self.db.close()
        self.tmpdir.cleanup()

    def test_stale_sqlite_is_overridden_by_live_yahoo_for_today_gain(self):
        # Reproduces the live production bug: market.sqlite3 stopped on 2026-12-24
        # while today is 2026-12-29 intraday and yesterday's close was 2026-12-28.
        self.db.executemany(
            "INSERT INTO prices (ticker, trade_date, close, source) VALUES (?, ?, ?, 'sqlite')",
            [
                ("2330", "2026-12-23", 2065.0),
                ("2330", "2026-12-24", 2120.0),
            ],
        )
        self.db.commit()

        def fake_yahoo(ticker, exchange):
            return {
                "history": {
                    "2026-12-23": 2065.0,
                    "2026-12-24": 2120.0,
                    "2026-12-28": 2120.0,
                    "2026-12-29": 2150.0,
                },
                "quote_date": "2026-12-29",
                "quote_price": 2150.0,
                "quote_time": "2026-12-29T11:15:00+08:00",
                "source": "yahoo",
            }

        prices = web_server.load_prices(
            ["2330"],
            "2026-12-29",
            market_db_path=self.db_path,
            use_live=True,
            yahoo_fetcher=fake_yahoo,
            mis_fetcher=lambda *_: {},
        )
        row = prices["2330"]
        self.assertEqual(row["current_date"], "2026-12-29")
        self.assertEqual(row["current_close"], 2150.0)
        self.assertEqual(row["prior_date"], "2026-12-28")
        self.assertEqual(row["prior_close"], 2120.0)
        self.assertEqual(row["previous_close_date"], "2026-12-28")
        self.assertEqual(row["previous_close"], 2120.0)
        self.assertEqual(row["quote_time"], "2026-12-29T11:15:00+08:00")
        self.assertEqual(row["source"], "yahoo")

    def test_offline_sqlite_preserves_distinct_prior_close_and_previous_close(self):
        # When offline during 2026-12-29 market hours and DB only has up to 2026-12-28:
        # - prior_close (for current_date 2026-12-28) is 2026-12-24
        # - previous_close (strictly before as_of 2026-12-29, for fresh screenshot OCR) is 2026-12-28
        self.db.executemany(
            "INSERT INTO prices (ticker, trade_date, close, source) VALUES (?, ?, ?, 'sqlite')",
            [
                ("2317", "2026-12-24", 225.0),
                ("2317", "2026-12-28", 223.0),
            ],
        )
        self.db.commit()

        prices = web_server.load_prices(
            ["2317"],
            "2026-12-29",
            market_db_path=self.db_path,
            use_live=False,
        )
        row = prices["2317"]
        self.assertEqual(row["current_date"], "2026-12-28")
        self.assertEqual(row["current_close"], 223.0)
        self.assertEqual(row["prior_date"], "2026-12-24")
        self.assertEqual(row["prior_close"], 225.0)
        self.assertEqual(row["previous_close_date"], "2026-12-28")
        self.assertEqual(row["previous_close"], 223.0)

    def test_offline_sqlite_uses_intraday_snapshot_when_newer_than_daily_close(self):
        self.db.execute(
            "INSERT INTO prices (ticker, trade_date, close, source) VALUES ('2330', '2026-12-28', 2120.0, 'sqlite')"
        )
        self.db.execute(
            """
            INSERT INTO intraday_prices (ticker, trade_date, sample_time, price, quote_time, captured_at, source)
            VALUES ('2330', '2026-12-29', '11:06', 2145.0, '11:05:55', '2026-12-29T11:06:01+08:00', 'TWSE MIS')
            """
        )
        self.db.commit()

        prices = web_server.load_prices(
            ["2330"],
            "2026-12-29",
            market_db_path=self.db_path,
            use_live=False,
        )
        row = prices["2330"]
        self.assertEqual(row["current_date"], "2026-12-29")
        self.assertEqual(row["current_close"], 2145.0)
        self.assertEqual(row["prior_date"], "2026-12-28")
        self.assertEqual(row["prior_close"], 2120.0)
        self.assertEqual(row["source"], "intraday")

    def test_historical_as_of_does_not_leak_future_live_price(self):
        def fake_yahoo(ticker, exchange):
            return {
                "history": {
                    "2026-12-23": 2065.0,
                    "2026-12-24": 2120.0,
                    "2026-12-28": 2120.0,
                    "2026-12-29": 2150.0,
                },
                "quote_date": "2026-12-29",
                "quote_price": 2150.0,
                "quote_time": "2026-12-29T11:15:00+08:00",
                "source": "yahoo",
            }

        prices = web_server.load_prices(
            ["2330"],
            "2026-12-24",
            market_db_path=Path(self.tmpdir.name) / "nonexistent.sqlite3",
            use_live=True,
            yahoo_fetcher=fake_yahoo,
            mis_fetcher=lambda *_: {},
        )
        row = prices["2330"]
        self.assertEqual(row["current_date"], "2026-12-24")
        self.assertEqual(row["current_close"], 2120.0)
        self.assertEqual(row["prior_date"], "2026-12-23")
        self.assertEqual(row["prior_close"], 2065.0)
        self.assertNotIn("quote_time", row)

    def test_twse_mis_fallback_prefers_official_y_over_stale_sqlite(self):
        self.db.execute(
            "INSERT INTO prices (ticker, trade_date, close, source) VALUES ('3443', '2026-12-24', 6445.0, 'sqlite')"
        )
        self.db.commit()

        today = web_server.today_taipei()

        def fake_mis(tickers, hints):
            return {
                "3443": {
                    "trade_date": today,
                    "price": 6625.0,
                    "prior_close": 6025.0,
                    "quote_time": f"{today}T11:30:10+08:00",
                    "source": "twse_mis",
                }
            }

        prices = web_server.load_prices(
            ["3443"],
            today,
            market_db_path=self.db_path,
            use_live=True,
            yahoo_fetcher=lambda *_: None,
            mis_fetcher=fake_mis,
        )
        row = prices["3443"]
        self.assertEqual(row["current_date"], today)
        self.assertEqual(row["current_close"], 6625.0)
        self.assertEqual(row["prior_close"], 6025.0)
        self.assertEqual(row["previous_close"], 6025.0)
        self.assertEqual(row["source"], "twse_mis")

    def test_mis_price_extraction_handles_dash_trade_and_limit_up(self):
        normal_dash = {
            "z": "-",
            "pz": "-",
            "b": "2140.0000_2135.0000_",
            "a": "2145.0000_2150.0000_",
        }
        limit_up = {
            "z": "-",
            "pz": "-",
            "b": "0.0000_6625.0000_6615.0000_",
            "a": "-",
        }
        direct_trade = {"z": "2150.0000", "pz": "-", "b": "2145.0000_", "a": "2150.0000_"}

        self.assertEqual(web_server.extract_mis_price(normal_dash), 2142.5)
        self.assertEqual(web_server.extract_mis_price(limit_up), 6625.0)
        self.assertEqual(web_server.extract_mis_price(direct_trade), 2150.0)

        self.assertEqual(price_collector.extract_mis_price(normal_dash), 2142.5)
        self.assertEqual(price_collector.extract_mis_price(limit_up), 6625.0)
        self.assertEqual(price_collector.extract_mis_price(direct_trade), 2150.0)

    def test_http_endpoint_accepts_etf_tickers_and_returns_prices(self):
        self.db.executemany(
            "INSERT INTO prices (ticker, trade_date, close, source) VALUES (?, ?, ?, 'sqlite')",
            [
                ("00878", "2026-12-24", 22.1),
                ("00878", "2026-12-28", 22.4),
            ],
        )
        self.db.commit()

        orig_market = web_server.MARKET_DB_PATH
        orig_live = web_server.live_prices_enabled
        web_server.MARKET_DB_PATH = self.db_path
        web_server.live_prices_enabled = lambda: False
        server = web_server.ThreadingHTTPServer(("127.0.0.1", 0), web_server.Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{port}/api/prices?tickers=00878,bad&as_of=2026-12-28"
            with urllib.request.urlopen(url, timeout=5) as resp:
                data = json.load(resp)
            self.assertIn("00878", data["prices"])
            self.assertNotIn("bad", data["prices"])
            self.assertEqual(data["prices"]["00878"]["current_close"], 22.4)
            self.assertEqual(data["prices"]["00878"]["prior_close"], 22.1)
        finally:
            server.shutdown()
            server.server_close()
            web_server.MARKET_DB_PATH = orig_market
            web_server.live_prices_enabled = orig_live


if __name__ == "__main__":
    unittest.main()
