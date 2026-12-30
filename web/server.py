#!/usr/bin/env python3
import base64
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
import urllib.error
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
GEMINI_INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1/interactions"
DEFAULT_GEMINI_MODEL = "gemini-helium"
KNOWN_NAMES = {
    "1519": "華城", "1802": "台玻", "2049": "上銀", "2308": "台達電",
    "2317": "鴻海", "2330": "台積電", "2379": "瑞昱", "2395": "研華",
    "2454": "聯發科", "2882": "國泰金", "3008": "大立光", "3131": "弘塑",
    "3443": "創意", "6139": "亞翔", "6190": "萬泰科", "6290": "良維",
    "6446": "藥華藥", "8054": "安國",
}
GEMINI_OCR_SCHEMA = {
    "type": "object",
    "properties": {
        "holdings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Traditional Chinese stock/ETF name as shown"},
                    "ticker": {"type": "string", "description": "4-6 char Taiwan stock/ETF code, e.g. 2330, 00878, 00679B"},
                    "shares": {"type": ["number", "null"], "description": "Exact share count (股數/庫存股數)"},
                    "price": {"type": ["number", "null"], "description": "Current market price (市價/現價), null if not visible"},
                    "marketValue": {"type": ["number", "null"], "description": "Market value in TWD (市值), null if not visible"},
                    "costPrice": {"type": ["number", "null"], "description": "Average cost price per share (成本價/均價), null if not visible"},
                    "cost": {"type": ["number", "null"], "description": "Total cost in TWD (成本), null if not visible"},
                    "gain": {"type": ["number", "null"], "description": "Unrealized PnL in TWD (預估損益/未實現損益), signed number (red is positive, green is negative in Taiwan), null if not visible"},
                },
                "required": ["name", "ticker", "shares", "price", "marketValue", "costPrice", "cost", "gain"],
            },
        }
    },
    "required": ["holdings"],
}
GEMINI_OCR_PROMPT = (
    "You are a precise Taiwan stock brokerage portfolio OCR extractor. "
    "Read the uploaded brokerage holdings / inventory PnL screenshot carefully, regardless of image size, zoom, orientation, or which columns are visible.\n"
    "Rules:\n"
    "1. Extract EVERY visible Taiwan stock or ETF holding row in top-to-bottom order. Do NOT invent rows and do NOT include header, total, summary, or footer rows.\n"
    "2. `ticker` must be the exact 4-6 character Taiwan stock/ETF code (digits plus optional trailing letter like 00679B).\n"
    "3. `shares` must be the exact share count from the 股數 / 庫存 column (strip commas).\n"
    "4. `price` = 市價/現價, `marketValue` = 市值, `costPrice` = 成本價/均價, `cost` = 成本, `gain` = 預估損益/未實現損益.\n"
    "5. Preserve exact signs on `gain` (in Taiwan brokerage UIs, red/+ is positive and green/- is negative). Strip commas and currency symbols.\n"
    "6. If any column is cut off, covered, or absent in this screenshot, set that field to null instead of guessing.\n"
    "Return JSON matching the required schema only."
)

_CACHE_LOCK = threading.Lock()
_LIVE_CACHE: dict[str, tuple[float, dict]] = {}
_KLINE_CACHE: dict[str, tuple[float, dict]] = {}
_SUFFIX_CACHE: dict[str, str] = {}


def today_taipei() -> str:
    return datetime.now(TAIPEI).date().isoformat()


def live_prices_enabled() -> bool:
    return os.environ.get("TODAYGAIN_LIVE_PRICES", "1").strip().lower() not in {"0", "false", "no", "off"}


def gemini_api_key() -> str:
    return os.environ.get("GEMINI_API_KEY", "").strip()


def gemini_model() -> str:
    return os.environ.get("TODAYGAIN_GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL


def gemini_interactions_url() -> str:
    return os.environ.get("TODAYGAIN_GEMINI_URL", GEMINI_INTERACTIONS_URL).strip() or GEMINI_INTERACTIONS_URL


def _parse_optional_number(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("−", "-").replace("NT$", "").replace("$", "")
    if not text or text in {"-", "--", "N/A", "null"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _extract_interaction_text(payload: dict) -> str:
    if isinstance(payload.get("output_text"), str) and payload["output_text"].strip():
        return payload["output_text"].strip()
    texts: list[str] = []
    for step in payload.get("steps") or []:
        if step.get("type") != "model_output":
            continue
        for item in step.get("content") or []:
            if item.get("type") == "text" and isinstance(item.get("text"), str):
                texts.append(item["text"])
    if texts:
        return "".join(texts).strip()
    for out in payload.get("outputs") or []:
        if out.get("type") == "text" and isinstance(out.get("text"), str):
            texts.append(out["text"])
    return "".join(texts).strip()


def _strip_json_fences(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def normalize_gemini_holdings(raw_holdings: list[dict], *, fill_live_prices: bool = True) -> list[dict]:
    normalized: list[dict] = []
    for item in raw_holdings:
        if not isinstance(item, dict):
            continue
        raw_ticker = str(item.get("ticker") or "").strip().upper()
        match = re.search(r"[0-9]{4,6}[A-Z]?", raw_ticker)
        ticker = match.group(0) if match else ""
        if not ticker or not TICKER_RE.fullmatch(ticker):
            continue

        shares = _parse_optional_number(item.get("shares"))
        price = _parse_optional_number(item.get("price"))
        market_value = _parse_optional_number(item.get("marketValue"))
        cost_price = _parse_optional_number(item.get("costPrice"))
        cost = _parse_optional_number(item.get("cost"))
        gain = _parse_optional_number(item.get("gain"))

        if (shares is None or shares <= 0) and market_value and price and price > 0:
            shares = round(market_value / price)
        if (shares is None or shares <= 0) and cost and cost_price and cost_price > 0:
            shares = round(cost / cost_price)
        if shares is None or shares <= 0:
            continue

        if (price is None or price <= 0) and market_value and market_value > 0:
            price = round(market_value / shares, 2)
        if (cost_price is None or cost_price <= 0) and cost and cost > 0:
            cost_price = round(cost / shares, 2)
        if (market_value is None or market_value <= 0) and price and price > 0:
            market_value = round(shares * price)
        if (cost is None or cost <= 0) and cost_price and cost_price > 0:
            cost = round(shares * cost_price)

        final_price = round(price, 4) if price and price > 0 else 0.0
        final_cost_price = round(cost_price, 4) if cost_price and cost_price > 0 else 0.0
        final_market = round(market_value) if market_value and market_value > 0 else 0
        final_cost = round(cost) if cost and cost > 0 else 0

        if gain is not None:
            final_gain = round(gain)
        elif final_market > 0 and final_cost > 0:
            final_gain = final_market - final_cost
        else:
            final_gain = 0

        name = str(item.get("name") or "").strip() or KNOWN_NAMES.get(ticker) or f"台股 {ticker}"
        normalized.append(
            {
                "name": name,
                "ticker": ticker,
                "shares": int(shares) if float(shares).is_integer() else round(shares, 4),
                "price": final_price,
                "costPrice": final_cost_price,
                "cost": final_cost,
                "marketValue": final_market,
                "gain": final_gain,
                "returnPct": (final_gain / final_cost * 100.0) if final_cost > 0 else 0.0,
                "todayGain": 0,
                "todayReturnPct": 0.0,
                "gain20d": 0,
            }
        )

    missing_price_tickers = [row["ticker"] for row in normalized if row["price"] <= 0]
    if fill_live_prices and missing_price_tickers:
        try:
            prices = load_prices(list(dict.fromkeys(missing_price_tickers)), today_taipei())
        except Exception:
            prices = {}
        for row in normalized:
            if row["price"] > 0:
                continue
            quote = prices.get(row["ticker"])
            if quote and quote.get("current_close"):
                row["price"] = float(quote["current_close"])
                row["marketValue"] = round(row["price"] * row["shares"])
                if row["cost"] > 0:
                    row["gain"] = row["marketValue"] - row["cost"]
                    row["returnPct"] = row["gain"] / row["cost"] * 100.0

    return normalized


def _post_gemini_json(url: str, api_key: str, body: dict, timeout: float = 60.0) -> dict:
    raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=raw,
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def extract_holdings_with_gemini(
    image_bytes: bytes,
    mime_type: str,
    *,
    api_key: str | None = None,
    model: str | None = None,
    url: str | None = None,
    poster=_post_gemini_json,
    fill_live_prices: bool = True,
) -> tuple[list[dict], str]:
    key = gemini_api_key() if api_key is None else api_key
    if not key:
        raise RuntimeError("gemini_not_configured")
    chosen_model = gemini_model() if model is None else model
    endpoint = gemini_interactions_url() if url is None else url
    request_body = {
        "model": chosen_model,
        "store": False,
        "input": [
            {"type": "text", "text": GEMINI_OCR_PROMPT},
            {
                "type": "image",
                "data": base64.b64encode(image_bytes).decode("ascii"),
                "mime_type": mime_type,
                "resolution": "high",
            },
        ],
        "response_format": {
            "type": "text",
            "mime_type": "application/json",
            "schema": GEMINI_OCR_SCHEMA,
        },
    }
    response = poster(endpoint, key, request_body)
    text = _strip_json_fences(_extract_interaction_text(response))
    if not text:
        raise ValueError("empty_gemini_response")
    parsed = json.loads(text)
    raw_holdings = parsed.get("holdings") if isinstance(parsed, dict) else parsed
    if not isinstance(raw_holdings, list):
        raise ValueError("invalid_gemini_holdings_schema")
    return normalize_gemini_holdings(raw_holdings, fill_live_prices=fill_live_prices), chosen_model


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


def fetch_kline(
    ticker: str,
    *,
    preferred_exchange: str | None = None,
    market_db_path: Path | None = None,
    getter=_http_get_json,
    use_cache: bool = True,
) -> dict | None:
    if use_cache:
        now = time.monotonic()
        with _CACHE_LOCK:
            cached = _KLINE_CACHE.get(ticker)
            if cached and now - cached[0] < LIVE_CACHE_TTL_SECONDS:
                return cached[1]
            remembered = _SUFFIX_CACHE.get(ticker)
    else:
        remembered = None

    if not preferred_exchange and not remembered:
        db_path = MARKET_DB_PATH if market_db_path is None else market_db_path
        _, _, hints = _read_sqlite_market_data(db_path, [ticker], today_taipei())
        preferred_exchange = hints.get(ticker)

    if remembered:
        suffixes = [remembered, ".TWO" if remembered == ".TW" else ".TW"]
    elif preferred_exchange == "otc":
        suffixes = [".TWO", ".TW"]
    else:
        suffixes = [".TW", ".TWO"]

    for suffix in suffixes:
        for host in YAHOO_HOSTS:
            url = f"https://{host}/v8/finance/chart/{ticker}{suffix}?range=1y&interval=1d"
            try:
                data = getter(url, timeout=10.0)
            except Exception:
                continue
            results = (data.get("chart") or {}).get("result") or []
            if not results:
                break
            item = results[0]
            meta = item.get("meta") or {}
            timestamps = item.get("timestamp") or []
            quote = ((item.get("indicators") or {}).get("quote") or [{}])[0]
            opens = quote.get("open") or []
            highs = quote.get("high") or []
            lows = quote.get("low") or []
            closes = quote.get("close") or []
            volumes = quote.get("volume") or []

            by_date: dict[str, dict] = {}
            for ts, o, h, l, c, v in zip(timestamps, opens, highs, lows, closes, volumes):
                close_val = _parse_positive_float(c)
                if close_val is None:
                    continue
                trade_date = datetime.fromtimestamp(int(ts), TAIPEI).date().isoformat()
                open_val = _parse_positive_float(o)
                high_val = _parse_positive_float(h)
                low_val = _parse_positive_float(l)
                vol_val = None
                if v is not None and not isinstance(v, bool):
                    try:
                        parsed_v = int(v)
                        if parsed_v >= 0:
                            vol_val = parsed_v
                    except (TypeError, ValueError):
                        pass
                by_date[trade_date] = {
                    "date": trade_date,
                    "open": round(open_val, 4) if open_val is not None else None,
                    "high": round(high_val, 4) if high_val is not None else None,
                    "low": round(low_val, 4) if low_val is not None else None,
                    "close": round(close_val, 4),
                    "volume": vol_val,
                }

            market_price = _parse_positive_float(meta.get("regularMarketPrice"))
            market_ts = meta.get("regularMarketTime")
            quote_time = None
            quote_date = None
            if market_ts:
                market_dt = datetime.fromtimestamp(int(market_ts), TAIPEI)
                quote_date = market_dt.date().isoformat()
                quote_time = market_dt.isoformat(timespec="seconds")
            if market_price is not None and quote_date:
                rounded_price = round(market_price, 4)
                existing = by_date.get(quote_date)
                if existing:
                    existing["close"] = rounded_price
                    if existing["high"] is not None:
                        existing["high"] = max(existing["high"], rounded_price)
                    if existing["low"] is not None:
                        existing["low"] = min(existing["low"], rounded_price)
                else:
                    by_date[quote_date] = {
                        "date": quote_date,
                        "open": rounded_price,
                        "high": rounded_price,
                        "low": rounded_price,
                        "close": rounded_price,
                        "volume": None,
                    }

            bars = [by_date[d] for d in sorted(by_date)]
            if not bars:
                break

            result = {
                "ticker": ticker,
                "symbol": f"{ticker}{suffix}",
                "as_of": bars[-1]["date"],
                "quote_time": quote_time,
                "current_price": round(market_price, 4) if market_price is not None else bars[-1]["close"],
                "bars": bars,
            }
            if use_cache:
                with _CACHE_LOCK:
                    _KLINE_CACHE[ticker] = (time.monotonic(), result)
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

    def _read_image_body(self):
        mime = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if not mime.startswith("image/"):
            self.send_json(415, {"error": "image_required"})
            return None, None
        if length < 1 or length > MAX_UPLOAD:
            self.send_json(413, {"error": "invalid_size", "max_bytes": MAX_UPLOAD})
            return None, None
        data = self.rfile.read(length)
        if len(data) != length:
            self.send_json(400, {"error": "incomplete_upload"})
            return None, None
        return mime, data

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path not in ("/api/uploads", "/api/ocr"):
            return self.send_json(404, {"error": "not_found"})
        mime, data = self._read_image_body()
        if data is None:
            return
        if parsed.path == "/api/ocr":
            if not gemini_api_key():
                return self.send_json(503, {"error": "gemini_not_configured"})
            try:
                rows, used_model = extract_holdings_with_gemini(data, mime)
            except urllib.error.HTTPError as exc:
                return self.send_json(502, {"error": "gemini_ocr_failed", "status": exc.code})
            except Exception as exc:
                return self.send_json(502, {"error": "gemini_ocr_failed", "detail": type(exc).__name__})
            if not rows:
                return self.send_json(422, {"error": "no_holdings_found"})
            return self.send_json(200, {"engine": "gemini", "model": used_model, "rows": rows})

        name = Path(unquote(self.headers.get("X-Filename", "portfolio-image"))).name[:255]
        digest = hashlib.sha256(data).hexdigest()
        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with connect() as db:
            cur = db.execute(
                "INSERT INTO uploaded_images(created_at, original_name, mime_type, byte_size, sha256, image_data) VALUES(?,?,?,?,?,?)",
                (created_at, name, mime, len(data), digest, sqlite3.Binary(data)),
            )
            upload_id = cur.lastrowid
        self.send_json(201, {"id": upload_id, "created_at": created_at, "sha256": digest})

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            with connect() as db:
                count = db.execute("SELECT COUNT(*) FROM uploaded_images").fetchone()[0]
            return self.send_json(
                200,
                {"ok": True, "stored_images": count, "gemini_configured": bool(gemini_api_key())},
            )
        if parsed.path == "/api/kline":
            query = parse_qs(parsed.query)
            ticker = query.get("ticker", [""])[0].strip().upper()
            if not TICKER_RE.fullmatch(ticker):
                return self.send_json(400, {"error": "invalid_ticker"})
            data = fetch_kline(ticker)
            if not data:
                return self.send_json(404, {"error": "kline_unavailable"})
            return self.send_json(200, data)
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
