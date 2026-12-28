# Today Gain / 今天賺多少

Today Gain contains the reusable Codex skill and the public web application at [todaygain.usdollar.win](https://todaygain.usdollar.win).

## Repository layout

- `SKILL.md`, `scripts/`, and `tests/`: Taiwan portfolio extraction and calculation skill.
- `web/dist/`: static web interface and in-browser OCR.
- `web/server.py`: small Python HTTP service that stores uploaded source images in SQLite.
- `web/deploy/todaygain-web.service`: systemd user-service template.

## Privacy and runtime data

The public application stores uploaded images in its runtime SQLite database. Databases, uploaded images, brokerage screenshots, generated reports, credentials, and local attachments are intentionally excluded from this repository.

## Web service

The web service uses only Python's standard library:

```bash
TODAYGAIN_PUBLIC_DIR="$PWD/web/dist" \
TODAYGAIN_DB="$PWD/web/data/todaygain.sqlite3" \
python3 web/server.py
```

It listens on `127.0.0.1:18796` and is intended to run behind an HTTPS reverse proxy or tunnel.
