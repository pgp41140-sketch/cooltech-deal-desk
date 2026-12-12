"""Small JSON store for the public side of the demo: website leads (invites) and purchase-order requests.

Files live in <output dir>/portal/: invites.json, po_requests.json, prospects.csv.
Fictional data, for academic demo only.
"""
import json
import os
import secrets
import threading
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_LOCK = threading.Lock()


def portal_dir() -> Path:
    d = Path(os.getenv("COOLTECH_OUTPUT_DIR", ROOT / "outputs")) / "portal"
    d.mkdir(parents=True, exist_ok=True)
    return d


def app_url() -> str:
    """Public address of the app, used in email links. Set APP_URL in .env / Streamlit secrets once hosted."""
    return os.getenv("APP_URL", "http://localhost:8600").rstrip("/")


def new_token() -> str:
    return secrets.token_urlsafe(9)


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _path(name: str) -> Path:
    return portal_dir() / f"{name}.json"


def load(name: str) -> dict:
    p = _path(name)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return {}


def get(name: str, key: str) -> dict | None:
    return load(name).get(key)


def put(name: str, key: str, record: dict) -> dict:
    with _LOCK:
        data = load(name)
        data[key] = record
        _path(name).write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    return record


def update(name: str, key: str, **changes) -> dict:
    with _LOCK:
        data = load(name)
        rec = {**data.get(key, {}), **changes}
        data[key] = rec
        _path(name).write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    return rec
