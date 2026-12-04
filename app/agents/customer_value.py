"""Customer Value Agent: who is this buyer, and how much are they worth?

Everything here is plain Python over customers.csv, so the numbers are exact
and repeatable. The output is a "customer value profile" the Strategist reads.

Lifetime contract value (LCV), 5-year view:
    recurring per year   = current AMC value per year + spares spend per year
    repeat equipment/yr  = equipment bought in the last 3 years / 3
    LCV = this deal (at list) + 5 x retention x (recurring + repeat equipment)
    retention: churn low 0.9, medium 0.75, high 0.5

Tier from LCV: strategic >= ₹1.5 crore, growth >= ₹60 lakh, else transactional.

Justified discount ceiling (POL-13.4: from value, not from pressure):
    base by tier: strategic 12%, growth 9%, transactional 5%
    prompt payer +1, slow payer -2, high churn risk on a non-transactional account +1
    then capped by the policy limit for the AMC term (POL-3.1/3.2/3.3: 5% / 10% / 12%)
"""
from datetime import date
from typing import Optional

from app.agents import margin_guard as mg
from app.tools import data_loader as dl
from app.tools.pricing_calc import AMC_TIER_TO_ID, format_inr

HORIZON_YEARS = 5
RETENTION = {"low": 0.9, "medium": 0.75, "high": 0.5}
TIER_BASE_CEILING = {"strategic": 12.0, "growth": 9.0, "transactional": 5.0}
PAY_PHRASE = {"prompt": "pays promptly", "average": "average payer", "slow": "pays slowly"}
UPTIME_INDUSTRIES = {"pharma", "data_centre", "hospital", "electronics", "cold_chain"}


def _tier(lcv: float) -> str:
    if lcv >= 1_50_00_000:
        return "strategic"
    if lcv >= 60_00_000:
        return "growth"
    return "transactional"


def _this_deal_list_value(buyer_request: dict) -> float:
    eq = dl.equipment()
    return float(sum(eq.loc[l["item_id"], "list_price"] * l["qty"]
                     for l in buyer_request.get("equipment", []) if l["item_id"] in eq.index))


def _unknown_customer(customer_id: str, buyer_request: dict) -> dict:
    deal = _this_deal_list_value(buyer_request)
    return {
        "customer_id": customer_id, "name": "Unknown prospect", "known_customer": False,
        "tier": "transactional", "lifetime_contract_value": deal,
        "justified_discount_ceiling_pct": 3.0,
        "ceiling_by_amc_term": {0: 3.0, 3: 3.0, 5: 3.0},
        "ceiling_reasons": ["No purchase or payment history: start conservative (POL-13.4)."],
        "bargaining_chips": ["Ask for 30% advance (POL-8.1) and propose a 3-year AMC."],
        "churn_risk": "unknown", "payment": {"behaviour": "unknown", "slow_payer": False},
        "summary": f"{customer_id}: not in CRM. Treat as transactional; ceiling 3%.",
    }


def build_profile(customer_id: str, buyer_request: Optional[dict] = None,
                  today: Optional[date] = None) -> dict:
    buyer_request = buyer_request or {}
    today = today or date.today()
    try:
        c = dl.customer(customer_id)
    except KeyError:
        return _unknown_customer(customer_id, buyer_request)

    svc = dl.services()
    has_amc = isinstance(c["current_amc"], str) and c["current_amc"] != "None"
    amc_annual = float(svc.loc[AMC_TIER_TO_ID[c["current_amc"]], "list_rate"] * c["amc_tr"]) if has_amc else 0.0

    this_deal = _this_deal_list_value(buyer_request)
    recurring = amc_annual + float(c["annual_spares_spend"])
    repeat_equipment = float(c["equipment_revenue_last_3y"]) / 3
    retention = RETENTION[c["churn_risk"]]
    lcv = this_deal + HORIZON_YEARS * retention * (recurring + repeat_equipment)
    tier = _tier(lcv)

    # ---- justified discount ceiling ----
    ceiling = TIER_BASE_CEILING[tier]
    reasons = [f"{tier.title()} account (LCV {format_inr(lcv)}): base ceiling {ceiling:g}%."]
    slow = c["avg_days_to_pay"] > 60
    if c["payment_behaviour"] == "prompt":
        ceiling += 1
        reasons.append(f"Pays promptly (avg {c['avg_days_to_pay']} days): +1%.")
    elif slow:
        ceiling -= 2
        reasons.append(f"Slow payer (avg {c['avg_days_to_pay']} days): -2%.")
    if c["churn_risk"] == "high" and tier != "transactional":
        ceiling += 1
        reasons.append("High churn risk on a valuable account: +1% to retain.")
    ceiling = max(ceiling, 0.0)
    by_term = {}
    for years, (limit, rule) in mg.DISCOUNT_LIMITS.items():
        by_term[years] = min(ceiling, limit)
    wanted = buyer_request.get("wants_amc_years") or 0
    term_key = 5 if wanted >= 5 else 3 if wanted >= 3 else 0
    if term_key == 0 and by_term[3] > by_term[0]:
        reasons.append(f"Without an AMC the policy caps equipment discount at {mg.DISCOUNT_LIMITS[0][0]:g}% (POL-3.1); "
                       f"a 3-year AMC lifts the ceiling to {by_term[3]:g}% (POL-3.2).")
    justified = by_term[term_key]

    # ---- what the buyer values ----
    values = [c["primary_value"]]
    if c["industry"] in UPTIME_INDUSTRIES and "uptime" not in values:
        values.append("uptime")

    # ---- bargaining chips (things to trade instead of discount) ----
    chips = []
    if not has_amc:
        chips.append(f"No AMC on {c['installed_base_tr']:g} TR installed base: offer a 3-year "
                     f"Comprehensive AMC, which unlocks up to 10% equipment discount (POL-3.2) "
                     f"and free installation (POL-6.2).")
    elif c["current_amc"] == "Basic":
        chips.append("On AMC Basic: offer an upgrade to Comprehensive (parts included, 8-hour response).")
    if has_amc and isinstance(c["amc_expiry"], str):
        days_left = (date.fromisoformat(c["amc_expiry"]) - today).days
        if 0 <= days_left <= 180:
            chips.append(f"AMC expires in {days_left} days: early renewal with up to 3% loyalty discount (POL-4.4).")
    if c["annual_spares_spend"] >= 1_00_000:
        chips.append(f"Spends {format_inr(c['annual_spares_spend'])}/yr on spares: offer a 2-year "
                     f"spares rate contract at up to 8% off (POL-5.1), refrigerant at list (POL-5.2).")
    if "uptime" in values:
        chips.append("Values uptime: sell the faster SLA (Comprehensive 8-hour, Premium 4-hour) rather than price.")
    if "payment_terms" in values and not slow:
        chips.append("Wants credit: Net 45 is possible with a 3-year AMC (POL-7.2) instead of extra discount.")
    if this_deal >= 25_00_000:
        chips.append("Deal is ₹25 lakh+: one free day of operator training is allowed (POL-6.3).")

    profile = {
        "customer_id": customer_id, "name": c["name"], "known_customer": True,
        "industry": c["industry"], "city": c["city"], "years_as_customer": int(c["years_as_customer"]),
        "tier": tier,
        "lifetime_contract_value": round(lcv),
        "lcv_breakdown": {
            "this_deal_at_list": this_deal, "recurring_per_year": recurring,
            "repeat_equipment_per_year": round(repeat_equipment), "retention_factor": retention,
            "horizon_years": HORIZON_YEARS},
        "installed_base": {
            "tr": float(c["installed_base_tr"]), "equipment": c["installed_equipment"],
            "current_amc": c["current_amc"] if has_amc else None, "amc_tr": float(c["amc_tr"]),
            "amc_expiry": c["amc_expiry"] if has_amc else None, "amc_annual_value": amc_annual},
        "payment": {"behaviour": c["payment_behaviour"], "avg_days_to_pay": int(c["avg_days_to_pay"]),
                    "slow_payer": slow},
        "churn_risk": c["churn_risk"],
        "values": values,
        "justified_discount_ceiling_pct": justified,
        "ceiling_by_amc_term": by_term,
        "ceiling_reasons": reasons,
        "bargaining_chips": chips,
    }
    profile["summary"] = (
        f"{c['name']}: {tier} account, LCV {format_inr(lcv)}, values {', '.join(values)}, "
        f"{PAY_PHRASE[c['payment_behaviour']]}, churn risk {c['churn_risk']}. "
        f"Justified equipment discount up to {justified:g}%"
        + ("" if term_key else f" ({by_term[3]:g}% with a 3-year AMC, {by_term[5]:g}% with 5-year)") + ".")
    return profile


def customer_value_node(state: dict) -> dict:
    """LangGraph node."""
    req = state.get("buyer_request") or {}
    cid = req.get("customer_id") or state["customer_id"]
    profile = dl.plain(build_profile(cid, req))
    return {
        "customer_profile": profile,
        "audit_log": [{"agent": "customer_value", "event": "profiled",
                       "tier": profile["tier"], "ceiling_pct": profile["justified_discount_ceiling_pct"],
                       "summary": profile["summary"]}],
    }
