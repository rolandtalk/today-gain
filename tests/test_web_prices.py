import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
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


class GeminiOcrTests(unittest.TestCase):
    def test_extract_holdings_with_gemini_calls_interactions_v1_and_derives_missing_columns(self):
        captured = {}

        def fake_poster(url, api_key, body):
            captured["url"] = url
            captured["api_key"] = api_key
            captured["body"] = body
            return {
                "id": "int_test",
                "steps": [
                    {
                        "type": "model_output",
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(
                                    {
                                        "holdings": [
                                            {
                                                "name": "華城",
                                                "ticker": "1519",
                                                "shares": 17,
                                                "price": 679,
                                                "marketValue": 11543,
                                                "costPrice": 483.35,
                                                "cost": 8217,
                                                "gain": 3285,
                                            },
                                            {
                                                # Covered/missing marketValue & gain & costPrice
                                                "name": "台達電",
                                                "ticker": "2308",
                                                "shares": 33,
                                                "price": 1080,
                                                "marketValue": None,
                                                "costPrice": None,
                                                "cost": 46881,
                                                "gain": None,
                                            },
                                            {
                                                # 5-digit ETF
                                                "name": "國泰永續高股息",
                                                "ticker": "00878",
                                                "shares": 1000,
                                                "price": 22.5,
                                                "marketValue": 22500,
                                                "costPrice": 21.0,
                                                "cost": 21000,
                                                "gain": 1500,
                                            },
                                            {
                                                # Summary row with invalid ticker should be ignored
                                                "name": "合計",
                                                "ticker": "",
                                                "shares": 1050,
                                                "price": None,
                                                "marketValue": 69683,
                                                "costPrice": None,
                                                "cost": 76098,
                                                "gain": -6415,
                                            },
                                        ]
                                    }
                                ),
                            }
                        ],
                    }
                ],
            }

        rows, model = web_server.extract_holdings_with_gemini(
            b"\xff\xd8\xfftest",
            "image/jpeg",
            api_key="test-key",
            model="gemini-helium",
            poster=fake_poster,
            fill_live_prices=False,
        )
        self.assertEqual(model, "gemini-helium")
        self.assertEqual(captured["url"], web_server.GEMINI_INTERACTIONS_URL)
        self.assertEqual(captured["api_key"], "test-key")
        self.assertFalse(captured["body"]["store"])
        self.assertEqual(captured["body"]["input"][1]["resolution"], "high")
        self.assertEqual(captured["body"]["response_format"]["mime_type"], "application/json")

        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["ticker"], "1519")
        self.assertEqual(rows[0]["gain"], 3285)
        self.assertEqual(rows[1]["ticker"], "2308")
        self.assertEqual(rows[1]["marketValue"], 35640)
        self.assertAlmostEqual(rows[1]["costPrice"], 1420.64, places=2)
        self.assertEqual(rows[1]["gain"], 35640 - 46881)
        self.assertEqual(rows[2]["ticker"], "00878")

    def test_http_ocr_endpoint_returns_503_when_unconfigured_and_200_when_configured(self):
        orig_key = os.environ.pop("GEMINI_API_KEY", None)
        orig_extractor = web_server.extract_holdings_with_gemini
        server = web_server.ThreadingHTTPServer(("127.0.0.1", 0), web_server.Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/ocr",
                data=b"\xff\xd8\xfftest",
                headers={"Content-Type": "image/jpeg"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(ctx.exception.code, 503)

            os.environ["GEMINI_API_KEY"] = "fake-key"
            web_server.extract_holdings_with_gemini = lambda data, mime: (
                [{"name": "台積電", "ticker": "2330", "shares": 57, "price": 2135, "costPrice": 1394.88, "cost": 79508, "marketValue": 121695, "gain": 41771, "returnPct": 52.54, "todayGain": 0, "todayReturnPct": 0, "gain20d": 0}],
                "gemini-helium",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                payload = json.load(resp)
            self.assertEqual(payload["engine"], "gemini")
            self.assertEqual(payload["model"], "gemini-helium")
            self.assertEqual(payload["rows"][0]["ticker"], "2330")
        finally:
            server.shutdown()
            server.server_close()
            web_server.extract_holdings_with_gemini = orig_extractor
            if orig_key is None:
                os.environ.pop("GEMINI_API_KEY", None)
            else:
                os.environ["GEMINI_API_KEY"] = orig_key


class KlineTests(unittest.TestCase):
    def test_fetch_kline_builds_ohlcv_bars_and_applies_live_market_price(self):
        def fake_getter(url, timeout=10.0):
            if "3131.TW?" in url:
                return {"chart": {"result": []}}
            return {
                "chart": {
                    "result": [
                        {
                            "meta": {
                                "regularMarketPrice": 1155.0,
                                "regularMarketTime": 1798597200,  # 2026-12-30 10:20+08:00
                            },
                            "timestamp": [1798506000, 1798592400],  # 2026-12-29, 2026-12-30
                            "indicators": {
                                "quote": [
                                    {
                                        "open": [1100.0, 1140.0],
                                        "high": [1145.0, 1150.0],
                                        "low": [1090.0, 1120.0],
                                        "close": [1130.0, 1145.0],
                                        "volume": [120000, 85000],
                                    }
                                ]
                            },
                        }
                    ]
                }
            }

        res = web_server.fetch_kline("3131", getter=fake_getter, use_cache=False)
        self.assertIsNotNone(res)
        self.assertEqual(res["symbol"], "3131.TWO")
        self.assertEqual(len(res["bars"]), 2)
        self.assertEqual(res["bars"][-1]["close"], 1155.0)
        self.assertEqual(res["bars"][-1]["high"], 1155.0)
        self.assertEqual(res["bars"][-1]["volume"], 85000)

    def test_http_kline_endpoint_validates_ticker_and_returns_bars(self):
        orig_fetch = web_server.fetch_kline
        web_server.fetch_kline = lambda ticker: {
            "ticker": ticker,
            "symbol": f"{ticker}.TW",
            "as_of": "2026-12-30",
            "quote_time": "2026-12-30T10:15:00+08:00",
            "current_price": 2145.0,
            "bars": [
                {"date": "2026-12-29", "open": 2130.0, "high": 2150.0, "low": 2120.0, "close": 2140.0, "volume": 10000},
                {"date": "2026-12-30", "open": 2135.0, "high": 2145.0, "low": 2130.0, "close": 2145.0, "volume": 8000},
            ],
        }
        server = web_server.ThreadingHTTPServer(("127.0.0.1", 0), web_server.Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/kline?ticker=bad", timeout=5)
            self.assertEqual(ctx.exception.code, 400)

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/kline?ticker=2330", timeout=5) as resp:
                data = json.load(resp)
            self.assertEqual(data["symbol"], "2330.TW")
            self.assertEqual(len(data["bars"]), 2)
        finally:
            server.shutdown()
            server.server_close()
            web_server.fetch_kline = orig_fetch


if __name__ == "__main__":
    unittest.main()
