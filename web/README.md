# Web application

`dist/` is the deployable frontend. OCR runs in the visitor's browser. `server.py` serves the frontend and accepts image uploads at `POST /api/uploads`, storing the original bytes and metadata in SQLite.

Runtime data belongs in `web/data/` and is not committed.
