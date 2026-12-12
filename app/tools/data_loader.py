"""Loads the CoolTech data pack (CSV files) once and caches it."""
import os
from functools import lru_cache
from pathlib import Path

import pandas as pd

DATA_DIR = Path(__file__).resolve().parents[2] / "data"


@lru_cache(maxsize=None)
def _load(name: str) -> pd.DataFrame:
    return pd.read_csv(DATA_DIR / name)


def equipment() -> pd.DataFrame:
    return _load("equipment.csv").set_index("item_id")


def spares() -> pd.DataFrame:
    return _load("spares.csv").set_index("item_id")


def services() -> pd.DataFrame:
    return _load("services.csv").set_index("service_id")


def prospects_path() -> Path:
    """New companies that came in through the public website (Lead Generation Agent)."""
    return Path(os.getenv("COOLTECH_OUTPUT_DIR", DATA_DIR.parent / "outputs")) / "portal" / "prospects.csv"


def customers() -> pd.DataFrame:
    df = _load("customers.csv")
    p = prospects_path()
    if p.exists():
        extra = pd.read_csv(p)
        if len(extra):
            df = pd.concat([df, extra[~extra["customer_id"].isin(df["customer_id"])]], ignore_index=True)
    return df.set_index("customer_id")


def competitors() -> pd.DataFrame:
    return _load("competitors.csv")


def customer(customer_id: str) -> dict:
    df = customers()
    if customer_id not in df.index:
        raise KeyError(f"Unknown customer {customer_id}")
    row = df.loc[customer_id].to_dict()
    row["customer_id"] = customer_id
    return row


def policy_path() -> Path:
    return DATA_DIR / "policy.md"


def plain(obj):
    """Convert numpy/pandas scalars to plain Python so LangGraph can checkpoint state."""
    import numpy as np
    if isinstance(obj, dict):
        return {(plain(k)): plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [plain(v) for v in obj]
    if isinstance(obj, np.generic):
        return obj.item()
    if isinstance(obj, float) and obj != obj:  # NaN
        return None
    return obj
