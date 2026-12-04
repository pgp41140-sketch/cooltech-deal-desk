"""Margin Guard Agent: is this offer still profitable and within policy?

All checks are plain Python. The RAG is used only to quote the exact policy text
behind each decision, so the explanation always matches the rulebook.
Decision: APPROVE / ESCALATE / BLOCK (BLOCK beats ESCALATE beats APPROVE).
"""
from typing import List

from app.schemas import Offer
from app.tools import data_loader as dl
from app.tools.pricing_calc import (DealPricing, format_inr, price_offer,
                                    spares_basket_list_value_per_year, SPARES_MAX_DISCOUNT_PCT)
from app.tools.rag import get_policy_rag

ONE_CRORE = 1_00_00_000
BLENDED_MIN = 22.0
BUNDLE_LINE_FLOOR = 12.0
SLOW_PAYER_DAYS = 60
MAX_STRATEGIST_RETRIES = 3


# Equipment discount authority by AMC term (POL-3.1 / 3.2 / 3.3).
DISCOUNT_LIMITS = {0: (5.0, "POL-3.1"), 3: (10.0, "POL-3.2"), 5: (12.0, "POL-3.3")}


def equipment_discount_limit(offer: Offer) -> tuple[float, str]:
    years = offer.amc.years if offer.amc else 0
    return DISCOUNT_LIMITS[5 if years >= 5 else 3 if years >= 3 else 0]


def check_offer(offer: Offer) -> dict:
    cust = dl.customer(offer.customer_id)
    deal: DealPricing = price_offer(offer)
    findings: List[dict] = []

    def add(severity, rule_id, message):
        findings.append({"severity": severity, "rule_id": rule_id, "message": message})

    bundle = bool(offer.amc or offer.spares_contract)
    amc_years = offer.amc.years if offer.amc else 0
    slow_payer = cust["avg_days_to_pay"] > SLOW_PAYER_DAYS

    # --- Equipment discounts and line margins ---
    limit, limit_rule = equipment_discount_limit(offer)
    for l in [l for l in deal.lines if l.kind == "equipment"]:
        if l.discount_pct > 15:
            add("block", "POL-3.5", f"{l.description}: {l.discount_pct:g}% off is above the 15% hard limit.")
        elif l.discount_pct > limit:
            add("escalate", "POL-3.4", f"{l.description}: {l.discount_pct:g}% off is above the {limit:g}% "
                                       f"deal-desk limit ({limit_rule}); Sales Head approval needed.")
        if bundle and l.margin_pct < BUNDLE_LINE_FLOOR:
            add("block", "POL-2.6", f"{l.description}: margin {l.margin_pct:.1f}% is below the 12% hard floor.")
        elif not bundle and l.margin_pct < l.min_margin_pct:
            add("block", "POL-2.1", f"{l.description}: margin {l.margin_pct:.1f}% is below the "
                                    f"{l.min_margin_pct:g}% equipment minimum.")

    # --- Installation, training, warranty ---
    if offer.free_installation and amc_years < 3:
        add("block", "POL-6.2", "Free installation is only allowed with an AMC of 3 years or more.")
    for l in [l for l in deal.lines if l.kind == "installation" and l.revenue > 0]:
        if l.margin_pct < l.min_margin_pct - 1e-9:
            add("block", "POL-2.3", f"Installation margin {l.margin_pct:.1f}% is below {l.min_margin_pct:g}%.")
    if offer.free_training_days > 1 or (offer.free_training_days and deal.tcv < 25_00_000):
        add("block", "POL-6.3", "Free training is limited to 1 day on deals of ₹25 lakh or more.")
    if offer.warranty_extension_months:
        ok_amc = offer.amc and offer.amc.tier in ("Comprehensive", "Premium") and amc_years >= 3
        if not ok_amc or offer.warranty_extension_months > 12:
            add("escalate", "POL-9.2", "Warranty extension beyond what POL-9.2 allows needs approval.")

    # --- AMC ---
    for l in [l for l in deal.lines if l.kind == "amc"]:
        if l.margin_pct < l.min_margin_pct:
            add("block", "POL-2.4", f"{l.description}: margin {l.margin_pct:.1f}% is below the 20% AMC minimum.")
    if offer.amc:
        if offer.amc.loyalty_discount_pct > 3 or (offer.amc.loyalty_discount_pct and not offer.amc.is_renewal):
            add("block", "POL-4.4", "Loyalty discount is max 3% and only for renewals.")
        if offer.amc.escalation_pct > 5:
            add("block", "POL-10.1", f"Yearly escalation of {offer.amc.escalation_pct:g}% is above the 5% cap.")

    # --- Spares contract ---
    if offer.spares_contract:
        sc = offer.spares_contract
        if sc.discount_pct > SPARES_MAX_DISCOUNT_PCT[sc.years]:
            add("block", "POL-5.1", f"{sc.discount_pct:g}% off a {sc.years}-year spares contract is above the "
                                    f"{SPARES_MAX_DISCOUNT_PCT[sc.years]}% limit.")
        if spares_basket_list_value_per_year(offer) < 1_00_000:
            add("block", "POL-5.3", "Spares basket is below the ₹1,00,000 per year minimum.")
        if any(b.item_id == "SP-R134A" for b in sc.basket) and sc.discount_pct:
            add("info", "POL-5.2", "Refrigerant was kept at list price inside the spares contract.")
        for l in [l for l in deal.lines if l.kind == "spares"]:
            if l.margin_pct < l.min_margin_pct:
                add("block", "POL-2.2", f"{l.description}: margin {l.margin_pct:.1f}% is below 25%.")

    # --- Blended margin ---
    if bundle and deal.blended_margin_pct < BLENDED_MIN:
        add("block", "POL-2.5", f"Blended margin {deal.blended_margin_pct:.1f}% is below the {BLENDED_MIN:g}% minimum.")

    # --- Payment terms and milestones ---
    t = offer.payment_terms_days
    if t > 60:
        add("block", "POL-7.4", f"Net {t} is never allowed (max Net 60).")
    elif slow_payer and t > 30:
        add("block", "POL-7.5", f"Slow payer (avg {cust['avg_days_to_pay']} days): Net 30 only.")
    elif t > 45:
        if deal.tcv >= 50_00_000 and cust["payment_behaviour"] == "prompt":
            add("escalate", "POL-7.3", f"Net {t} needs Finance approval.")
        else:
            add("block", "POL-7.3", f"Net {t} needs a TCV of ₹50 lakh+ and a prompt payer.")
    elif t > 30 and amc_years < 3:
        add("block", "POL-7.2", f"Net {t} is only allowed with an AMC of 3 years or more.")
    m = offer.milestones
    if offer.equipment:
        if abs(m.advance_pct + m.on_delivery_pct + m.after_commissioning_pct - 100) > 0.01:
            add("block", "POL-8.1", "Payment milestones must add up to 100%.")
        if m.advance_pct < 20:
            add("block", "POL-8.2", f"Advance of {m.advance_pct:g}% is below the 20% minimum.")
        if slow_payer and m.advance_pct < 30:
            add("block", "POL-7.5", "Slow payers must pay at least 30% in advance.")
        if m.after_commissioning_pct > 10:
            add("block", "POL-8.3", "No more than 10% may be held until after commissioning.")

    # --- SLA penalty ---
    if offer.sla_penalty_cap_pct is not None and offer.sla_penalty_cap_pct > 5:
        add("block", "POL-11.1", f"SLA penalty cap of {offer.sla_penalty_cap_pct:g}% is above 5%.")

    # --- Deal size ---
    if deal.tcv > ONE_CRORE:
        add("escalate", "POL-1.2", f"TCV {format_inr(deal.tcv)} is above ₹1 crore; Sales Head must sign off.")

    severities = {f["severity"] for f in findings}
    decision = "BLOCK" if "block" in severities else "ESCALATE" if "escalate" in severities else "APPROVE"

    if decision == "APPROVE":
        passed = [limit_rule, "POL-2.5" if bundle else "POL-2.1", "POL-1.1"]
        if t > 30:
            passed.append("POL-7.2")
        for r in passed:
            add("pass", r, "Rule met.")

    rule_ids = [f["rule_id"] for f in findings]
    return {
        "decision": decision,
        "findings": findings,
        "rule_ids": list(dict.fromkeys(rule_ids)),
        "citations": get_policy_rag().cite(rule_ids),
        "pricing": deal.to_dict(),
        "tcv": round(deal.tcv, 2),
        "blended_margin_pct": round(deal.blended_margin_pct, 2),
        "summary": f"{decision}: TCV {format_inr(deal.tcv)}, blended margin {deal.blended_margin_pct:.1f}%. "
                   + "; ".join(f["message"] for f in findings if f["severity"] in ("block", "escalate")),
    }


# ---------------- LangGraph node + routing ----------------

def margin_guard_node(state: dict) -> dict:
    offer = Offer(**state["proposed_offer"])
    verdict = dl.plain(check_offer(offer))
    retries = state.get("retries", 0) + (1 if verdict["decision"] == "BLOCK" else 0)
    return {
        "margin_check": verdict,
        "blended_margin": verdict["blended_margin_pct"],
        "retries": retries,
        "audit_log": [{"agent": "margin_guard", "event": verdict["decision"],
                       "rule_ids": verdict["rule_ids"], "summary": verdict["summary"]}],
    }


def route_after_margin_guard(state: dict) -> str:
    decision = state["margin_check"]["decision"]
    if decision == "APPROVE":
        return "send_offer"
    esc = {f["rule_id"] for f in state["margin_check"]["findings"] if f["severity"] == "escalate"}
    if decision == "ESCALATE" and esc <= {"POL-1.2"} | set(state.get("approved_escalations") or []):
        return "send_offer"     # deal size is approved once, on the final accepted value (manager_review)
    if decision == "ESCALATE" or state.get("retries", 0) >= MAX_STRATEGIST_RETRIES:
        return "human_approval"
    return "strategist"
