"""Deal simulator for the Executive Insights dashboard.

Runs one realistic negotiation per customer account (20 deals) through the real
LangGraph, with scripted buyers and the LLM switched off (fast, free, repeatable).
Then it rolls the results up into executive KPIs.

What-if: run_portfolio(blended_min=25) re-runs every deal with a stricter policy,
so you can see how many deals would stay open (not yet accepted) and how margin changes.
Deals are never 'lost' by the agents: only buyer acceptance closes a deal (NG-1.1).
"""
import uuid
from contextlib import contextmanager
from typing import Dict, List

import pandas as pd

from app import llm
from app.agents import buyer_bot, margin_guard as mg
from app.graph import build_graph, start_state
from app.tools import data_loader as dl

# Opening ask and walk-away behaviour by what the buyer values most
BEHAVIOUR = {
    "price":         {"ask": 20, "terms": 30, "accept": 8, "claim": ("Voltas", 18)},
    "uptime":        {"ask": 8,  "terms": 30, "accept": 5, "claim": None},
    "payment_terms": {"ask": 10, "terms": 90, "accept": 6, "claim": None},
    "support":       {"ask": 12, "terms": 45, "accept": 7, "claim": None},
}
NAMES = {"EQ-AHU-10K": "AHUs", "EQ-CHL-100": "100 TR chillers", "EQ-CT-150": "cooling towers", "EQ-FCU": "FCUs"}


def deal_items(c: dict) -> Dict[str, int]:
    tr = c["installed_base_tr"]
    chillers = max(1, round(tr / 250))
    ind = c["industry"]
    if ind == "data_centre":
        return {"EQ-CHL-100": chillers + 1}
    if ind in ("pharma", "hospital", "electronics"):
        return {"EQ-AHU-10K": 2 + round(tr / 200), "EQ-CHL-100": 1}
    if ind in ("retail_mall", "commercial_office", "hospitality"):
        return {"EQ-CHL-100": chillers, "EQ-FCU": 20}
    return {"EQ-AHU-10K": 2, "EQ-CT-150": 1}


def make_persona(customer_id: str) -> str:
    c = dl.customer(customer_id)
    b = BEHAVIOUR[c["primary_value"]]
    items = ", ".join(f"{q} {NAMES[i]}" for i, q in deal_items(c).items())
    opening = f"We need {items}. Give us {b['ask']}% off"
    opening += f" and Net {b['terms']}." if b["terms"] > 30 else "."
    if b["claim"]:
        opening += f" {b['claim'][0]} is {b['claim'][1]}% cheaper."
    asks = [max(b["accept"], b["ask"] - 2 * k) for k in range(1, 5)]
    walks = c["churn_risk"] == "high" and c["primary_value"] == "price"
    key = f"sim_{customer_id}"
    buyer_bot.PERSONAS[key] = buyer_bot.Persona(
        key, customer_id, f"Simulated buyer for {c['name']}", opening,
        accept_discount=b["accept"], accept_terms=min(b["terms"], 45) if b["terms"] > 30 else 30,
        patience=4 if walks else 5, walk_if_below=b["accept"] if walks else 0,
        counters=[f"Can you do {a:g}%?" for a in asks])
    return key


SIM_ROUND_CAP = 8    # NG-1.8: batch runs stop here and record the deal as "open" (never "lost")


@contextmanager
def policy(blended_min: float = 22.0, amc3_limit: float = 10.0, amc5_limit: float = 12.0):
    old = (mg.BLENDED_MIN, dict(mg.DISCOUNT_LIMITS), llm.FORCE_OFFLINE)
    mg.BLENDED_MIN = blended_min
    mg.DISCOUNT_LIMITS[3] = (amc3_limit, "POL-3.2")
    mg.DISCOUNT_LIMITS[5] = (max(amc5_limit, amc3_limit), "POL-3.3")
    llm.FORCE_OFFLINE = True
    try:
        from langsmith import tracing_context   # don't send 20 batch runs to LangSmith
        with tracing_context(enabled=False):
            yield
    finally:
        mg.BLENDED_MIN, llm.FORCE_OFFLINE = old[0], old[2]
        mg.DISCOUNT_LIMITS.clear()
        mg.DISCOUNT_LIMITS.update(old[1])


def run_deal(customer_id: str) -> dict:
    persona = make_persona(customer_id)
    g = build_graph()
    cfg = {"configurable": {"thread_id": str(uuid.uuid4())}, "recursion_limit": 200}
    st = g.invoke(start_state(persona, auto_manager="approve", max_rounds=SIM_ROUND_CAP, issue_documents=False), cfg)
    c = dl.customer(customer_id)
    eq = dl.equipment()
    items = deal_items(c)
    list_value = sum(eq.loc[i, "list_price"] * q for i, q in items.items())
    asked = BEHAVIOUR[c["primary_value"]]["ask"]
    s = st["final_summary"]
    won = s["status"] == "won"
    final_disc = s.get("final_equipment_discount_pct", 0) if won else None
    return {
        "customer_id": customer_id, "customer": c["name"], "industry": c["industry"],
        "tier": st["customer_profile"]["tier"], "values": c["primary_value"],
        "status": s["status"], "rounds": s["rounds"],
        "asked_discount_pct": asked, "final_discount_pct": final_disc,
        "equipment_list": list_value,
        # equipment revenue kept vs simply giving the buyer their opening ask
        "margin_protected": list_value * (asked - final_disc) / 100 if won else 0.0,
        "tcv": s.get("tcv", 0) if won else 0, "blended_margin_pct": s.get("blended_margin_pct") if won else None,
        "recurring_locked": s.get("recurring_revenue_locked", 0) if won else 0,
        "manager_approvals": s["escalations"],
    }


def run_portfolio(blended_min: float = 22.0, amc3_limit: float = 10.0, amc5_limit: float = 12.0,
                  customer_ids: List[str] | None = None) -> pd.DataFrame:
    with policy(blended_min, amc3_limit, amc5_limit):
        ids = customer_ids or list(dl.customers().index)
        return pd.DataFrame([run_deal(c) for c in ids])


def kpis(df: pd.DataFrame) -> dict:
    won = df[df.status == "won"]
    return dl.plain({
        "deals": len(df),
        "win_rate_pct": round(100 * len(won) / len(df), 1) if len(df) else 0,
        "won": len(won), "lost": int((df.status == "lost").sum()),
        "escalated": int(df.status.isin(["open", "escalated"]).sum()),   # still open, with a sales manager
        "avg_asked_pct": round(won.asked_discount_pct.mean(), 1) if len(won) else 0,
        "avg_given_pct": round(won.final_discount_pct.mean(), 1) if len(won) else 0,
        "margin_protected": float(won.margin_protected.sum()),
        "tcv_won": float(won.tcv.sum()),
        "recurring_locked": float(won.recurring_locked.sum()),
        "avg_blended_margin_pct": round((won.blended_margin_pct * won.tcv).sum() / won.tcv.sum(), 1) if len(won) else 0,
        "avg_rounds": round(df.rounds.mean(), 1),
        "deals_needing_manager": int((df.manager_approvals > 0).sum()),
    })


def fairness(df: pd.DataFrame, max_spread: float = 3.0) -> pd.DataFrame:
    """POL-13.4: similar customers should get similar discounts. Flags tiers with a wide spread."""
    won = df[df.status == "won"]
    if won.empty:
        return pd.DataFrame()
    g = won.groupby("tier").final_discount_pct.agg(["count", "min", "max", "mean"]).reset_index()
    g["spread"] = g["max"] - g["min"]
    g["flag"] = g["spread"].map(lambda s: "Review" if s > max_spread else "OK")
    return g.round(1)
