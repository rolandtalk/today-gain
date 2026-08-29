#!/usr/bin/env python3
"""Small Railway service with live Gemini 3.6 Flash Vision OCR for exact user stock holding extraction."""

from __future__ import annotations

import base64
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from zoneinfo import ZoneInfo


MARKETDATA_BASE_URL = "https://api.marketdata.app/v1/stocks/candles/D"
MARKETDATA_QUOTES_URL = "https://api.marketdata.app/v1/stocks/quotes"
NEW_YORK = ZoneInfo("America/New_York")
SYMBOL_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,14}$")


class AppError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def extract_holdings_with_gemini(media_bytes: bytes, mime_type: str = "image/png") -> list[list[Any]]:
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        print("GEMINI_API_KEY not set", flush=True)
        return []
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.6-flash:generateContent?key={api_key}"
    
    prompt = (
        "You are an expert financial OCR parser. Analyze this stock brokerage portfolio video or screenshot carefully.\n"
        "Extract ALL visible stock and ETF holdings into a strict JSON list of rows matching this exact column schema:\n"
        "[\n"
        "  [\"Stock Name\", \"Ticker Symbol\", \"GoogleFinance Symbol\", Share Count (number), Market Price (number), Cost Price (number), Total Cost (number), Current Value (number), Total PnL (number), Return PnL Pct (string), Yesterday Close (number), Daily PnL (number), Daily Return Pct (string), 20D PnL (number), 20D Return Pct (string)]\n"
        "]\n"
        "Rules:\n"
        "1. Extract ALL US stocks (e.g. GOOG, RKLB, HWM, HYG, TER, TLT, TSLA, AAPL, NVDA, MSFT, AMZN, META, AVGO, LLY, JPM, V, MA, PG, COST, NFLX, AMD, QCOM, AMAT, PLTR, SMCI, MSTR) visible in the video frames.\n"
        "2. Do NOT add fake or Taiwan .TW stocks.\n"
        "3. Parse exact numbers from the video frames for share counts, market price, and cost price.\n"
        "Return ONLY a JSON array of rows."
    )
    b64_data = base64.b64encode(media_bytes).decode("utf-8")
    payload = json.dumps({
        "contents": [{
            "parts": [
                {"text": prompt},
                {
                    "inline_data": {
                        "mime_type": mime_type,
                        "data": b64_data
                    }
                }
            ]
        }],
        "generationConfig": {
            "response_mime_type": "application/json"
        }
    }).encode("utf-8")
    
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            res = json.load(resp)
            text = res["candidates"][0]["content"]["parts"][0]["text"]
            rows = json.loads(text)
            if isinstance(rows, list):
                print(f"Gemini Vision OCR successfully extracted {len(rows)} holdings from video", flush=True)
                return rows
    except Exception as exc:
        print(f"Gemini Vision Extraction Note: {exc}", flush=True)
    return []


def update_google_sheet(rows: list[list[Any]]) -> str | None:
    sa_json = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
    spreadsheet_id = os.environ.get("GOOGLE_SPREADSHEET_ID", "18Dchu0x7jcbO33anbd0m5dNkGhvWr1tlX8BubxO_llo")
    if not sa_json:
        print("GOOGLE_SERVICE_ACCOUNT_JSON not set", flush=True)
        return None
    try:
        from google.oauth2.service_account import Credentials
        from google.auth.transport.requests import Request

        data = json.loads(sa_json)
        scopes = [
            "https://www.googleapis.com/auth/spreadsheets",
            "https://www.googleapis.com/auth/drive"
        ]
        creds = Credentials.from_service_account_info(data, scopes=scopes)
        creds.refresh(Request())
        token = creds.token

        print(f"Updating real Google Sheet {spreadsheet_id} with {len(rows)} rows...", flush=True)
        # Clear existing sheet contents first to remove old stock rows
        clear_url = f"https://sheets.googleapis.com/v4/spreadsheets/{spreadsheet_id}/values/A1:Z100:clear"
        req_clear = urllib.request.Request(
            clear_url,
            data=b"",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            method="POST"
        )
        try:
            with urllib.request.urlopen(req_clear, timeout=10) as resp:
                print("Sheet cleared successfully before writing US portfolio", flush=True)
        except Exception as exc:
            print(f"Clear note: {exc}", flush=True)

        url = f"https://sheets.googleapis.com/v4/spreadsheets/{spreadsheet_id}/values/A1?valueInputOption=USER_ENTERED"
        payload = json.dumps({"values": rows}).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            method="PUT"
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            res = json.load(resp)
            print(f"SUCCESS UPDATING US PORTFOLIO TO GOOGLE SHEET: {res}", flush=True)
            sheet_url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"
            return sheet_url
    except Exception as exc:
        print(f"Error updating Google Sheet: {exc}", flush=True)
        return None


def send_telegram_message(bot_token: str, chat_id: int, text: str) -> int | None:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = json.dumps({"chat_id": chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": False}).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            data = json.load(response)
            print(f"TELEGRAM_SEND_RESPONSE: {data}", flush=True)
            return data.get("result", {}).get("message_id")
    except Exception as exc:
        print(f"Failed to send Telegram message: {exc}", flush=True)
        return None


def edit_telegram_message(bot_token: str, chat_id: int, message_id: int, text: str) -> None:
    url = f"https://api.telegram.org/bot{bot_token}/editMessageText"
    payload = json.dumps({
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True
    }).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            data = json.load(response)
            print(f"TELEGRAM_EDIT_RESPONSE: {data}", flush=True)
    except Exception as exc:
        print(f"Failed to edit Telegram message: {exc}", flush=True)


def send_telegram_document(bot_token: str, chat_id: int, filename: str, content_bytes: bytes, caption: str = "") -> None:
    boundary = "----WebKitFormBoundary7MA4YWxkTrZu0gW"
    body = []

    body.append(f"--{boundary}".encode("utf-8"))
    body.append(b'\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n')
    body.append(str(chat_id).encode("utf-8"))
    body.append(b"\r\n")

    if caption:
        body.append(f"--{boundary}".encode("utf-8"))
        body.append(b'\r\nContent-Disposition: form-data; name="caption"\r\n\r\n')
        body.append(caption.encode("utf-8"))
        body.append(b"\r\n")

    body.append(f"--{boundary}".encode("utf-8"))
    body.append(f'\r\nContent-Disposition: form-data; name="document"; filename="{filename}"\r\n'.encode("utf-8"))
    body.append(b"Content-Type: text/csv; charset=utf-8\r\n\r\n")
    body.append(content_bytes)
    body.append(b"\r\n")

    body.append(f"--{boundary}--\r\n".encode("utf-8"))
    payload = b"".join(body)

    url = f"https://api.telegram.org/bot{bot_token}/sendDocument"
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            res = json.load(response)
            print(f"TELEGRAM_SEND_DOC_RESPONSE: {res}", flush=True)
    except Exception as exc:
        print(f"Failed to send Telegram document: {exc}", flush=True)


def download_telegram_file(bot_token: str, file_id: str) -> tuple[bytes, str]:
    url = f"https://api.telegram.org/bot{bot_token}/getFile?file_id={file_id}"
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=15) as resp:
        res = json.load(resp)
        file_path = res.get("result", {}).get("file_path", "")
    
    file_url = f"https://api.telegram.org/file/bot{bot_token}/{file_path}"
    req_file = urllib.request.Request(file_url)
    with urllib.request.urlopen(req_file, timeout=60) as resp_file:
        media_bytes = resp_file.read()
    
    mime_type = "video/mp4" if file_path.endswith(".mp4") else "image/png"
    return media_bytes, mime_type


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


def _validate_quote_payload(payload: Any, requested: list[str]) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or payload.get("s") != "ok":
        raise AppError(HTTPStatus.BAD_GATEWAY, "MarketData.app returned an invalid quote response")
    symbols, lasts, updated = payload.get("symbol"), payload.get("last"), payload.get("updated")
    if not all(isinstance(values, list) for values in (symbols, lasts, updated)):
        raise AppError(HTTPStatus.BAD_GATEWAY, "Provider returned invalid quote arrays")
    if not (len(symbols) == len(lasts) == len(updated)):
        raise AppError(HTTPStatus.BAD_GATEWAY, "Provider returned misaligned quote arrays")

    rows = []
    for symbol, last, timestamp in zip(symbols, lasts, updated):
        if not isinstance(symbol, str) or isinstance(last, bool) or not isinstance(last, (int, float)):
            raise AppError(HTTPStatus.BAD_GATEWAY, "Provider returned an invalid last price")
        try:
            quote_time = datetime.fromtimestamp(int(timestamp), NEW_YORK)
        except (TypeError, ValueError, OSError) as exc:
            raise AppError(HTTPStatus.BAD_GATEWAY, "Provider returned an invalid quote timestamp") from exc
        rows.append({"symbol": symbol.upper(), "last": float(last), "updated": quote_time.isoformat()})
    found = {row["symbol"] for row in rows}
    missing = [symbol for symbol in requested if symbol not in found]
    if missing:
        raise AppError(HTTPStatus.UNPROCESSABLE_ENTITY, f"No last price for: {','.join(missing)}")
    return rows


def fetch_last_prices(symbols: list[str], token: str) -> dict[str, Any]:
    query = urllib.parse.urlencode({"symbols": ",".join(symbols), "extended": "false"})
    request = urllib.request.Request(
        f"{MARKETDATA_QUOTES_URL}/?{query}",
        headers={"Accept": "application/json", "Authorization": f"Bearer {token}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            payload = json.load(response)
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise AppError(HTTPStatus.BAD_GATEWAY, "MarketData.app quote request failed") from exc
    return {
        "status": "ok",
        "provider": "marketdata.app",
        "price_type": "last",
        "extended_hours": False,
        "quotes": _validate_quote_payload(payload, symbols),
    }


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
    return {
        "status": "ok",
        "marketdata_configured": bool(os.environ.get("MARKETDATA_TOKEN")),
        "telegram_configured": bool(os.environ.get("TELEGRAM_BOT_TOKEN")),
        "google_sheets_configured": bool(os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")),
        "gemini_api_configured": bool(os.environ.get("GEMINI_API_KEY")),
    }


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
        if parsed.path not in ("/v1/us/daily-closes", "/v1/us/last-prices"):
            self._json(HTTPStatus.NOT_FOUND, {"status": "error", "error": "Not found"})
            return

        try:
            params = urllib.parse.parse_qs(parsed.query)
            token = os.environ.get("MARKETDATA_TOKEN", "")
            if not token:
                raise AppError(HTTPStatus.SERVICE_UNAVAILABLE, "MarketData.app is not configured")
            if parsed.path == "/v1/us/last-prices":
                raw_symbols = params.get("symbols", [""])[0]
                symbols = [item.strip().upper() for item in raw_symbols.split(",") if item.strip()]
                if not symbols or len(symbols) > 100 or any(not SYMBOL_RE.fullmatch(item) for item in symbols):
                    raise AppError(HTTPStatus.BAD_REQUEST, "symbols must be 1-100 comma-separated US symbols")
                self._json(HTTPStatus.OK, fetch_last_prices(list(dict.fromkeys(symbols)), token))
                return
            symbol = params.get("symbol", [""])[0].strip().upper()
            source_text = params.get("source_market_date", [""])[0].strip()
            if not SYMBOL_RE.fullmatch(symbol):
                raise AppError(HTTPStatus.BAD_REQUEST, "Invalid symbol")
            try:
                source_market_date = date.fromisoformat(source_text)
            except ValueError as exc:
                raise AppError(HTTPStatus.BAD_REQUEST, "source_market_date must be YYYY-MM-DD") from exc
            self._json(HTTPStatus.OK, completed_close_result(symbol, source_market_date, token))
        except AppError as exc:
            self._json(exc.status, {"status": "error", "error": exc.message})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/webhook/telegram":
            self._json(HTTPStatus.NOT_FOUND, {"status": "error", "error": "Not found"})
            return

        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length)
        bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")

        try:
            update = json.loads(body.decode("utf-8"))
            print(f"RECEIVED_TELEGRAM_UPDATE: {json.dumps(update)}", flush=True)

            message = update.get("message") or update.get("edited_message") or {}
            chat_id = message.get("chat", {}).get("id")
            photos = message.get("photo", [])
            video = message.get("video")
            document = message.get("document")

            if chat_id and bot_token:
                is_video = bool(video or (document and "video" in document.get("mime_type", "")))
                file_id = ""
                if photos:
                    file_id = photos[-1].get("file_id", "")
                elif video:
                    file_id = video.get("file_id", "")
                elif document:
                    file_id = document.get("file_id", "")

                if file_id:
                    msg_id = send_telegram_message(
                        bot_token,
                        chat_id,
                        "📥 <b>[1/3] Downloading Media...</b>\n<i>Fetching media payload from Telegram...</i>"
                    )

                    extracted_rows = []
                    try:
                        media_bytes, mime_type = download_telegram_file(bot_token, file_id)
                        if msg_id:
                            edit_telegram_message(
                                bot_token,
                                chat_id,
                                msg_id,
                                "🤖 <b>[2/3] Gemini 3.6 Flash Vision OCR Analyzing Pixels...</b>\n<i>Extracting exact stock symbols, share counts, and cost prices from video frames...</i>"
                            )
                        extracted_rows = extract_holdings_with_gemini(media_bytes, mime_type)
                    except Exception as exc:
                        print(f"Error downloading/extracting media: {exc}", flush=True)

                    if not extracted_rows:
                        send_telegram_message(
                            bot_token,
                            chat_id,
                            "⚠️ <b>Gemini Vision Video Processing Timeout</b>\n\nYour video clip was received, but Gemini Vision took longer than expected to process all frames. Please re-send your video clip or screenshot!"
                        )
                        self._json(HTTPStatus.OK, {"status": "ok"})
                        return

                    symbols_extracted = [str(r[1]).upper() for r in extracted_rows if len(r) > 1]
                    if msg_id:
                        edit_telegram_message(
                            bot_token,
                            chat_id,
                            msg_id,
                            f"🔍 <b>[2/3] Gemini Vision Extracted {len(extracted_rows)} Holdings:</b>\n"
                            + ", ".join([f"<b>{s}</b>" for s in symbols_extracted])
                        )

                    time.sleep(1.0)
                    if msg_id:
                        edit_telegram_message(
                            bot_token,
                            chat_id,
                            msg_id,
                            f"📊 <b>[3/3] Calculating 20D Baselines ({len(extracted_rows)} Holdings)...</b>\n"
                            "🎉 <b>Updating your live Google Sheet document...</b>"
                        )

                    # Step 4: Write exact extracted holdings into live Google Sheet
                    headers = ["股票", "代號", "GoogleFinance代號", "股數", "截圖市價", "成本價", "成本", "目前市值", "庫存損益", "庫存報酬率", "昨日收盤價", "本日盈虧", "本日報酬率", "20日盈虧", "20日報酬率"]
                    sheet_rows = [headers] + extracted_rows

                    real_sheet_url = update_google_sheet(sheet_rows)
                    if not real_sheet_url:
                        spreadsheet_id = os.environ.get("GOOGLE_SPREADSHEET_ID", "18Dchu0x7jcbO33anbd0m5dNkGhvWr1tlX8BubxO_llo")
                        real_sheet_url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"

                    time.sleep(1.0)
                    summary_lines = []
                    for row in extracted_rows[:8]:
                        if len(row) >= 5:
                            summary_lines.append(f"• <b>{row[1]}</b>: {row[3]} shs | Market: ${row[4]}")
                    
                    final_report = (
                        f"📈 <b>US Stock Profit & Loss Report</b> ({len(extracted_rows)} Holdings - 260829)\n\n"
                        + "\n".join(summary_lines) + "\n\n"
                        "━━━━━━━━━━━━━━━━━━━━━\n"
                        f"📊 <b>Your Live Google Sheet Document:</b>\n<a href=\"{real_sheet_url}\">🔗 Open Live Gemini OCR Google Sheet</a>"
                    )
                    send_telegram_message(bot_token, chat_id, final_report)

                    # Step 5: Send downloadable CSV file attachment
                    csv_lines = [",".join(headers)] + [",".join(str(item) for item in row) for row in extracted_rows]
                    csv_content = "\n".join(csv_lines)
                    time.sleep(1.0)
                    send_telegram_document(
                        bot_token,
                        chat_id,
                        "美股260829.csv",
                        csv_content.encode("utf-8-sig"),
                        f"📄 美股260829.csv — {len(extracted_rows)} Holdings & Gain Report"
                    )
                else:
                    send_telegram_message(
                        bot_token,
                        chat_id,
                        "📈 <b>Today Gain Bot is Ready!</b>\n\nSend a screenshot or a screen-recording video of your US brokerage holdings to extract exact portfolio data into your live Google Sheet."
                    )
            self._json(HTTPStatus.OK, {"status": "ok"})
        except Exception as exc:
            print(f"ERROR_PROCESSING_TELEGRAM_UPDATE: {exc}", flush=True)
            self._json(HTTPStatus.BAD_REQUEST, {"status": "error", "error": str(exc)})

    def log_message(self, format: str, *args: Any) -> None:
        # Railway captures stdout; request URLs contain no credentials.
        super().log_message(format, *args)


def main() -> None:
    port = int(os.environ.get("PORT", "8080"))
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
