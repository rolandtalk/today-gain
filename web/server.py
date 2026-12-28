#!/usr/bin/env python3
import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent
PUBLIC_DIR = Path(os.environ.get("TODAYGAIN_PUBLIC_DIR", ROOT / "public"))
DB_PATH = Path(os.environ.get("TODAYGAIN_DB", ROOT / "data" / "todaygain.sqlite3"))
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
        if self.path == "/api/health":
            with connect() as db:
                count = db.execute("SELECT COUNT(*) FROM uploaded_images").fetchone()[0]
            return self.send_json(200, {"ok": True, "stored_images": count})
        return super().do_GET()


if __name__ == "__main__":
    with connect():
        pass
    ThreadingHTTPServer(("127.0.0.1", 18796), Handler).serve_forever()
