#!/usr/bin/env python3
"""Small Railway service for completed-session MarketData.app closes."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from zoneinfo import ZoneInfo


MARKETDATA_BASE_URL = "https://api.marketdata.app/v1/stocks/candles/D"
NEW_YORK = ZoneInfo("America/New_York")
SYMBOL_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,14}$")


class AppError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _market_date(timestamp: Any) -> date:
    try:
        return datetime.fromtimestamp(int(timestamp), NEW_YORK).date()
    except (TypeError, ValueError, OSError) as exc:
        raise AppError(HTTPStatus.BAD_GATEWAY, "Provider returned an invalid candle timestamp") from exc


def _validate_payload(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        raise AppError(HTTPStatus.BAD_GATEWAY, "Provider returned invalid JSON")
    if payload.get("s") == "no_data":
        return []
    if payload.get("s") != "ok":
        raise AppError(HTTPStatus.BAD_GATEWAY, "MarketData.app returned an error")

    times = payload.get("t")
    closes = payload.get("c")
    if not isinstance(times, list) or not isinstance(closes, list) or len(times) != len(closes):
        raise AppError(HTTPStatus.BAD_GATEWAY, "Provider returned misaligned candle arrays")

    candles: list[dict[str, Any]] = []
    for timestamp, close in zip(times, closes):
        if isinstance(close, bool) or not isinstance(close, (int, float)):
            raise AppError(HTTPStatus.BAD_GATEWAY, "Provider returned a non-numeric close")
        candles.append({"date": _market_date(timestamp), "close": float(close)})
    return candles


def fetch_candles(symbol: str, source_market_date: date, token: str) -> list[dict[str, Any]]:
    query = urllib.parse.urlencode(
        {
            "to": source_market_date.isoformat(),
            "countback": 45,
            "adjustsplits": "true",
            "adjustdividends": "false",
        }
    )
    url = f"{MARKETDATA_BASE_URL}/{urllib.parse.quote(symbol, safe='.-')}/?{query}"
    request = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "Authorization": f"Bearer {token}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == HTTPStatus.NOT_FOUND:
            return []
        raise AppError(HTTPStatus.BAD_GATEWAY, f"MarketData.app request failed with HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise AppError(HTTPStatus.BAD_GATEWAY, "MarketData.app request failed") from exc
    return _validate_payload(payload)


def completed_close_result(
    symbol: str,
    source_market_date: date,
    token: str,
    fetcher=fetch_candles,
) -> dict[str, Any]:
    candles = fetcher(symbol, source_market_date, token)
    completed = sorted(
        (candle for candle in candles if candle["date"] < source_market_date),
        key=lambda candle: candle["date"],
        reverse=True,
    )
    if len(completed) < 21:
        raise AppError(HTTPStatus.UNPROCESSABLE_ENTITY, "Fewer than 21 completed sessions are available")
    return {
        "status": "ok",
        "provider": "marketdata.app",
        "symbol": symbol,
        "source_market_date": source_market_date.isoformat(),
        "prior_close_date": completed[0]["date"].isoformat(),
        "prior_close": completed[0]["close"],
        "baseline_20d_date": completed[20]["date"].isoformat(),
        "baseline_20d_close": completed[20]["close"],
        "completed_sessions": [
            {"date": candle["date"].isoformat(), "close": candle["close"]}
            for candle in completed
        ],
    }


def health_payload() -> dict[str, Any]:
    return {"status": "ok", "marketdata_configured": bool(os.environ.get("MARKETDATA_TOKEN"))}


class Handler(BaseHTTPRequestHandler):
    server_version = "TodayGain/1.0"

    def _json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/healthz":
            self._json(HTTPStatus.OK, health_payload())
            return
        if parsed.path != "/v1/us/daily-closes":
            self._json(HTTPStatus.NOT_FOUND, {"status": "error", "error": "Not found"})
            return

        try:
            params = urllib.parse.parse_qs(parsed.query)
            symbol = params.get("symbol", [""])[0].strip().upper()
            source_text = params.get("source_market_date", [""])[0].strip()
            if not SYMBOL_RE.fullmatch(symbol):
                raise AppError(HTTPStatus.BAD_REQUEST, "Invalid symbol")
            try:
                source_market_date = date.fromisoformat(source_text)
            except ValueError as exc:
                raise AppError(HTTPStatus.BAD_REQUEST, "source_market_date must be YYYY-MM-DD") from exc
            token = os.environ.get("MARKETDATA_TOKEN", "")
            if not token:
                raise AppError(HTTPStatus.SERVICE_UNAVAILABLE, "MarketData.app is not configured")
            self._json(HTTPStatus.OK, completed_close_result(symbol, source_market_date, token))
        except AppError as exc:
            self._json(exc.status, {"status": "error", "error": exc.message})

    def log_message(self, format: str, *args: Any) -> None:
        # Railway captures stdout; request URLs contain no credentials.
        super().log_message(format, *args)


def main() -> None:
    port = int(os.environ.get("PORT", "8080"))
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
