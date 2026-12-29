#!/usr/bin/env python3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from urllib.parse import parse_qs, unquote, urlencode, urlparse
import urllib.request
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
PUBLIC_DIR = Path(os.environ.get("TODAYGAIN_PUBLIC_DIR", ROOT / "public"))
DB_PATH = Path(os.environ.get("TODAYGAIN_DB", ROOT / "data" / "todaygain.sqlite3"))
MARKET_DB_PATH = Path(os.environ.get("TODAYGAIN_MARKET_DB", ROOT / "data" / "market.sqlite3"))
MAX_UPLOAD = 20 * 1024 * 1024
TAIPEI = ZoneInfo("Asia/Taipei")
TICKER_RE = re.compile(r"^[0-9]{4,6}[A-Z]?$")
LIVE_CACHE_TTL_SECONDS = 60
YAHOO_HOSTS = ("query1.finance.yahoo.com", "query2.finance.yahoo.com")
TWSE_MIS_URL = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp"
USER_AGENT = "Mozilla/5.0 (compatible; TodayGain/1.0)"

_CACHE_LOCK = threading.Lock()
_LIVE_CACHE: dict[str, tuple[float, dict]] = {}
_SUFFIX_CACHE: dict[str, str] = {}


def today_taipei() -> str:
    return datetime.now(TAIPEI).date().isoformat()


def live_prices_enabled() -> bool:
    return os.environ.get("TODAYGAIN_LIVE_PRICES", "1").strip().lower() not in {"0", "false", "no", "off"}


def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=30)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    db.execute("""CREATE TABLE IF NOT EXISTS uploaded_images (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        original_name TEXT NOT NULL,
        mime_type TEXT NOT NULL,
        byte_size INTEGER NOT NULL,
        sha256 TEXT NOT NULL,
        image_data BLOB NOT NULL
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS uploaded_images_created_at ON uploaded_images(created_at)")
    return db


def _parse_positive_float(value) -> float | None:
    if value in (None, "", "-"):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _first_positive_book_price(raw: str | None) -> float | None:
    if not raw or raw == "-":
        return None
    for part in str(raw).split("_"):
        price = _parse_positive_float(part)
        if price is not None:
            return price
    return None


def extract_mis_price(item: dict) -> float | None:
    for field in ("z", "pz"):
        price = _parse_positive_float(item.get(field))
        if price is not None:
            return price
    bid = _first_positive_book_price(item.get("b"))
    ask = _first_positive_book_price(item.get("a"))
    if bid is not None and ask is not None:
        return round((bid + ask) / 2, 4)
    return bid if bid is not None else ask


def _http_get_json(url: str, timeout: float = 8.0) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def fetch_yahoo_ticker(ticker: str, preferred_exchange: str | None = None) -> dict | None:
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _LIVE_CACHE.get(ticker)
        if cached and now - cached[0] < LIVE_CACHE_TTL_SECONDS:
            return cached[1]
        remembered = _SUFFIX_CACHE.get(ticker)

    if remembered:
        suffixes = [remembered, ".TWO" if remembered == ".TW" else ".TW"]
    elif preferred_exchange == "otc":
        suffixes = [".TWO", ".TW"]
    else:
        suffixes = [".TW", ".TWO"]

    for suffix in suffixes:
        for host in YAHOO_HOSTS:
            url = f"https://{host}/v8/finance/chart/{ticker}{suffix}?range=3mo&interval=1d"
            try:
                data = _http_get_json(url, timeout=8.0)
            except Exception:
                continue
            results = (data.get("chart") or {}).get("result") or []
            if not results:
                break
            item = results[0]
            meta = item.get("meta") or {}
            market_price = _parse_positive_float(meta.get("regularMarketPrice"))
            timestamps = item.get("timestamp") or []
            quote = ((item.get("indicators") or {}).get("quote") or [{}])[0]
            closes = quote.get("close") or []
            history: dict[str, float] = {}
            for ts, close in zip(timestamps, closes):
                price = _parse_positive_float(close)
                if price is None:
                    continue
                trade_date = datetime.fromtimestamp(int(ts), TAIPEI).date().isoformat()
                history[trade_date] = round(price, 4)

            quote_date = None
            quote_time = None
            market_ts = meta.get("regularMarketTime")
            if market_ts:
                market_dt = datetime.fromtimestamp(int(market_ts), TAIPEI)
                quote_date = market_dt.date().isoformat()
                quote_time = market_dt.isoformat(timespec="seconds")
            if market_price is not None and quote_date:
                history[quote_date] = round(market_price, 4)

            if not history:
                break

            result = {
                "history": history,
                "quote_date": quote_date,
                "quote_price": round(market_price, 4) if market_price is not None else None,
                "quote_time": quote_time,
                "source": "yahoo",
            }
            with _CACHE_LOCK:
                _LIVE_CACHE[ticker] = (time.monotonic(), result)
                _SUFFIX_CACHE[ticker] = suffix
            return result
    return None


def fetch_twse_mis_quotes(tickers: list[str], exchange_hints: dict[str, str]) -> dict[str, dict]:
    if not tickers:
        return {}
    channels = []
    for ticker in tickers:
        hint = exchange_hints.get(ticker)
        if hint in ("tse", "otc"):
            channels.append(f"{hint}_{ticker}.tw")
        else:
            channels.append(f"tse_{ticker}.tw")
            channels.append(f"otc_{ticker}.tw")
    url = f"{TWSE_MIS_URL}?{urlencode({'ex_ch': '|'.join(channels), 'json': '1', 'delay': '0'})}"
    try:
        payload = _http_get_json(url, timeout=10.0)
    except Exception:
        return {}
    if payload.get("rtcode") != "0000":
        return {}

    quotes: dict[str, dict] = {}
    for item in payload.get("msgArray", []):
        ticker = str(item.get("c") or "").strip().upper()
        if not ticker or ticker not in tickers:
            continue
        price = extract_mis_price(item)
        prior_close = _parse_positive_float(item.get("y"))
        raw_date = str(item.get("d") or "").strip()
        if len(raw_date) != 8 or not raw_date.isdigit():
            continue
        trade_date = f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:8]}"
        if price is None and prior_close is None:
            continue
        raw_time = str(item.get("t") or "").strip()
        quote_time = f"{trade_date}T{raw_time}+08:00" if re.fullmatch(r"\d{2}:\d{2}:\d{2}", raw_time) else None
        quotes[ticker] = {
            "trade_date": trade_date,
            "price": price,
            "prior_close": prior_close,
            "quote_time": quote_time,
            "source": "twse_mis",
        }
    return quotes


def _read_sqlite_market_data(
    db_path: Path, tickers: list[str], as_of: str
) -> tuple[dict[str, dict[str, float]], dict[str, dict], dict[str, str]]:
    daily: dict[str, dict[str, float]] = {}
    intraday: dict[str, dict] = {}
    exchanges: dict[str, str] = {}
    if not tickers or not db_path.exists():
        return daily, intraday, exchanges

    placeholders = ",".join("?" for _ in tickers)
    market = sqlite3.connect(db_path)
    try:
        tables = {
            row[0]
            for row in market.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "prices" in tables:
            rows = market.execute(
                f"SELECT ticker, trade_date, close FROM prices WHERE ticker IN ({placeholders}) AND trade_date <= ? ORDER BY ticker, trade_date DESC",
                (*tickers, as_of),
            ).fetchall()
            for ticker, trade_date, close in rows:
                price = _parse_positive_float(close)
                if price is not None:
                    daily.setdefault(ticker, {})[trade_date] = price

        if "intraday_prices" in tables:
            rows = market.execute(
                f"""
                SELECT ticker, trade_date, sample_time, price, quote_time
                FROM intraday_prices
                WHERE ticker IN ({placeholders}) AND trade_date <= ?
                ORDER BY ticker, trade_date DESC, sample_time DESC
                """,
                (*tickers, as_of),
            ).fetchall()
            for ticker, trade_date, sample_time, price, quote_time in rows:
                if ticker in intraday:
                    continue
                parsed_price = _parse_positive_float(price)
                if parsed_price is None:
                    continue
                ts = None
                if quote_time and re.fullmatch(r"\d{2}:\d{2}:\d{2}", str(quote_time)):
                    ts = f"{trade_date}T{quote_time}+08:00"
                elif sample_time and re.fullmatch(r"\d{2}:\d{2}", str(sample_time)):
                    ts = f"{trade_date}T{sample_time}:00+08:00"
                intraday[ticker] = {
                    "trade_date": trade_date,
                    "price": parsed_price,
                    "quote_time": ts,
                    "source": "intraday",
                }

        if "stock_universe" in tables:
            rows = market.execute(
                f"SELECT ticker, exchange FROM stock_universe WHERE ticker IN ({placeholders})",
                tuple(tickers),
            ).fetchall()
            for ticker, exchange in rows:
                if exchange in ("tse", "otc"):
                    exchanges[ticker] = exchange
    finally:
        market.close()
    return daily, intraday, exchanges


def load_prices(
    tickers: list[str],
    as_of: str,
    *,
    market_db_path: Path | None = None,
    use_live: bool | None = None,
    yahoo_fetcher=fetch_yahoo_ticker,
    mis_fetcher=fetch_twse_mis_quotes,
) -> dict[str, dict]:
    if not tickers:
        return {}

    db_path = MARKET_DB_PATH if market_db_path is None else market_db_path
    daily_by_ticker, intraday_by_ticker, exchange_hints = _read_sqlite_market_data(
        db_path, tickers, as_of
    )

    live_results: dict[str, dict | None] = {}
    mis_results: dict[str, dict] = {}
    enable_live = live_prices_enabled() if use_live is None else use_live

    if enable_live:
        workers = min(8, len(tickers))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                ticker: pool.submit(yahoo_fetcher, ticker, exchange_hints.get(ticker))
                for ticker in tickers
            }
            for ticker, fut in futures.items():
                try:
                    live_results[ticker] = fut.result()
                except Exception:
                    live_results[ticker] = None

        missing_live = [ticker for ticker in tickers if not live_results.get(ticker)]
        if missing_live and as_of >= today_taipei():
            try:
                mis_results = mis_fetcher(missing_live, exchange_hints)
            except Exception:
                mis_results = {}

    payload: dict[str, dict] = {}
    for ticker in tickers:
        merged: dict[str, float] = dict(daily_by_ticker.get(ticker, {}))
        quote_time: str | None = None
        source = "sqlite"

        live = live_results.get(ticker)
        if live:
            for trade_date, close in live.get("history", {}).items():
                if trade_date <= as_of:
                    merged[trade_date] = close
            q_date = live.get("quote_date")
            q_price = live.get("quote_price")
            if q_date and q_date <= as_of and q_price is not None:
                merged[q_date] = q_price
                quote_time = live.get("quote_time")
                source = live.get("source", "yahoo")
            elif merged:
                source = live.get("source", "yahoo")

        mis = mis_results.get(ticker)
        mis_prior_close = None
        if mis and mis["trade_date"] <= as_of:
            if mis.get("price") is not None:
                merged[mis["trade_date"]] = mis["price"]
                quote_time = mis.get("quote_time")
                source = mis.get("source", "twse_mis")
            mis_prior_close = mis.get("prior_close")

        snap = intraday_by_ticker.get(ticker)
        if snap and snap["trade_date"] <= as_of:
            latest_existing = max(merged) if merged else ""
            if snap["trade_date"] > latest_existing or (
                snap["trade_date"] == latest_existing and source == "sqlite"
            ):
                merged[snap["trade_date"]] = snap["price"]
                quote_time = snap.get("quote_time")
                source = "intraday"

        ordered = sorted(((d, p) for d, p in merged.items() if d <= as_of), reverse=True)
        if not ordered:
            continue

        current_date, current_close = ordered[0]
        prior_list = [(d, p) for d, p in ordered if d < current_date]
        before_as_of = [(d, p) for d, p in ordered if d < as_of]

        entry: dict = {
            "current_date": current_date,
            "current_close": current_close,
            "source": source,
        }
        if quote_time:
            entry["quote_time"] = quote_time

        if source == "twse_mis" and mis_prior_close is not None:
            entry["prior_close"] = mis_prior_close
            if prior_list and abs(prior_list[0][1] - mis_prior_close) < 1e-6:
                entry["prior_date"] = prior_list[0][0]
        elif prior_list:
            entry["prior_date"] = prior_list[0][0]
            entry["prior_close"] = prior_list[0][1]
        elif mis_prior_close is not None:
            entry["prior_close"] = mis_prior_close

        if source == "twse_mis" and mis and mis["trade_date"] == as_of and mis_prior_close is not None:
            entry["previous_close"] = mis_prior_close
            if before_as_of and abs(before_as_of[0][1] - mis_prior_close) < 1e-6:
                entry["previous_close_date"] = before_as_of[0][0]
        elif before_as_of:
            entry["previous_close_date"] = before_as_of[0][0]
            entry["previous_close"] = before_as_of[0][1]
        elif mis_prior_close is not None:
            entry["previous_close"] = mis_prior_close

        if len(prior_list) > 20:
            entry["baseline_date"] = prior_list[20][0]
            entry["baseline_close"] = prior_list[20][1]
        elif len(before_as_of) > 20:
            entry["baseline_date"] = before_as_of[20][0]
            entry["baseline_close"] = before_as_of[20][1]

        payload[ticker] = entry

    return payload


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(PUBLIC_DIR), **kwargs)

    def send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path != "/api/uploads":
            return self.send_json(404, {"error": "not_found"})
        mime = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if not mime.startswith("image/"):
            return self.send_json(415, {"error": "image_required"})
        if length < 1 or length > MAX_UPLOAD:
            return self.send_json(413, {"error": "invalid_size", "max_bytes": MAX_UPLOAD})
        data = self.rfile.read(length)
        if len(data) != length:
            return self.send_json(400, {"error": "incomplete_upload"})
        name = Path(unquote(self.headers.get("X-Filename", "portfolio-image"))).name[:255]
        digest = hashlib.sha256(data).hexdigest()
        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with connect() as db:
            cur = db.execute(
                "INSERT INTO uploaded_images(created_at, original_name, mime_type, byte_size, sha256, image_data) VALUES(?,?,?,?,?,?)",
                (created_at, name, mime, length, digest, sqlite3.Binary(data)),
            )
            upload_id = cur.lastrowid
        self.send_json(201, {"id": upload_id, "created_at": created_at, "sha256": digest})

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            with connect() as db:
                count = db.execute("SELECT COUNT(*) FROM uploaded_images").fetchone()[0]
            return self.send_json(200, {"ok": True, "stored_images": count})
        if parsed.path == "/api/prices":
            query = parse_qs(parsed.query)
            raw_tickers = query.get("tickers", [""])[0].split(",")
            tickers = list(
                dict.fromkeys(
                    t.strip().upper()
                    for t in raw_tickers
                    if TICKER_RE.fullmatch(t.strip().upper())
                )
            )[:100]
            as_of = query.get("as_of", [today_taipei()])[0].strip() or today_taipei()
            prices = load_prices(tickers, as_of)
            return self.send_json(200, {"as_of": as_of, "prices": prices})
        return super().do_GET()


if __name__ == "__main__":
    with connect():
        pass
    ThreadingHTTPServer(("127.0.0.1", 18796), Handler).serve_forever()
