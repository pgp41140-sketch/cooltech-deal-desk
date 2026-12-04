"""Negotiation settings chosen on the Negotiation Strategy page and used by the Sales page.

Saved as a small JSON file so the two pages (different logins, different browser
sessions) always see the same settings. Path can be changed with COOLTECH_SETTINGS_FILE.
"""
import json
import os
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = {
    "strategy": "llm",              # "llm" = LLM decides each move, "rules" = fixed concession plan
    "buyer_mode": "bot",            # "bot" = watch a Buyer Bot persona, "human" = sales user types as buyer
    "persona": "tough_negotiator",  # used when buyer_mode == "bot"
    "customer_id": "C001",          # default account pre-selected on the Sales page (live buyer mode)
    "updated_by": None,
    "updated_at": None,
}


def path() -> Path:
    return Path(os.getenv("COOLTECH_SETTINGS_FILE", ROOT / "settings" / "negotiation_settings.json"))


def load() -> dict:
    p = path()
    data = dict(DEFAULTS)
    if p.exists():
        try:
            data.update({k: v for k, v in json.loads(p.read_text(encoding="utf-8")).items() if k in DEFAULTS})
        except (ValueError, OSError):
            pass
    return data


def save(settings: dict, user: str) -> dict:
    data = {**load(), **{k: v for k, v in settings.items() if k in DEFAULTS}}
    data["updated_by"] = user
    data["updated_at"] = datetime.now().strftime("%d %b %Y, %I:%M %p")
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data


def fingerprint(s: dict) -> tuple:
    """What the Strategy page controls (the customer account is chosen on the Sales page)."""
    return (s["strategy"], s["buyer_mode"], s["persona"])
