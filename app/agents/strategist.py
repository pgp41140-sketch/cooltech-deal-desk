"""Deal Strategist: what do we offer next, and how do we convince the buyer?

Split of work (so the LLM can never break the maths):
- CODE builds give-get packages from the other agents' briefs and pre-checks every
  package with Margin Guard. It follows a concession plan:
    * equipment discount moves up in at most 2 steps: 70% -> 85% -> 100%
      of the customer's justified ceiling (never past it, never more than asked)
    * every round from round 2 adds ONE new non-price "give", chosen by what the
      buyer values (free training, warranty extension, better spares rate,
      Net 45, lower advance)
    * when nothing is left to give, the offer is marked "best and final"
- The message to the buyer changes every round: what improved since the last
  offer, the total value in rupees, why the package suits this buyer, and a
  closing line. The LLM (if configured) may write this message instead, but an
  output check rejects anything that leaks costs/margins or invents numbers.
"""
import re
from difflib import SequenceMatcher
from typing import List, Optional

from pydantic import BaseModel, Field

from app import guardrails as G
from app.agents.margin_guard import check_offer
from app.llm import load_prompt, structured_call
from app.schemas import AMCTerms, EquipmentLine, Milestones, Offer, SparesBasketItem, SparesContract
from app.tools import data_loader as dl
from app.tools.pricing_calc import amc_annual_rate, format_inr, price_offer

# Escalations the Strategist may still propose: only deal size (a human signs off on big deals).
ESCALATION_OK = {"POL-1.2"}

# Spares basket per 100 TR covered, per year (list value ₹2,10,000)
BASKET_PER_100TR = {"SP-FILTER": 14, "SP-EXPVALVE": 3, "SP-FANMOTOR": 6}
SPARES_YEARS, SPARES_START_DISC, SPARES_BEST_DISC = 2, 5, 8
LADDER = [0.70, 0.85, 1.00]                  # share of the justified ceiling: opening + at most 2 increases (NG-2.11)
TRAINING_WORTH = 25_000                      # list price of one training day
WARRANTY_WORTH_PCT = 2.0                     # buyer-facing worth of 12 extra months, % of equipment list
LEAK_WORDS = re.compile(r"\b(margin|margins|cost price|our cost|floor price|unit cost|POL-\d)", re.I)

# Non-price gives, in the order we offer them, by what the buyer values most
GIVE_ORDER = {
    "price":         ["spares8", "training", "warranty", "spares3yr", "advance20", "net45"],
    "uptime":        ["warranty", "training", "spares8", "spares3yr", "advance20", "net45"],
    "payment_terms": ["net45", "advance20", "training", "spares8", "spares3yr", "warranty"],
    "support":       ["training", "warranty", "spares8", "spares3yr", "advance20", "net45"],
}


def _round_half(x: float) -> float:
    return round(x * 2) / 2


def _covered_tr(profile: dict, equipment: List[dict]) -> float:
    eq = dl.equipment()
    installed = profile.get("installed_base", {}).get("tr", 0) or 0
    if installed:
        return float(installed)
    # new site: cover the cooling capacity being bought (cooling towers only reject heat)
    new_tr = sum(eq.loc[l["item_id"], "capacity_tr"] * l["qty"] for l in equipment
                 if l["item_id"] in eq.index and l["item_id"] != "EQ-CT-150")
    return float(max(new_tr, 10))


def _amc_tier(profile: dict) -> str:
    if profile.get("industry") == "data_centre" or (profile.get("installed_base", {}).get("current_amc") == "Premium"):
        return "Premium"
    return "Comprehensive"


def _basket(tr: float) -> List[SparesBasketItem]:
    k = tr / 100
    return [SparesBasketItem(item_id=i, qty_per_year=max(1, round(q * k))) for i, q in BASKET_PER_100TR.items()]


def target_discount(ceiling: float, offers_made: int, requested: float, plausible_claim: bool,
                    retries: int = 0, manager_rejected: int = 0) -> float:
    """Concession ladder in shrinking steps. Never past the ceiling, never more than the buyer asked for."""
    frac = LADDER[min(offers_made, len(LADDER) - 1)]
    if plausible_claim:                       # a believable competitor quote moves us faster (POL-12.3)
        frac = max(frac, LADDER[min(offers_made + 1, len(LADDER) - 1)])
    if not requested:                         # NG-2.10: no discount unless the buyer asked for one
        return 0.0
    step = min(ceiling, _round_half(ceiling * frac)) - retries - manager_rejected
    step = min(step, requested)
    return max(0.0, float(step))


def _acceptable(v: dict) -> bool:
    if v["decision"] == "APPROVE":
        return True
    esc = {f["rule_id"] for f in v["findings"] if f["severity"] == "escalate"}
    return v["decision"] == "ESCALATE" and esc <= ESCALATION_OK


def give_order(profile: dict, req: dict) -> List[str]:
    order = list(GIVE_ORDER.get((profile.get("values") or ["price"])[0], GIVE_ORDER["price"]))
    if (req.get("payment_terms_days") or 30) > 30 and "net45" in order:   # they asked for credit: move it up
        order.remove("net45")
        order.insert(0 if order[0] == "advance20" else 1, "net45")
    return order


def _apply_give(o: Offer, give: str, slow: bool, asked_terms: int) -> Optional[Offer]:
    """Return the offer with one more give added, or None if it doesn't apply."""
    if give == "spares8" and o.spares_contract and o.spares_contract.discount_pct < SPARES_BEST_DISC:
        return o.model_copy(update={"spares_contract": o.spares_contract.model_copy(
            update={"discount_pct": SPARES_BEST_DISC})})
    if give == "spares3yr" and o.spares_contract and o.spares_contract.years < 3 \
            and o.spares_contract.discount_pct >= SPARES_BEST_DISC:     # POL-5.1: 3 years at up to 10%
        return o.model_copy(update={"spares_contract": o.spares_contract.model_copy(
            update={"years": 3, "discount_pct": 10})})
    if give == "training" and not o.free_training_days:
        return o.model_copy(update={"free_training_days": 1})
    if give == "warranty" and not o.warranty_extension_months and o.amc and o.amc.tier != "Basic" \
            and o.amc.years >= 3:
        return o.model_copy(update={"warranty_extension_months": 12})
    if give == "net45" and asked_terms > 30 and o.payment_terms_days < 45 and not slow \
            and o.amc and o.amc.years >= 3:
        return o.model_copy(update={"payment_terms_days": 45})
    if give == "advance20" and o.equipment and not slow and o.milestones.advance_pct > 20:
        return o.model_copy(update={"milestones": Milestones(advance_pct=20, on_delivery_pct=70,
                                                             after_commissioning_pct=10)})
    return None


def _with_discount(o: Offer, d: float) -> Offer:
    return o.model_copy(update={"equipment": [l.model_copy(update={"discount_pct": d}) for l in o.equipment]})


def _settle(o: Offer) -> tuple[Optional[Offer], Optional[dict]]:
    """Step the discount down until Margin Guard accepts the package."""
    for _ in range(30):
        v = check_offer(o)
        if _acceptable(v):
            return o, v
        if not o.equipment or o.equipment[0].discount_pct <= 0:
            return None, None
        o = _with_discount(o, max(0.0, o.equipment[0].discount_pct - 0.5))
    return None, None


def build_packages(state: dict) -> List[dict]:
    req, profile, brief = state["buyer_request"], state["customer_profile"], state.get("market_brief", {})
    offers_made = len(state.get("offer_history", []))
    retries, rejected = state.get("retries", 0), state.get("manager_rejected", 0)
    plausible = any(c["verdict"] == "plausible" for c in brief.get("claim_assessments", []))
    slow = profile.get("payment", {}).get("slow_payer", False)
    requested = req.get("requested_discount_pct") or 0
    asked_terms = req.get("payment_terms_days") or 30
    equipment = req.get("equipment", [])
    by_term = {int(k): v for k, v in profile["ceiling_by_amc_term"].items()}
    tr = _covered_tr(profile, equipment)
    tier = _amc_tier(profile)
    cid = req["customer_id"]
    approved = []

    def lines(d):
        return [EquipmentLine(item_id=l["item_id"], qty=l["qty"], discount_pct=d) for l in equipment]

    def keep(label, o, gives=()):
        o, v = _settle(o)
        if o:
            approved.append({"label": label, "offer": o.model_dump(), "tcv": v["tcv"], "gives": list(gives),
                             "needs_signoff": v["decision"] == "ESCALATE",
                             "discount_pct": o.equipment[0].discount_pct if o.equipment else 0})

    if not equipment:  # service-only deal: AMC (renewal if they have one)
        renewal = bool(profile.get("installed_base", {}).get("current_amc"))
        keep("amc_renewal" if renewal else "amc_new",
             Offer(customer_id=cid, amc=AMCTerms(tier=tier, tr=tr, years=3, is_renewal=renewal,
                                                 loyalty_discount_pct=3 if renewal else 0),
                   payment_terms_days=45 if asked_terms > 30 and not slow else 30))
        return approved

    for years in (3, 5):
        d = target_discount(by_term[years], offers_made, requested, plausible, retries, rejected)
        o = Offer(customer_id=cid, equipment=lines(d), free_installation=True,
                  amc=AMCTerms(tier=tier, tr=tr, years=years),
                  spares_contract=SparesContract(years=SPARES_YEARS, discount_pct=SPARES_START_DISC,
                                                 basket=_basket(tr)),
                  payment_terms_days=30, milestones=Milestones())
        o, _ = _settle(o)
        if not o:
            continue
        gives = []
        for give in give_order(profile, req):           # one new give per round after the first
            if len(gives) >= offers_made:
                break
            nxt = _apply_give(o, give, slow, asked_terms)
            if nxt is not None and _acceptable(check_offer(nxt)):
                o, gives = nxt, gives + [give]
        keep(f"{years}yr_bundle", o, gives)

    d0 = target_discount(by_term[0], offers_made, requested, plausible, retries, rejected)
    keep("equipment_only", Offer(customer_id=cid, equipment=lines(d0), charge_installation=True,
                                 payment_terms_days=30))
    return approved


# ---------------- buyer-facing message ----------------

def describe(pkg: dict) -> dict:
    """Buyer-safe facts about a package (no costs, no margins)."""
    o = Offer(**pkg["offer"])
    deal = price_offer(o)
    eq_list = deal.equipment_list_value
    eq_net = sum(l.revenue for l in deal.lines if l.kind == "equipment")
    spares_list = sum(dl.spares().loc[l.item_id, "list_price"] * l.qty for l in deal.lines if l.kind == "spares")
    spares_net = sum(l.revenue for l in deal.lines if l.kind == "spares")
    facts = {"label": pkg["label"], "discount_pct": pkg["discount_pct"], "equipment_list": eq_list,
             "equipment_net": eq_net, "tcv": deal.tcv, "payment_terms_days": o.payment_terms_days,
             "advance_pct": o.milestones.advance_pct,
             "milestones": f"{o.milestones.advance_pct:g}/{o.milestones.on_delivery_pct:g}/"
                           f"{o.milestones.after_commissioning_pct:g}",
             "free_installation_worth": eq_list * 0.08 if o.free_installation else 0,
             "free_training_days": o.free_training_days,
             "warranty_extension_months": o.warranty_extension_months,
             "warranty_worth": eq_list * WARRANTY_WORTH_PCT / 100 if o.warranty_extension_months else 0,
             "spares_saving": spares_list - spares_net}
    if o.amc:
        svc = dl.services()
        sid = {"Basic": "AMC-BASIC", "Comprehensive": "AMC-COMP", "Premium": "AMC-PREM"}[o.amc.tier]
        facts["amc"] = {"tier": o.amc.tier, "tr": o.amc.tr, "years": o.amc.years,
                        "per_year": amc_annual_rate(o.amc.tier, o.amc.years, o.amc.loyalty_discount_pct) * o.amc.tr,
                        "response_hours": float(svc.loc[sid, "response_hours"])}
    if o.spares_contract:
        facts["spares"] = {"years": o.spares_contract.years, "discount_pct": o.spares_contract.discount_pct}
    facts["total_saving"] = (eq_list - eq_net) + facts["spares_saving"]
    facts["free_worth"] = (facts["free_installation_worth"] + TRAINING_WORTH * o.free_training_days
                           + facts["warranty_worth"])
    return facts


def changes_since(prev: Optional[dict], new: dict) -> List[str]:
    """Buyer-facing list of what improved compared with the last offer we sent."""
    if not prev:
        return []
    p, n = Offer(**prev), Offer(**new)
    out = []
    pd_ = p.equipment[0].discount_pct if p.equipment else 0
    nd = n.equipment[0].discount_pct if n.equipment else 0
    if nd > pd_:
        out.append(f"Equipment discount up from {pd_:g}% to {nd:g}%")
    if n.free_training_days > p.free_training_days:
        out.append(f"One day of free operator training for your team (worth {format_inr(TRAINING_WORTH)})")
    if n.warranty_extension_months > p.warranty_extension_months:
        out.append(f"Warranty extended by {n.warranty_extension_months} months at no charge")
    if n.spares_contract and p.spares_contract and n.spares_contract.discount_pct > p.spares_contract.discount_pct:
        out.append(f"Spares rate contract improved from {p.spares_contract.discount_pct:g}% to "
                   f"{n.spares_contract.discount_pct:g}% off")
    if n.spares_contract and p.spares_contract and n.spares_contract.years > p.spares_contract.years:
        out.append(f"Spares prices locked for {n.spares_contract.years} years instead of {p.spares_contract.years}")
    if n.payment_terms_days > p.payment_terms_days:
        out.append(f"Payment terms eased from Net {p.payment_terms_days} to Net {n.payment_terms_days}")
    if n.milestones.advance_pct < p.milestones.advance_pct:
        out.append(f"Advance reduced from {p.milestones.advance_pct:g}% to {n.milestones.advance_pct:g}%")
    return out


WHY_LINES = {
    "uptime": ["With {resp}-hour response and parts included, your plant keeps running while others wait for engineers.",
               "Our spares reach you within 3 days, so any breakdown is short and predictable.",
               "One team supplies, installs and maintains everything, so there is a single point of accountability."],
    "price": ["Locked spares prices protect you from price rises for the full contract.",
              "The AMC turns unpredictable repair bills into one fixed yearly cost.",
              "Compared with buying equipment, installation and service separately, this bundle costs you less overall."],
    "payment_terms": ["The milestone plan spreads your payments so cash flow stays comfortable.",
                      "You pay in stages as the work is delivered, not all upfront.",
                      "A fixed yearly AMC makes your maintenance budget easy to plan."],
    "support": ["Quarterly preventive visits and a dedicated engineer mean problems are caught early.",
                "Your team gets trained on the equipment, so small issues are handled in-house.",
                "One partner for supply, installation and service keeps things simple for you."],
}
OPENERS = [
    "I hear you on {ask:g}%. I've gone back to my team and improved the offer.",
    "I understand the pressure on your budget, so I've pushed further for you.",
    "Let me make one more move to help you close this.",
]
FINAL_OPENERS = [
    "I've taken this as far as I can within my approval limits, {name}.",
    "I understand you were hoping for {ask:g}%, {name}, and I have genuinely tried. The package below is already our strongest.",
    "{name}, rather than move on price again, let me remind you what this package protects for you.",
]
CLOSERS = ["Shall I send the formal quotation on this basis?",
           "If this works for you, we can lock these prices in today.",
           "Shall we lock these terms in and move to the purchase order?"]


def template_message(main: dict, alt: Optional[dict], req: dict, brief: dict, profile: dict,
                     offers_made: int = 0, changes: Optional[List[str]] = None, is_final: bool = False,
                     final_count: int = 0) -> str:
    f = describe(main)
    name = profile.get("name", "there")
    ask = req.get("requested_discount_pct") or 0
    if offers_made:            # NG-2.14: later rounds answer THIS message, not the first ask
        ask = G.current_ask(req)["discount_pct"] or 0
    d = f["discount_pct"]
    value = (profile.get("values") or ["price"])[0]
    out = []

    # 1. opener: reacts to where the buyer is now
    if offers_made == 0:
        if ask > d:
            out.append(f"Thank you for the opportunity, {name}. {ask:g}% on equipment alone is beyond what we can do, "
                       f"but here is a package that is worth more to you than a bigger discount:")
        else:
            out.append(f"Thank you, {name}. Here is our proposal:")
    elif is_final:
        idx = final_count % len(FINAL_OPENERS)
        if not ask and idx == 1:          # never "you were hoping for 0%"
            idx = 0
        out.append(FINAL_OPENERS[idx].format(name=name, ask=ask))
    elif ask and ask <= d:
        out.append(f"Good news, {name}: we can do the {ask:g}% you asked for.")
    elif ask and (req.get("asked_now") or {}).get("previous_discount_pct") not in (None, 0, ask):
        before = req["asked_now"]["previous_discount_pct"]
        out.append(f"Thank you for moving from {before:g}% to {ask:g}%, {name}. I've gone back to my team and "
                   f"improved the offer." if ask < before else f"I hear you on {ask:g}%, {name}. Here is what I can do.")
    elif ask:
        out.append(OPENERS[min(offers_made - 1, len(OPENERS) - 1)].format(ask=ask))
    else:
        out.append(OPENERS[1 + (offers_made % 2)].format(ask=ask))

    # 2. what changed since the last offer
    if changes:
        out.append("What's new in this offer:")
        out += [f"- {c}" for c in changes]

    # 3. the package: full list the first time, one compact line after that
    amc = f.get("amc")
    if offers_made == 0:
        if f["equipment_list"] and d:
            out.append(f"- {d:g}% off equipment: {format_inr(f['equipment_net'])} (list {format_inr(f['equipment_list'])})")
        elif f["equipment_list"]:
            out.append(f"- Equipment at {format_inr(f['equipment_net'])}")
        if f["free_installation_worth"]:
            out.append(f"- Free installation and commissioning (worth {format_inr(f['free_installation_worth'])})")
        if amc:
            out.append(f"- {amc['years']}-year {amc['tier']} AMC on {amc['tr']:g} TR: {format_inr(amc['per_year'])} "
                       f"per year, {amc['response_hours']:g}-hour response"
                       + (", parts included" if amc["tier"] != "Basic" else ""))
        if "spares" in f:
            out.append(f"- {f['spares']['years']}-year spares rate contract at {f['spares']['discount_pct']:g}% off, "
                       f"prices locked")
        out.append(f"- Payment: Net {f['payment_terms_days']}"
                   + (f", {f['milestones']} milestones" if f["equipment_list"] else ""))
        out.append(f"Total contract value: {format_inr(f['tcv'])}.")
    else:
        out.append(package_line(f))

    # 4. the value, in rupees
    if f["total_saving"] or f["free_worth"]:
        line = f"Altogether you save {format_inr(f['total_saving'])} against list prices"
        line += f", plus free services worth {format_inr(f['free_worth'])}." if f["free_worth"] else "."
        out.append(line)

    # 5. why it suits this buyer (rotates so it is never the same sentence twice, NG-2.9)
    why = WHY_LINES.get(value, WHY_LINES["price"])
    if is_final:   # holding on price: bring a fresh argument every round from the full list
        why = why + [w for k, ws in WHY_LINES.items() if k != value for w in ws]
        out.append(why[final_count % len(why)].format(resp=f"{amc['response_hours']:g}" if amc else "8"))
    else:
        out.append(why[offers_made % len(why)].format(resp=f"{amc['response_hours']:g}" if amc else "8"))

    # 6. competitor claim: answered politely, on facts (POL-12.1)
    claims = [c for c in brief.get("claim_assessments", []) if c["verdict"] != "plausible"]
    if claims and (offers_made == 0 or any(c["competitor"].lower() in (req.get("raw_text") or "").lower()
                                           for c in claims)):
        c = claims[0]
        tier = (amc or {}).get("tier", "")
        pros = [p for p in brief.get("differentiators", []) if f"{tier} AMC response" in p and c["competitor"] in p]
        extra = f" Worth comparing service too: {pros[0]}" if pros else ""
        out.append(f"On the {c['competitor']} comparison, we'd be glad to review a written quote like-for-like.{extra}")

    # 7. close
    if is_final:
        if alt and alt["discount_pct"] > d:
            out.append(f"One option remains: {alt['discount_pct']:g}% off equipment if you take a 5-year AMC instead.")
        out.append(["This is our best and final offer. If you still need more, I can set up a call with our Sales Head.",
                    "If it helps, I can arrange a call with our Sales Head this week to discuss it together.",
                    "I'd be sorry to lose this partnership over a small gap. Shall we close on these terms?"]
                   [(final_count + final_count // 12) % 3])
    else:
        if alt and alt["discount_pct"] > d and offers_made >= 1:
            out.append(f"If a lower upfront price matters most, we can do {alt['discount_pct']:g}% with a 5-year AMC.")
        out.append(CLOSERS[offers_made % len(CLOSERS)])
    return "\n".join(out)


def package_line(f: dict) -> str:
    """One exact, code-computed line describing the whole package (used under LLM-written text too)."""
    d, amc = f["discount_pct"], f.get("amc")
    parts = [f"{d:g}% off equipment ({format_inr(f['equipment_net'])})" if d else "equipment at list"]
    if f["free_installation_worth"]:
        parts.append("free installation")
    if amc:
        parts.append(f"{amc['years']}-year {amc['tier']} AMC ({amc['response_hours']:g}-hour response)")
    if "spares" in f:
        parts.append(f"{f['spares']['years']}-year spares contract at {f['spares']['discount_pct']:g}% off")
    if f["free_training_days"]:
        parts.append("free operator training")
    if f["warranty_extension_months"]:
        parts.append(f"+{f['warranty_extension_months']} months warranty")
    parts.append(f"Net {f['payment_terms_days']}")
    if f["equipment_list"]:
        parts.append(f"{f['milestones']} milestones")
    return "Full package: " + ", ".join(parts) + f". Total contract value {format_inr(f['tcv'])}."


def allowed_facts_text(state: dict, facts) -> str:
    """Everything a buyer-facing message may draw numbers and claims from (NG-3.1)."""
    req, brief = state.get("buyer_request", {}), state.get("market_brief", {})
    why = " ".join(w for ws in WHY_LINES.values() for w in ws)
    return " ".join([str(facts), req.get("raw_text") or "", str(req.get("requested_discount_pct") or ""),
                     f"Net {req.get('payment_terms_days') or 30}", " ".join(brief.get("differentiators", [])),
                     why, " ".join(m["text"] for m in state.get("messages", [])),   # what was already said
                     str(state.get("last_sent_offer") or ""), f"₹{TRAINING_WORTH:,}"])


def competitors_in_play(state: dict) -> List[str]:
    req, brief = state.get("buyer_request", {}), state.get("market_brief", {})
    names = [c["competitor"] for c in req.get("competitor_claims", [])]
    names += [c["competitor"] for c in brief.get("claim_assessments", [])]
    said = " ".join(m["text"] for m in state.get("messages", []) if m["role"] == "buyer").lower()
    names += [c for c in G.KNOWN_COMPETITORS if c.lower() in said]
    return names


def previous_messages(state: dict) -> List[str]:
    return [m["text"] for m in state.get("messages", []) if m["role"] == "cooltech"]


class StrategistChoice(BaseModel):
    choice: int = Field(description="Index of the chosen package")
    message: str = Field(description="Message to the buyer")


def message_is_safe(msg: str, packages: List[dict], allowed_text: str = "") -> bool:
    """Reject leaks of costs/margins and any % that we did not actually offer."""
    if LEAK_WORDS.search(msg):
        return False
    allowed = {0.0, 100.0}
    for p in packages:
        allowed.add(float(p["discount_pct"]))
    allowed |= {float(x) for x in re.findall(r"(\d+(?:\.\d+)?)\s*%", allowed_text)}
    for m in re.findall(r"(\d+(?:\.\d+)?)\s*%", msg):
        if float(m) not in allowed:
            return False
    return True


def strategy_mode(state: dict) -> str:
    """'llm' (LLM picks the moves; default) or 'rules' (fixed concession plan). Set per negotiation."""
    import os
    return (state.get("strategy_mode") or os.getenv("COOLTECH_STRATEGY") or "llm").lower()


def strategist_node(state: dict) -> dict:
    """NG-5.2: LLM strategy first; if it fails or breaks a check, the rule-based Strategist takes over."""
    out = None
    if strategy_mode(state) == "llm":
        from app.agents.llm_strategy import llm_strategy
        out = llm_strategy(state)
    out = out or rules_strategist(state)
    return dl.plain(apply_guardrails(state, out))


def hold_output(state: dict, reason: str, rule: str, detail: str) -> dict:
    """NG-1.4/1.5/2.4: resend the last approved offer (or ask a clarifying question). Never end."""
    count = state.get("hold_count", 0)
    msg = G.hold_message(state, reason, count)
    prev = state.get("last_sent_offer")
    return {"proposed_offer": prev, "alternatives": [], "draft_message": msg, "hold_count": count + 1,
            "audit_log": [G.audit("hold", rule, detail),
                          {"agent": "strategist", "event": "hold", "method": "guardrails",
                           "discount_pct": (prev or {}).get("equipment", [{}])[0].get("discount_pct", 0) if prev else 0,
                           "summary": f"Holding: {detail}"}]}


def _rebuild(state: dict, offer: dict, old: dict) -> dict:
    """Re-describe a guardrail-adjusted offer with the code-written message (all numbers computed)."""
    req, brief, profile = state["buyer_request"], state.get("market_brief", {}), state["customer_profile"]
    o = Offer(**offer)
    pkg = {"label": f"{o.amc.years}yr_bundle" if o.amc else "equipment_only", "offer": offer,
           "discount_pct": o.equipment[0].discount_pct if o.equipment else 0, "tcv": check_offer(o)["tcv"],
           "gives": []}
    prev = state.get("last_sent_offer")
    changes = changes_since(prev, offer)
    is_final = bool(prev) and not changes
    final_count = sum(1 for e in state.get("audit_log", []) if e.get("event") == "best_and_final")
    msg = template_message(pkg, None, req, brief, profile, len(state.get("offer_history", [])), changes,
                           is_final, final_count)
    entry = {"agent": "strategist", "event": "best_and_final" if is_final else "proposed", "method": "guardrails",
             "package": pkg["label"], "discount_pct": pkg["discount_pct"], "changes": changes,
             "summary": f"{pkg['label']} at {pkg['discount_pct']:g}% off (adjusted by guardrails), TCV {format_inr(pkg['tcv'])}"}
    return {**old, "proposed_offer": offer, "alternatives": [], "draft_message": msg,
            "audit_log": [e for e in old.get("audit_log", []) if e.get("agent") != "strategist"] + [entry]}


def _insert_after_opener(msg: str, lines: List[str]) -> str:
    parts = msg.split("\n")
    return "\n".join(parts[:1] + lines + parts[1:])


ESCALATION_FOR_ASKS = {"POL-1.2", "POL-7.3"}     # deal size + Net 60 (Finance approval) may go to a human


def _ok_for_ask(o: Offer) -> bool:
    v = check_offer(o)
    if v["decision"] == "APPROVE":
        return True
    esc = {f["rule_id"] for f in v["findings"] if f["severity"] == "escalate"}
    return v["decision"] == "ESCALATE" and esc <= ESCALATION_FOR_ASKS


def _baseline(offer: dict) -> dict:
    """The opening package with no extra gives: the reference for the first offer."""
    o = dict(offer)
    o["equipment"] = [{**l, "discount_pct": 0.0} for l in offer.get("equipment", [])]
    o.update({"free_training_days": 0, "warranty_extension_months": 0, "payment_terms_days": 30,
              "milestones": Milestones().model_dump()})
    if o.get("spares_contract"):
        o["spares_contract"] = {**o["spares_contract"], "years": SPARES_YEARS, "discount_pct": SPARES_START_DISC}
    return o


def _focus_on_ask(state: dict, out: dict) -> tuple[dict, dict]:
    """NG-2.10 to NG-2.12: only the levers the buyer asked about in this message may move."""
    offer = out.get("proposed_offer")
    if not offer or not offer.get("equipment"):
        return out, {}
    new, notes, logs = ask_adjusted(state, offer)
    if new != offer:
        out = _rebuild(state, new, out)
    out["audit_log"] = logs + out.get("audit_log", [])
    return out, notes


def ask_adjusted(state: dict, offer: dict) -> tuple[dict, dict, list]:
    """Return (offer with only the asked levers moved, notes for the message, audit entries)."""
    prev, notes = state.get("last_sent_offer"), {}
    profile, req = state.get("customer_profile", {}), state.get("buyer_request", {})
    asked = G.ask_levers(req.get("raw_text", ""))
    logs = []
    claims = G.round_claims(state)
    if prev and "discount" in asked and G.claim_blocks_discount(claims, req.get("raw_text", "")):
        asked = asked - {"discount"}          # NG-6.2: a claim our benchmark does not support earns no discount
        notes["claim_block"] = True
        logs.append(G.audit("competitor_claim_rejected", "NG-6.2", "; ".join(
            f"{c.get('competitor') or 'unnamed competitor'}: {c['verdict']}" for c in claims)
            + "; equipment discount held"))
    notes["asked"] = asked
    notes["claims"] = claims
    ref = prev or _baseline(offer)
    o = Offer(**G.same_offer_except(ref, offer, asked))
    unasked = sorted(k for k in ("discount", "terms", "advance", "warranty", "training", "spares")
                     if k not in asked and _lever_changed(ref, offer, k))
    if unasked:
        logs.append(G.audit("unasked_levers_kept", "NG-2.10", "buyer did not ask about "
                            + ", ".join(G.LEVER_NAMES[k] for k in unasked) + "; those stay unchanged"))
    slow = profile.get("payment", {}).get("slow_payer", False)
    by_term = {int(k): v for k, v in profile.get("ceiling_by_amc_term", {}).items()}

    # --- discount: only when asked (NG-2.11: at most 2 increases, never past the ceiling or the ask)
    if "discount" in asked:
        d_ref = ref["equipment"][0]["discount_pct"] if prev else 0.0
        ceiling = by_term.get(o.amc.years if o.amc else 0, 0)
        want = req.get("requested_discount_pct") or ceiling
        d = o.equipment[0].discount_pct
        if prev and d <= d_ref and G.discount_rounds_used(state) < G.MAX_DISCOUNT_ROUNDS:
            d = d_ref + min(G.max_discount_step(state), _round_half(ceiling * 0.15) or 0.5)
        if not prev and d <= 0:
            d = _round_half(ceiling * LADDER[0])
        d = min(d, ceiling, want)
        if prev and G.discount_rounds_used(state) >= G.MAX_DISCOUNT_ROUNDS:
            d = min(d, d_ref)
        cand = _with_discount(o, max(d, d_ref))
        if _ok_for_ask(cand):
            o = cand
    # --- AMC term (5 years) only when asked
    if "amc_term" in asked and o.amc and o.amc.years == 3:
        cand = o.model_copy(update={"amc": o.amc.model_copy(update={"years": 5})})
        if _ok_for_ask(cand):
            o = cand
    # --- payment terms only when asked: Net 45, then Net 60 with Finance approval; never above Net 60
    days = G.ask_focus(req.get("raw_text", ""))["terms_days"]
    if "terms" in asked and days:
        if o.payment_terms_days < ref.get("payment_terms_days", 30):
            o = o.model_copy(update={"payment_terms_days": ref.get("payment_terms_days", 30)})
        net60_possible = not slow and _ok_for_ask(o.model_copy(update={"payment_terms_days": 60}))
        ref_terms = ref.get("payment_terms_days", 30)
        target = o.payment_terms_days
        if not slow and days > ref_terms:       # one step per round on this lever: Net 45, then Net 60
            target = 45 if ref_terms < 45 else (60 if net60_possible and days >= 60 else ref_terms)
            target = min(target, days)
            cand = o.model_copy(update={"payment_terms_days": target})
            if _ok_for_ask(cand):
                o = cand
        notes["terms_line"] = G.terms_answer(days, o.payment_terms_days, slow, net60_possible)
        logs.append(G.audit("terms_answered", "NG-2.12", f"buyer asked Net {days}; offer Net {o.payment_terms_days}"
                            + (" (needs Finance approval)" if o.payment_terms_days >= 60 else "")))
    # --- the other levers, each only when asked
    for lever, gives in (("advance", ["advance20"]), ("warranty", ["warranty"]), ("training", ["training"]),
                         ("spares", ["spares8", "spares3yr"])):
        if lever in asked:
            for give in gives:
                nxt = _apply_give(o, give, slow, days or 30)
                if nxt is not None and _ok_for_ask(nxt):
                    o = nxt
                    break
    return o.model_dump(), notes, logs


def _lever_changed(ref: dict, new: dict, lever: str) -> bool:
    get = {"discount": lambda o: (o.get("equipment") or [{}])[0].get("discount_pct", 0),
           "terms": lambda o: o.get("payment_terms_days", 30),
           "advance": lambda o: (o.get("milestones") or {}).get("advance_pct", 30),
           "warranty": lambda o: o.get("warranty_extension_months", 0),
           "training": lambda o: o.get("free_training_days", 0),
           "spares": lambda o: ((o.get("spares_contract") or {}).get("discount_pct"),
                                (o.get("spares_contract") or {}).get("years"))}[lever]
    return get(ref) != get(new)


def _cap_statement(state: dict, out: dict, notes: dict) -> dict:
    """NG-2.13: at the maximum, say so plainly; if nothing the buyer asked for can move, it is the final price."""
    prev, req, profile = state.get("last_sent_offer"), state.get("buyer_request", {}), state.get("customer_profile", {})
    offer = out.get("proposed_offer")
    asked = notes.get("asked") or set()
    lines = [notes["terms_line"]] if notes.get("terms_line") else []
    name = profile.get("name", "there")
    if offer and offer.get("equipment") and prev:
        o = Offer(**offer)
        d = o.equipment[0].discount_pct
        by_term = {int(k): v for k, v in profile.get("ceiling_by_amc_term", {}).items()}
        ceiling = by_term.get(o.amc.years if o.amc else 0, d)
        rounds_done = G.discount_rounds_used({"offer_history": state.get("offer_history", []) + [{"offer": offer}]})
        if "discount" in asked and (req.get("requested_discount_pct") or 0) > d and \
                (d >= ceiling or rounds_done >= G.MAX_DISCOUNT_ROUNDS):
            lines.append(f"On price, I can't go beyond {d:g}% off equipment. That is the maximum discount I can give.")
        if not changes_since(prev, offer) and asked - {"service"} and not notes.get("claim_block"):
            tcv = check_offer(o)["tcv"]
            lines.append(f"This is the maximum I can do: {format_inr(tcv)} is our final price for this package. "
                         "If you still need more, I can take it to our Sales Head for a decision.")
            out["final_price_stated"] = True
            out["audit_log"] = out.get("audit_log", []) + [G.audit(
                "final_price_stated", "NG-2.13", f"nothing the buyer asked for can move; final price {format_inr(tcv)}")]
    if prev and "discount" not in asked and asked and not notes.get("claim_block"):  # buyer's own terms
        topics = " and ".join(G.LEVER_NAMES[k] for k in sorted(asked) if k in G.LEVER_NAMES)
        msg = out["draft_message"].split("\n")
        msg[0] = f"Thank you, {name}. On {topics}, here is what I can do."
        out["draft_message"] = "\n".join(msg)
    if lines:
        out["draft_message"] = _insert_after_opener(out["draft_message"], lines)
    return out


def _pct(x) -> str:
    return f"{float(x):g}%"


def benchmark_lines(c: dict, d_now: float) -> List[str]:
    """NG-6.5: answer a competitor claim with our benchmark figures (competitors.csv), politely (POL-12.1)."""
    comp = c.get("competitor")
    if c.get("generic") or not comp:
        return ["We benchmark every quote against current market prices for Voltas, Daikin and Blue Star. "
                "Could you tell me which vendor it is and share their written quote? We will compare it line by line, "
                "same capacity, warranty and service."]
    if "competitor_typical_pct_below_our_list" not in c:     # a vendor we hold no data for
        return [f"We don't have {comp} in our market benchmark. Please share their written quote and we will compare "
                "it like-for-like (same capacity, warranty and service)."]
    t, b = c["competitor_typical_pct_below_our_list"], c["competitor_best_pct_below_our_list"]
    tp, bp = format_inr(c["competitor_typical_price"]), format_inr(c["competitor_best_price"])
    bench = (f"Our competitive benchmark for this order: {comp} typically quotes about {_pct(t)} below our list "
             f"({tp}), and the lowest price we have seen from {comp} is {_pct(b)} below ({bp}).")
    v = c["verdict"]
    if v == "unverifiable":
        return [bench, f"We are already at {_pct(d_now)} off equipment, with installation and the AMC in the package. "
                       f"Please share {comp}'s written quote with the price, and I will compare it like-for-like."]
    claimed, ip = c["claimed_pct_below_our_list"], format_inr(c["implied_price"])
    if v in ("unlikely", "stretch"):
        return [bench, f"{_pct(claimed)} below our list ({ip}) is below anything {comp} quotes in the market, so with "
                       "respect, it does not match our data for the same specification. "
                       f"If you have a written quote from {comp} at that price, please share it and we will review it line by line."]
    if v == "possible":
        return [bench, f"{_pct(claimed)} below our list ({ip}) is at the very edge of {comp}'s deepest discount. "
                       "Please share the written quote; once we see the same scope, I will review our price."]
    return [bench, f"So {_pct(claimed)} is in line with the market, and I have moved where I can."]


def competitor_reply(state: dict, out: dict, notes: dict) -> dict:
    """NG-6.1 to NG-6.6: when the buyer's latest message cites a competitor, the reply leads with our benchmark.
    For a claim the data does not support, the price holds and the message is written by code."""
    claims = notes.get("claims") if "claims" in notes else G.round_claims(state)
    offer = out.get("proposed_offer")
    if not claims or not offer:
        return out
    prev = state.get("last_sent_offer")
    profile = state.get("customer_profile", {})
    name = profile.get("name", "there")
    f = describe({"label": "current", "offer": offer, "discount_pct": (offer.get("equipment") or [{}])[0].get("discount_pct", 0),
                  "tcv": check_offer(Offer(**offer))["tcv"]})
    c = claims[0]
    lines = benchmark_lines(c, f["discount_pct"])
    who = c.get("competitor") or "the other vendor"
    audit = G.audit("competitor_benchmark_quoted", "NG-6.5", f"{who}: {c['verdict']}; buyer shown the benchmark")
    if not prev or not notes.get("claim_block"):
        msg = out["draft_message"].split("\n")
        msg = [l for l in msg if not l.startswith("On the ") or "comparison" not in l]   # drop the vague line
        out["draft_message"] = "\n".join(msg[:1] + lines + msg[1:])
        out["audit_log"] = [audit] + out.get("audit_log", [])
        return out
    earlier = sum(1 for e in state.get("audit_log", []) if e.get("event") == "competitor_benchmark_quoted")
    k = len(state.get("offer_history", []))           # rotates wording so no two replies repeat (NG-2.9)
    changes = changes_since(prev, offer)
    body = [f"Thank you for sharing the {who} comparison, {name}. We checked it against our competitive benchmarking."
            if not earlier else f"Thank you, {name}. As with the earlier comparison, we checked this against our benchmark."]
    body += lines
    if changes:
        body += ["On what else you asked:"] + [f"- {x}" for x in changes]
    body.append("Our price holds until we see a written quote for the same scope. " + package_line(f))
    pros = (state.get("market_brief") or {}).get("differentiators", [])
    comp_pros = [p for p in pros if c.get("competitor") and c["competitor"] in p] or pros
    if comp_pros:
        body.append("Worth comparing beyond price: " + comp_pros[k % len(comp_pros)])
    body.append(["Could you share the written quote, or shall we go ahead on these terms?",
                 "Shall we compare the written quotes side by side, or lock these terms in today?",
                 "Send me the written quote and I will come back the same day, or we can close on these terms now."][k % 3])
    out["draft_message"] = "\n".join(body)
    out["audit_log"] = [audit] + out.get("audit_log", [])
    return out


def apply_guardrails(state: dict, out: dict) -> dict:
    prev = state.get("last_sent_offer")
    # Manager approved the final offer: it stands, no further concessions
    if state.get("final_approved") and prev:
        kept = _rebuild(state, prev, out)
        kept["audit_log"] = [G.audit("final_offer_stands", "NG-1.6", "manager-approved final offer stays on the "
                                     "table; no further concessions")] + kept["audit_log"]
        out = kept
        if state.get("buyer_action") != "walk":
            return out
    # NG-1.5: no valid package -> keep talking
    if not out.get("proposed_offer"):
        return hold_output(state, "no_package", "NG-1.5", "no package passes policy this round; offer stays open")
    # NG-2.10 / NG-2.11: answer the term the buyer asked about; discount moves in at most 2 rounds
    out, notes = _focus_on_ask(state, out)
    # NG-2.2 / NG-2.3: pace the discount in every mode (shrinking steps, 0.5 if the buyer hasn't moved)
    if prev and prev.get("equipment") and out["proposed_offer"].get("equipment"):
        d_prev = prev["equipment"][0]["discount_pct"]
        d_new = out["proposed_offer"]["equipment"][0]["discount_pct"]
        cap = d_prev + G.max_discount_step(state)
        if d_new > cap:
            paced = _with_discount(Offer(**out["proposed_offer"]), int(cap * 2) / 2)
            if _ok_for_ask(paced):
                out = _rebuild(state, paced.model_dump(), out)
                out["audit_log"] = [G.audit("concession_paced", "NG-2.3",
                                            f"discount step capped: {d_prev:g}% -> {paced.equipment[0].discount_pct:g}% "
                                            f"instead of {d_new:g}%")] + out["audit_log"]
    # NG-2.4: never take a concession back (unless a manager rejected the last request)
    back = G.regressions(prev, out["proposed_offer"])
    if back and not state.get("manager_rejected"):
        merged = Offer(**G.keep_concessions(prev, out["proposed_offer"]))
        if not _ok_for_ask(merged):
            return hold_output(state, "policy_block", "NG-2.4", "new offer would take back " + ", ".join(back))
        out = _rebuild(state, merged.model_dump(), out)
        out["audit_log"] = [G.audit("concessions_kept", "NG-2.4", "kept what was already offered instead of "
                                    "taking back " + ", ".join(back))] + out["audit_log"]
    # NG-6: a competitor claim is answered with our benchmark data before anything else is said
    out = competitor_reply(state, out, notes)
    # NG-1.3: walk-away threat -> retention, never an ending
    if state.get("buyer_action") == "walk":
        name = (state.get("customer_profile") or {}).get("name", "there")
        out["draft_message"] = G.retention_line(name, state.get("walk_threats", 1) - 1) + "\n" + out["draft_message"]
        out["audit_log"] = out.get("audit_log", []) + [
            G.audit("retention_mode", "NG-1.3", "buyer threatened to walk; negotiation kept open with retention message")]
    out = _cap_statement(state, out, notes)
    # NG-2.9: last line of defence against repeating ourselves
    if any(SequenceMatcher(None, out["draft_message"], p).ratio() >= G.SIMILARITY_LIMIT
           for p in previous_messages(state)):
        out["draft_message"] += "\n" + G.HOLD_ASKS[len(previous_messages(state)) % len(G.HOLD_ASKS)]
        out["audit_log"] = out.get("audit_log", []) + [G.audit("reworded", "NG-2.9", "message was too close to an earlier one")]
    return out


def _adjust_package(state: dict, pkg: dict) -> dict:
    """NG-2.10: move only what the buyer asked about, before any message is written."""
    if not pkg["offer"].get("equipment"):
        return pkg
    adj, _, _ = ask_adjusted(state, pkg["offer"])
    if adj == pkg["offer"]:
        return pkg
    o = Offer(**adj)
    return {**pkg, "offer": adj, "discount_pct": o.equipment[0].discount_pct, "tcv": check_offer(o)["tcv"],
            "gives": [g for g in pkg.get("gives", []) if g in ("net45",) and adj.get("payment_terms_days", 30) >= 45]}


def _ask_line(req: dict, has_prev: bool) -> str:
    """NG-2.14: tell the LLM what THIS message is about, so it never answers an old ask."""
    if not has_prev:
        return f"Buyer is asking for: {req.get('requested_discount_pct') or 0:g}% off, Net {req.get('payment_terms_days') or 30}"
    ask = G.current_ask(req)
    topics = ", ".join(G.LEVER_NAMES.get(k, k) for k in sorted(ask["levers"]))
    parts = [f"THIS message is about: {topics}."]
    if ask["discount_pct"] is not None:
        parts.append(f"They now ask for {ask['discount_pct']:g}% off equipment (their latest number; ignore earlier numbers).")
    if ask["terms_days"]:
        parts.append(f"They ask for Net {ask['terms_days']}.")
    if "discount" not in ask["levers"]:
        parts.append("They did NOT ask about price in this message: do not mention any discount percentage they "
                     "asked for earlier, and do not talk about the equipment discount. Answer only what they asked.")
    return " ".join(parts)


def rules_strategist(state: dict) -> dict:
    packages = [_adjust_package(state, p) for p in dl.plain(build_packages(state))]
    req, brief, profile = state["buyer_request"], state.get("market_brief", {}), state["customer_profile"]
    offers_made = len(state.get("offer_history", []))
    if not packages:
        return {"proposed_offer": None, "alternatives": [],
                "audit_log": [{"agent": "strategist", "event": "no_valid_package",
                               "summary": "No package passes policy; escalating."}]}
    main, method = packages[0], "rules"
    if (profile.get("values") or [""])[0] == "price" and len(packages) > 1 and packages[1]["label"] == "5yr_bundle" \
            and packages[1]["discount_pct"] > packages[0]["discount_pct"] + 1:
        main = packages[1]
    alt = next((p for p in packages if p["label"] == "5yr_bundle" and p is not main), None)
    if "discount" not in G.ask_levers(req.get("raw_text", "")):
        alt = None
    prev = state.get("last_sent_offer")
    changes = changes_since(prev, main["offer"])
    is_final = bool(prev) and not changes
    final_count = sum(1 for e in state.get("audit_log", []) if e.get("event") == "best_and_final")
    message = template_message(main, alt, req, brief, profile, offers_made, changes, is_final, final_count)

    facts = [describe(p) for p in packages]
    llm = structured_call(
        StrategistChoice, load_prompt("strategist") + G.prompt_block(),
        f"Round {offers_made + 1}. Buyer's latest message: {req.get('raw_text')}\n"
        f"{_ask_line(req, bool(prev))}\n"
        f"Customer profile: {profile.get('summary')}\nMarket brief: {brief.get('summary')}\n"
        f"Bargaining chips: {profile.get('bargaining_chips')}\n"
        f"Improvements since our last offer (mention these first): {changes or 'none - this is our best and final'}\n"
        f"Approved packages (index: facts): {list(enumerate(facts))}\n"
        f"Reference message you may improve on:\n{message}")
    violations = []
    if llm and 0 <= llm.choice < len(packages):
        chosen = packages[llm.choice]
        violations = G.check_message(llm.message, message + " " + allowed_facts_text(state, facts),
                                     chosen["offer"], previous_messages(state), competitors_in_play(state))
        violations += G.stale_ask_violations(llm.message, req, bool(prev))
        if not message_is_safe(llm.message, packages, message):
            violations.append({"rule": "NG-3.2", "detail": "percentage not offered"})
        if not violations:
            main, message, method = chosen, llm.message, "llm"
        else:
            method = "llm_rejected_by_output_check"
    elif llm:
        method = "llm_rejected_by_output_check"

    return {
        "proposed_offer": main["offer"],
        "alternatives": [p for p in packages if p is not main],
        "draft_message": message,
        "contract_term": (main["offer"].get("amc") or {}).get("years"),
        "payment_milestones": main["offer"]["milestones"],
        "audit_log": [G.audit("llm_message_rejected", v["rule"], v["detail"]) for v in violations] + [
                      {"agent": "strategist", "event": "best_and_final" if is_final else "proposed",
                       "method": method, "package": main["label"], "discount_pct": main["discount_pct"],
                       "gives": main.get("gives", []), "changes": changes,
                       "summary": f"{main['label']} at {main['discount_pct']:g}% off"
                                  + (f" + {', '.join(main.get('gives', []))}" if main.get("gives") else "")
                                  + f", TCV {format_inr(main['tcv'])}" + (" (best and final)" if is_final else "")}],
    }


def route_after_strategist(state: dict) -> str:
    # NG-1.5: with no offer at all we still reply (a clarifying question), we never close
    return "margin_guard" if state.get("proposed_offer") else "send_message"
