"""Competitor Pricing Agent: what does the market say?

Plain Python over competitors.csv. It does three jobs:
1. Benchmark: compare our equipment and AMC prices with each competitor's
   usual price (list minus their typical discount) and their best price
   (list minus the deepest discount we have seen from them).
2. Judge buyer claims: "Voltas offered 20% below your list" is compared
   with what that competitor realistically quotes.
       claimed price >= their typical price        -> plausible
       claimed price >= their best price           -> possible (ask for the written quote)
       claimed price >= 95% of their best price    -> stretch
       otherwise                                   -> unlikely (probably a bluff)
3. Differentiators: facts where CoolTech is better (response time, spares
   lead time, warranty), so the Strategist can hold price without
   criticising anyone (POL-12.1).
"""
from typing import Dict, List, Optional

from app.tools import data_loader as dl
from app.tools.pricing_calc import format_inr

AMC_IDS = {"AMC-BASIC": "Basic", "AMC-COMP": "Comprehensive", "AMC-PREM": "Premium"}
STRETCH_TOLERANCE = 0.95


def _comp_rows() -> Dict[str, Dict[str, dict]]:
    """{competitor: {item_id: row}} skipping items they do not sell."""
    out: Dict[str, Dict[str, dict]] = {}
    for r in dl.competitors().to_dict("records"):
        if r["list_price"] == r["list_price"]:  # not NaN
            out.setdefault(r["competitor"], {})[r["item_id"]] = r
    return out


def _match_competitor(name: str) -> Optional[str]:
    for comp in dl.competitors()["competitor"].unique():
        if comp.lower().replace(" ", "") == (name or "").lower().replace(" ", ""):
            return comp
    return None


def _typical(r: dict) -> float:
    return r["list_price"] * (1 - r["typical_discount_pct"] / 100)


def _best(r: dict) -> float:
    return r["list_price"] * (1 - r["max_discount_pct"] / 100)


def benchmark_equipment(lines: List[dict], requested_discount_pct: float = 0) -> List[dict]:
    eq, comps = dl.equipment(), _comp_rows()
    out = []
    for l in lines:
        item = l["item_id"]
        our_list = float(eq.loc[item, "list_price"])
        disc = l.get("discount_pct") or requested_discount_pct or 0
        per_comp = []
        for comp, items in comps.items():
            if item in items:
                r = items[item]
                per_comp.append({
                    "competitor": comp,
                    "typical_price": round(_typical(r)), "best_price": round(_best(r)),
                    "typical_pct_below_our_list": round((1 - _typical(r) / our_list) * 100, 1),
                    "best_pct_below_our_list": round((1 - _best(r) / our_list) * 100, 1),
                })
        avg_typical = sum(p["typical_price"] for p in per_comp) / len(per_comp)
        premium_pct = (our_list / avg_typical - 1) * 100
        if premium_pct <= 0:
            position = "hold"
        elif premium_pct <= 8:
            position = "hold_premium"
        else:
            position = "match_within_limits"
        out.append({
            "item_id": item, "name": eq.loc[item, "name"], "qty": l["qty"],
            "our_list": our_list,
            "our_price_at_requested_discount": round(our_list * (1 - disc / 100)),
            "market_avg_typical": round(avg_typical),
            "market_low_best": min(p["best_price"] for p in per_comp),
            "our_premium_vs_market_pct": round(premium_pct, 1),
            "position": position,
            "competitors": per_comp,
        })
    return out


def benchmark_amc() -> List[dict]:
    svc, comps = dl.services(), _comp_rows()
    out = []
    for sid, tier in AMC_IDS.items():
        ours = float(svc.loc[sid, "list_rate"])
        rows = [{"competitor": c, "rate_per_tr": float(_typical(items[sid])),
                 "response_hours": float(items[sid]["response_hours"])}
                for c, items in comps.items() if sid in items]
        out.append({
            "tier": tier, "our_rate_per_tr": ours, "our_response_hours": float(svc.loc[sid, "response_hours"]),
            "market_avg_rate": round(sum(r["rate_per_tr"] for r in rows) / len(rows)),
            "competitors": rows,
        })
    return out


def judge_claim(claim: dict, lines: List[dict]) -> dict:
    eq = dl.equipment()
    comp = _match_competitor(claim.get("competitor", ""))
    base = {"competitor": claim.get("competitor"), "claim": claim}
    if not comp:
        return {**base, "verdict": "unverifiable",
                "reason": "We have no price data for this competitor. Ask for a written quote (POL-12.2).",
                "recommendation": "hold_price"}
    items = _comp_rows()[comp]
    scope = [l for l in lines if not claim.get("item_id") or l["item_id"] == claim["item_id"]]
    if not scope and claim.get("item_id"):
        scope = [{"item_id": claim["item_id"], "qty": 1}]
    missing = [l["item_id"] for l in scope if l["item_id"] not in items]
    if missing:
        return {**base, "competitor": comp, "verdict": "unverifiable",
                "reason": f"{comp} does not offer {', '.join(missing)} in our data.",
                "recommendation": "hold_price"}

    our_list = sum(eq.loc[l["item_id"], "list_price"] * l["qty"] for l in scope)
    typical = sum(_typical(items[l["item_id"]]) * l["qty"] for l in scope)
    best = sum(_best(items[l["item_id"]]) * l["qty"] for l in scope)
    typical_pct = (1 - typical / our_list) * 100
    best_pct = (1 - best / our_list) * 100
    if claim.get("claimed_price") is None and not claim.get("claimed_pct_below_our_list"):
        # NG-6.4: "Blue Star is cheaper" with no number cannot justify any concession
        return {**base, "competitor": comp, "verdict": "unverifiable", "recommendation": "ask_for_written_quote",
                "reason": f"No price given. {comp} usually quotes about {typical_pct:.1f}% below our list "
                          f"(best seen {best_pct:.1f}%). Ask for the written quote.",
                "competitor_typical_pct_below_our_list": round(typical_pct, 1),
                "competitor_best_pct_below_our_list": round(best_pct, 1),
                "competitor_typical_price": round(typical), "competitor_best_price": round(best)}
    if claim.get("claimed_price") is not None:
        implied = float(claim["claimed_price"])
    else:
        implied = our_list * (1 - (claim.get("claimed_pct_below_our_list") or 0) / 100)
    claimed_pct = (1 - implied / our_list) * 100
    if implied >= typical:
        verdict, rec = "plausible", "match_within_limits"
        reason = f"{comp} usually quotes about {typical_pct:.1f}% below our list, so {claimed_pct:.1f}% is believable."
    elif implied >= best:
        verdict, rec = "possible", "ask_for_written_quote"
        reason = (f"{claimed_pct:.1f}% below our list is at the edge of {comp}'s deepest discounts "
                  f"(best seen {best_pct:.1f}%). Ask for the written quote before reacting.")
    elif implied >= best * STRETCH_TOLERANCE:
        verdict, rec = "stretch", "hold_price"
        reason = (f"{claimed_pct:.1f}% is just beyond anything seen from {comp} (best {best_pct:.1f}%). "
                  f"Hold price and lead with differentiators.")
    else:
        verdict, rec = "unlikely", "hold_price"
        reason = (f"{claimed_pct:.1f}% below our list is well beyond {comp}'s usual {typical_pct:.1f}% "
                  f"and best-ever {best_pct:.1f}%. Likely a bluff (POL-12.2).")
    return {**base, "competitor": comp, "verdict": verdict, "recommendation": rec, "reason": reason,
            "claimed_pct_below_our_list": round(claimed_pct, 1),
            "competitor_typical_pct_below_our_list": round(typical_pct, 1),
            "competitor_best_pct_below_our_list": round(best_pct, 1),
            "implied_price": round(implied), "competitor_typical_price": round(typical),
            "competitor_best_price": round(best)}


def differentiators(against: Optional[List[str]] = None) -> tuple[List[str], List[str]]:
    """Facts only (POL-12.1). Returns (our advantages, watch-outs where a competitor is better)."""
    eq, sp, svc, comps = dl.equipment(), dl.spares(), dl.services(), _comp_rows()
    our_warranty = int(eq["warranty_months"].max())
    our_spares_days = int(sp["lead_days"].max())
    pros, cons = [], []
    for comp in against or list(comps):
        items = comps.get(comp, {})
        for sid, tier in AMC_IDS.items():
            ours = float(svc.loc[sid, "response_hours"])
            if sid not in items:
                pros.append(f"{tier} AMC: we offer it ({ours:g}-hour response); {comp} does not.")
                continue
            theirs = float(items[sid]["response_hours"])
            if ours < theirs:
                pros.append(f"{tier} AMC response {ours:g} h vs {comp} {theirs:g} h.")
            elif ours > theirs:
                cons.append(f"{tier} AMC: {comp} responds in {theirs:g} h vs our {ours:g} h.")
        lead = [r["spares_lead_days"] for r in items.values() if r["spares_lead_days"] == r["spares_lead_days"]]
        if lead and our_spares_days < max(lead):
            pros.append(f"Spares delivered in up to {our_spares_days} days vs {comp} {int(max(lead))} days.")
        warr = [r["warranty_months"] for r in items.values() if r["warranty_months"] == r["warranty_months"]]
        if warr and max(warr) > our_warranty:
            cons.append(f"{comp} gives {int(max(warr))}-month warranty vs our {our_warranty}; "
                        f"we can match with a 3-year Comprehensive AMC (POL-9.2).")
    pros.append("Resident technician option (Premium AMC) and parts-included Comprehensive cover.")
    return pros, cons


def build_market_brief(buyer_request: dict) -> dict:
    lines = buyer_request.get("equipment", [])
    disc = buyer_request.get("requested_discount_pct", 0) or 0
    eq_bench = benchmark_equipment(lines, disc) if lines else []
    claims = [judge_claim(c, lines) for c in buyer_request.get("competitor_claims", [])]
    named = list(dict.fromkeys(m for c in claims if (m := _match_competitor(c["competitor"] or ""))))
    pros, cons = differentiators(named or None)

    if eq_bench:
        total = sum(b["our_list"] * b["qty"] for b in eq_bench)
        premium = sum(b["our_premium_vs_market_pct"] * b["our_list"] * b["qty"] for b in eq_bench) / total
        band = [min(p["typical_pct_below_our_list"] for b in eq_bench for p in b["competitors"]),
                max(p["typical_pct_below_our_list"] for b in eq_bench for p in b["competitors"])]
    else:
        premium, band = 0.0, [0.0, 0.0]
    if any(c["verdict"] == "plausible" for c in claims):
        position = "match_within_limits"
    elif premium <= 0:
        position = "hold"
    elif premium <= 8:
        position = "hold_premium"
    else:
        position = "match_within_limits"

    parts = []
    if eq_bench:
        parts.append(f"Competitors usually quote {band[0]:g}–{band[1]:g}% below our list for this order; "
                     f"we sit {premium:.1f}% above the market average.")
    for c in claims:
        parts.append(f"Claim from {c['competitor']}: {c['verdict']}. {c['reason']}")
    if pros:
        parts.append("Lead with: " + " ".join(pros[:2]))
    parts.append(f"Recommended position: {position.replace('_', ' ')}.")

    return {
        "equipment_benchmark": eq_bench,
        "amc_benchmark": benchmark_amc(),
        "claim_assessments": claims,
        "market_discount_band_pct": band,
        "our_premium_vs_market_pct": round(premium, 1),
        "differentiators": pros,
        "watch_outs": cons,
        "recommended_position": position,
        "summary": " ".join(parts),
    }


def competitor_pricing_node(state: dict) -> dict:
    """LangGraph node."""
    brief = dl.plain(build_market_brief(state.get("buyer_request") or {}))
    return {
        "market_brief": brief,
        "audit_log": [{"agent": "competitor_pricing", "event": "benchmarked",
                       "position": brief["recommended_position"],
                       "claims": [(c["competitor"], c["verdict"]) for c in brief["claim_assessments"]],
                       "summary": brief["summary"]}],
    }
