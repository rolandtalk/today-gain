#!/usr/bin/env python3
import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

ROOT = Path(__file__).resolve().parent
PUBLIC_DIR = Path(os.environ.get("TODAYGAIN_PUBLIC_DIR", ROOT / "public"))
DB_PATH = Path(os.environ.get("TODAYGAIN_DB", ROOT / "data" / "todaygain.sqlite3"))
MARKET_DB_PATH = Path(os.environ.get("TODAYGAIN_MARKET_DB", ROOT / "data" / "market.sqlite3"))
MAX_UPLOAD = 20 * 1024 * 1024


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
            tickers = [t for t in query.get("tickers", [""])[0].split(",") if t.isdigit() and len(t) == 4][:100]
            as_of = query.get("as_of", [datetime.now(timezone.utc).date().isoformat()])[0]
            if not tickers or not MARKET_DB_PATH.exists():
                return self.send_json(200, {"as_of": as_of, "prices": {}})
            placeholders = ",".join("?" for _ in tickers)
            market = sqlite3.connect(MARKET_DB_PATH)
            rows = market.execute(
                f"SELECT ticker, trade_date, close FROM prices WHERE ticker IN ({placeholders}) AND trade_date <= ? ORDER BY ticker, trade_date DESC",
                (*tickers, as_of),
            ).fetchall()
            market.close()
            grouped = {}
            for ticker, trade_date, close in rows:
                grouped.setdefault(ticker, []).append((trade_date, close))
            payload = {}
            for ticker, values in grouped.items():
                if values:
                    current = values[0]
                    prior = next((v for v in values if v[0] < current[0]), None)
                    payload[ticker] = {"current_date": current[0], "current_close": current[1]}
                    if prior:
                        payload[ticker].update({"prior_date": prior[0], "prior_close": prior[1]})
                    before = [v for v in values if v[0] < as_of]
                    if len(before) > 20:
                        payload[ticker].update({"baseline_date": before[20][0], "baseline_close": before[20][1]})
            return self.send_json(200, {"as_of": as_of, "prices": payload})
        return super().do_GET()


if __name__ == "__main__":
    with connect():
        pass
    ThreadingHTTPServer(("127.0.0.1", 18796), Handler).serve_forever()
