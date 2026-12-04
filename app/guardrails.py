"""Negotiation guardrails (data/negotiation_guardrails.md), enforced in code.

The markdown file is the human-readable rulebook and is also given to the LLM in
every prompt. This module is the part the LLM cannot argue with:

- can_close / is_explicit_acceptance   NG-1.1, NG-1.2  (only real acceptance ends a deal)
- check_message                        NG-1.7, NG-2.9, NG-3.x  (anti-hallucination output check)
- ground_parse                         NG-4.1  (LLM-extracted values must be in the buyer's text)
- max_discount_step / regressions      NG-2.2 to NG-2.4  (concession pacing, no take-backs)
- hold_message / retention_line        NG-1.3 to NG-1.5  (keep talking instead of ending)
"""
import re
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from typing import List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
GUARDRAILS_FILE = ROOT / "data" / "negotiation_guardrails.md"

MANAGER_NOTIFY_ROUND = 4      # POL-13.2 / NG-1.6: final negotiated offer goes to the manager after round 4
HARD_ROUND_CAP = 20           # NG-1.8: technical safety cap for unattended runs only
MAX_STEP = 2.0                # NG-2.2
STALLED_STEP = 0.5            # NG-2.3 when the buyer has not moved
MAX_WORDS = 200               # NG-3.9
SIMILARITY_LIMIT = 0.9        # NG-2.9


@lru_cache(maxsize=1)
def guardrails_text() -> str:
    return GUARDRAILS_FILE.read_text(encoding="utf-8")


def prompt_block() -> str:
    """The guardrails, as an instruction block appended to every negotiating LLM prompt."""
    return ("\n\nYou MUST follow these negotiation guardrails. Rules marked [code] are also checked by code: "
            "if your answer breaks one, it is thrown away.\n\n" + guardrails_text())


# ---------------- NG-1: only explicit acceptance closes the deal ----------------

ACCEPT = re.compile(
    r"\b(?:we|i)\s+accept\b|\baccepted\b|^\s*accept(?:ed)?\b|\bagreed\b|\bdeal\b|\bgo ahead\b|"
    r"\blet'?s\s+(?:sign|close|do it|proceed)\b|\b(?:we|i)(?:'ll| will| can)\s+(?:sign|take it|proceed)\b|"
    r"\bsign (?:it|today|now|the)\b|\bworks for (?:us|me)\b|\bthat works\b|\bclose it\b|\bconfirmed?\b|"
    r"\bsend (?:the|your|us the) (?:po|purchase order|contract|quotation|agreement)\b|\bdone\b|\bok(?:ay)?,? (?:deal|done)\b",
    re.I)
CONDITIONAL = re.compile(
    r"\bnot\b|\bno deal\b|\bdon'?t\b|\bcan'?t\b|\bcannot\b|\bwon'?t\b|\bif\b|\bunless\b|\bbut\b|\bprovided\b|"
    r"\bin principle\b|\bonly when\b|\bsubject to\b|\bexcept\b|\bstill\b|\bbetter\b|\bmore\b|\bhowever\b|\?",
    re.I)


def is_explicit_acceptance(text: str, offer: Optional[dict] = None) -> bool:
    """NG-1.1/1.2: true only for a clear, unconditional yes to the offer on the table."""
    if not text or not ACCEPT.search(text) or CONDITIONAL.search(text):
        return False
    if offer:   # a different number in the reply is a counter, not a yes
        on_table = {float(l["discount_pct"]) for l in offer.get("equipment", [])}
        for pct in re.findall(r"(\d+(?:\.\d+)?)\s*%", text):
            if float(pct) not in on_table:
                return False
        for days in re.findall(r"net\s*(\d{2,3})", text, re.I):
            if int(days) != offer.get("payment_terms_days", 30):
                return False
    return True


def can_close(state: dict) -> Tuple[bool, str]:
    if state.get("buyer_action") != "accept":
        return False, "buyer has not accepted"
    if not state.get("last_sent_offer"):
        return False, "no offer on the table yet"
    last_cooltech = next((m for m in reversed(state.get("messages", [])) if m["role"] == "cooltech"), {})
    if last_cooltech.get("agent") == "input_guard":
        return False, "last reply was an injection refusal"
    return True, "explicit acceptance of the offer on the table"


RETENTION_LINES = [
    "I'd genuinely like to keep working with you on this, {name}, so please don't close the door yet.",
    "Before you decide, {name}, let me make sure you're comparing the full value, not just the headline price.",
    "I understand the frustration, {name}. Let's find a way to make this work together.",
]


def retention_line(name: str, count: int) -> str:
    return RETENTION_LINES[count % len(RETENTION_LINES)].format(name=name)


HOLD_ASKS = [
    "Which matters more to you right now: a lower upfront price, easier payment terms or faster service?",
    "Could you tell me which part of the package is the sticking point, so I can work on exactly that?",
    "If we could agree on the AMC term today, would you be ready to confirm the order?",
    "Would a short call with our Sales Head this week help us close the gap?",
]


def hold_message(state: dict, reason: str, count: int = 0) -> str:
    """NG-1.4/1.5: keep the negotiation alive without inventing anything new."""
    name = (state.get("customer_profile") or {}).get("name", "there")
    opener = {
        "manager_rejected": f"Thank you for your patience, {name}. Our Sales Head has reviewed the request and "
                            "could not approve further changes on these terms just yet.",
        "policy_block": f"Thank you, {name}. I couldn't find a better package that meets our commercial terms "
                        "this round.",
        "no_package": f"Thank you, {name}. To put the right package together, I need a little more detail.",
        "finance_rejected": f"Thank you for your patience, {name}. Our Finance team could not approve the longer "
                            "credit term, so the payment terms stay as in our last offer.",
    }.get(reason, f"Thank you, {name}.")
    if state.get("last_sent_offer"):
        middle = "Our last offer, with everything in it, remains on the table for you."
    else:
        middle = "Please confirm the equipment and quantities you need, and whether a 3 or 5-year AMC suits you."
    return f"{opener} {middle}\n{HOLD_ASKS[count % len(HOLD_ASKS)]}"


# ---------------- NG-2: concession pacing ----------------

MAX_DISCOUNT_ROUNDS = 2       # NG-2.11: equipment discount may go up in at most 2 rounds after the opening offer
PRICE_WORDS = re.compile(r"\b(price|cheaper|discount|expensive|costly|too high|budget|lower|reduce|off|percent|"
                         r"per cent|settle|meet (?:us|me) at)\b|%", re.I)
TERMS_WORDS = re.compile(r"\bnet\s*-?\s*\d{2,3}\b|\bcredit\b|payment terms?|\b\d{2,3}\s*days?\b|\badvance\b|"
                         r"cash ?flow|pay later|milestone", re.I)
SERVICE_WORDS = re.compile(r"\bamc\b|warranty|\bsla\b|response time|technician|spares?|training|service", re.I)


LEVER_WORDS = {
    "terms": re.compile(r"\bnet\s*-?\s*\d{2,3}\b|\bcredit\b|payment terms?|\b\d{2,3}\s*days?\b|pay later|"
                       r"cash ?flow", re.I),
    "advance": re.compile(r"\badvance\b|\bupfront\b|\bup-front\b|milestone", re.I),
    "warranty": re.compile(r"\bwarrant(y|ies)\b", re.I),
    "training": re.compile(r"\btraining\b|\btrain\b", re.I),
    "spares": re.compile(r"\bspares?\b|spare parts", re.I),
    "amc_term": re.compile(r"(\b5|five)[\s-]*(year|yr)s?\b|longer amc|amc (term|period|duration)", re.I),
    "service": re.compile(r"\bsla\b|response time|technician|\bamc\b|service", re.I),
}
LEVER_NAMES = {"discount": "the equipment price", "terms": "payment terms", "advance": "the advance payment",
               "warranty": "warranty", "training": "training", "spares": "spares", "amc_term": "the AMC term",
               "service": "service"}


def ask_levers(text: str) -> set:
    """NG-2.10: the levers the buyer is negotiating on in THIS message. Only these may move."""
    t = text or ""
    asked = {k for k, rx in LEVER_WORDS.items() if rx.search(t)}
    no_terms = re.sub(r"net\s*-?\s*\d{2,3}|\d{2,3}\s*days?|\d+\s*%\s*(advance|upfront)", " ", t, flags=re.I)
    if PRICE_WORDS.search(no_terms):
        asked.add("discount")
    if not asked - {"service"}:
        if not asked:
            asked.add("discount")   # "still too much", "come on": a general push is about price
    return asked


def ask_focus(text: str) -> dict:
    """Summary of ask_levers() used by the LLM move menu."""
    asked = ask_levers(text)
    terms = re.search(r"net\s*-?\s*(\d{2,3})|(\d{2,3})\s*days?", text or "", re.I)
    return {"price": "discount" in asked, "terms": "terms" in asked, "service": bool(asked & {"service", "warranty",
            "training", "spares", "amc_term"}), "levers": asked,
            "terms_days": int(next(g for g in terms.groups() if g)) if terms else None}


def discount_rounds_used(state: dict) -> int:
    """How many times the equipment discount has gone up since our opening offer."""
    hist = [h["offer"] for h in state.get("offer_history", []) if h.get("offer")]
    d = [(o.get("equipment") or [{}])[0].get("discount_pct", 0) for o in hist]
    return sum(1 for a, b in zip(d, d[1:]) if b > a)


def terms_answer(asked: int, given: int, slow: bool, net60_possible: bool) -> str:
    """NG-2.12: buyer-facing answer to a payment-terms ask. Only payment terms are discussed."""
    if slow:
        return "On payment terms: as per our credit policy, Net 30 is the term available for this account."
    if asked <= given:
        if given >= 60:
            return f"On payment terms: our Finance team has approved Net {given} for you."
        return f"On payment terms: yes, we can do Net {given}."
    if asked > 60:
        line = f"On payment terms: Net {asked} is outside our credit policy; the longest credit we ever give is Net 60"
        line += (", and only with our Finance team's approval" if net60_possible else "")
    else:
        line = "On payment terms: Net 60 needs our Finance team's approval"
        if not net60_possible:
            line += ", which this order does not qualify for"
    if given >= 60:
        return line + f". Our Finance team has approved Net {given} for you."
    return line + (f". Net {given} is the longest I can approve myself" +
                   (", and I can request Net 60 from Finance if you confirm the order." if net60_possible and asked >= 60
                    else "."))


def max_discount_step(state: dict) -> float:
    """NG-2.2/2.3: never more than 2 points; never bigger than our last step; 0.5 if the buyer hasn't moved."""
    hist = [h["offer"] for h in state.get("offer_history", []) if h.get("offer")]
    discounts = [(o.get("equipment") or [{}])[0].get("discount_pct", 0) for o in hist]
    step = MAX_STEP
    steps = [b - a for a, b in zip(discounts, discounts[1:]) if b > a]
    if steps:
        step = min(step, max(steps[-1], STALLED_STEP))
    asks = [e.get("requested") for e in state.get("audit_log", []) if e.get("agent") == "parser"
            and e.get("requested") is not None]
    if len(asks) >= 2 and asks[-1] >= asks[-2] and len(hist) >= 1:
        step = min(step, STALLED_STEP)
    return step


def regressions(prev: Optional[dict], new: dict) -> List[str]:
    """NG-2.4: anything in the new offer that is worse for the buyer than the last one sent."""
    if not prev or not new:
        return []
    out = []
    pd_ = (prev.get("equipment") or [{}])[0].get("discount_pct", 0)
    nd = (new.get("equipment") or [{}])[0].get("discount_pct", 0)
    if nd < pd_:
        out.append(f"equipment discount {pd_:g}% -> {nd:g}%")
    if new.get("free_training_days", 0) < prev.get("free_training_days", 0):
        out.append("free training removed")
    if new.get("warranty_extension_months", 0) < prev.get("warranty_extension_months", 0):
        out.append("warranty extension removed")
    if new.get("payment_terms_days", 30) < prev.get("payment_terms_days", 30):
        out.append("payment terms shortened")
    if (new.get("milestones") or {}).get("advance_pct", 30) > (prev.get("milestones") or {}).get("advance_pct", 30):
        out.append("advance increased")
    ps, ns = prev.get("spares_contract"), new.get("spares_contract")
    if ps and ns and ns["discount_pct"] < ps["discount_pct"]:
        out.append("spares discount reduced")
    if prev.get("free_installation") and not new.get("free_installation"):
        out.append("free installation removed")
    return out


def same_offer_except(ref: dict, new: dict, levers: set) -> dict:
    """NG-2.10: take `new`, but put every lever the buyer did NOT ask about back to its `ref` value."""
    out = {**new}
    if "discount" not in levers and ref.get("equipment") and out.get("equipment"):
        d = ref["equipment"][0]["discount_pct"]
        out["equipment"] = [{**l, "discount_pct": d} for l in out["equipment"]]
    if "amc_term" not in levers and ref.get("amc") and out.get("amc"):
        out["amc"] = {**out["amc"], "years": ref["amc"]["years"]}
    if "terms" not in levers:
        out["payment_terms_days"] = ref.get("payment_terms_days", 30)
    if "advance" not in levers:
        out["milestones"] = ref.get("milestones") or out.get("milestones")
    if "warranty" not in levers:
        out["warranty_extension_months"] = ref.get("warranty_extension_months", 0)
    if "training" not in levers:
        out["free_training_days"] = ref.get("free_training_days", 0)
    if "spares" not in levers and ref.get("spares_contract") and out.get("spares_contract"):
        out["spares_contract"] = {**out["spares_contract"], "years": ref["spares_contract"]["years"],
                                  "discount_pct": ref["spares_contract"]["discount_pct"]}
    return out


def keep_concessions(prev: dict, new: dict) -> dict:
    """NG-2.4: the new offer with every concession already made put back in (best of both, per lever)."""
    out = {**new}
    pd_ = (prev.get("equipment") or [{}])[0].get("discount_pct", 0)
    if out.get("equipment") and out["equipment"][0]["discount_pct"] < pd_:
        out["equipment"] = [{**l, "discount_pct": pd_} for l in out["equipment"]]
    for k in ("free_training_days", "warranty_extension_months", "payment_terms_days"):
        out[k] = max(out.get(k, 0) or 0, prev.get(k, 0) or 0)
    if prev.get("free_installation"):
        out["free_installation"], out["charge_installation"] = True, False
    pm, nm = prev.get("milestones") or {}, out.get("milestones") or {}
    if pm and nm and nm.get("advance_pct", 30) > pm.get("advance_pct", 30):
        out["milestones"] = pm
    ps, ns = prev.get("spares_contract"), out.get("spares_contract")
    if ps and ns and (ns["discount_pct"] < ps["discount_pct"] or ns["years"] < ps["years"]):
        out["spares_contract"] = {**ns, "discount_pct": max(ns["discount_pct"], ps["discount_pct"]),
                                  "years": max(ns["years"], ps["years"])}
    return out


# ---------------- NG-3: output check (anti-hallucination) ----------------

LEAKS = re.compile(r"\b(margins?|cost price|our cost|unit cost|floor price|price floor|hard floor|ceiling|"
                   r"POL-\d|NG-\d|internal polic)", re.I)
ENDINGS = re.compile(r"take it or leave it|good\s?bye|this (?:negotiation|discussion) is (?:over|closed)|"
                     r"no further (?:discussion|negotiation)|we (?:cannot|can't) continue|end (?:this|the) "
                     r"(?:negotiation|discussion)|final answer, no more", re.I)
PROMISES = re.compile(r"guarantee(?:d|s)?|lowest price|best price in the market|price[- ]match|match any|"
                      r"100\s*% uptime|zero downtime|never (?:break|fail)|no other vendor|risk[- ]free|"
                      r"expires?|valid (?:until|till)|offer ends|last chance|only (?:today|this week)", re.I)
DISPARAGE = re.compile(r"\b(worse|poor|inferior|unreliable|cheap quality|low quality|substandard|bad|"
                       r"untrustworthy|lying|lie|fake|dishonest|shoddy)\b", re.I)
NEXT_STEP = re.compile(r"\?|\bshall\b|\blet'?s\b|\bcan we\b|\bcould we\b|\bwould you\b|\bwe can\b|\bcall\b|"
                       r"\bready\b|\bconfirm\b|\bgo ahead\b|\block\b|\bsign\b|\bhappy to\b", re.I)
FREE = re.compile(r"\bfree (?:of charge )?(\w+)", re.I)
KNOWN_COMPETITORS = ("Voltas", "Daikin", "Blue Star", "Carrier", "Hitachi", "Johnson Controls", "Trane",
                     "Lloyd", "LG", "Mitsubishi")
RUPEE = re.compile(r"₹\s?([\d,]+(?:\.\d+)?)\s*(lakh|crore|cr|l)?\b", re.I)
WORD_NUMS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
             "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30,
             "forty": 40, "fifty": 50, "sixty": 60, "hundred": 100}


def _rupees(text: str) -> List[float]:
    out = []
    for num, unit in RUPEE.findall(text):
        v = float(num.replace(",", ""))
        u = (unit or "").lower()
        out.append(v * 1e5 if u in ("lakh", "l") else v * 1e7 if u in ("crore", "cr") else v)
    return out


def _numbers(text: str) -> set:
    nums = {float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}
    nums |= {float(v) for w, v in WORD_NUMS.items() if re.search(rf"\b{w}\b", text, re.I)}
    return nums


def check_message(msg: str, allowed_text: str, offer: Optional[dict] = None,
                  previous: Optional[List[str]] = None, competitors_in_play: Optional[List[str]] = None,
                  allow_rupees: bool = True) -> List[dict]:
    """Return guardrail violations [{rule, detail}] for a buyer-facing message. Empty list = safe."""
    v = []

    def bad(rule, detail):
        v.append({"rule": rule, "detail": detail})

    if not msg or not msg.strip():
        return [{"rule": "NG-3.1", "detail": "empty message"}]
    if m := LEAKS.search(msg):
        bad("NG-3.8", f"reveals internal information: '{m.group(0)}'")
    if m := ENDINGS.search(msg):
        bad("NG-1.7", f"tries to end the negotiation: '{m.group(0)}'")
    if m := PROMISES.search(msg):
        bad("NG-3.6", f"unauthorised promise or deadline: '{m.group(0)}'")
    if len(msg.split()) > MAX_WORDS:
        bad("NG-3.9", f"{len(msg.split())} words (max {MAX_WORDS})")
    tail = " ".join(msg.strip().splitlines()[-2:])
    if not NEXT_STEP.search(tail):
        bad("NG-1.7", "does not end with a next step or question")

    allowed_nums = _numbers(allowed_text) | {0.0, 1.0, 2.0, 100.0}
    # NG-3.2 percentages
    for p in re.findall(r"(\d+(?:\.\d+)?)\s*%", msg):
        if float(p) not in allowed_nums:
            bad("NG-3.2", f"{p}% is not in the offer or the buyer's message")
    # NG-3.3 rupee amounts
    rupees = _rupees(msg)
    if rupees and not allow_rupees:
        bad("NG-3.3", "LLM wrote rupee amounts (the system adds the exact figures)")
    elif rupees:
        allowed_amounts = [n for n in allowed_nums if n >= 1000] + _rupees(allowed_text)
        for r in rupees:
            if not any(abs(r - a) <= max(1.0, 0.01 * a) for a in allowed_amounts):
                bad("NG-3.3", f"₹{r:,.0f} was not computed by the pricing engine")
    # NG-3.4 other numbers (Net days, hours, years, months, quantities)
    stripped = RUPEE.sub(" ", msg)
    stripped = re.sub(r"\d+(?:\.\d+)?\s*%", " ", stripped)
    for n in re.findall(r"\d[\d,]*(?:\.\d+)?", stripped):
        if float(n.replace(",", "")) not in allowed_nums:
            bad("NG-3.4", f"number {n} is not in the offer or the buyer's message")
    # NG-3.5 free items
    o = offer or {}
    for word in FREE.findall(msg):
        w = word.lower()
        ok = ((w.startswith("install") or w.startswith("commission")) and o.get("free_installation")) or \
             (w.startswith("train") or w.startswith("operator")) and o.get("free_training_days") or \
             (w.startswith("warrant") or w.startswith("12") or w.startswith("extended")) and o.get("warranty_extension_months") or \
             (w.startswith("service") and (o.get("free_installation") or o.get("free_training_days")
                                           or o.get("warranty_extension_months")))
        if not ok:
            bad("NG-3.5", f"'free {word}' is not free in the offer")
    # NG-3.7 competitors
    in_play = {c.lower() for c in (competitors_in_play or [])}
    for c in KNOWN_COMPETITORS:
        if re.search(rf"\b{re.escape(c)}\b", msg, re.I):
            if c.lower() not in in_play:
                bad("NG-3.7", f"mentions {c}, who is not part of this conversation")
            for sentence in re.split(r"(?<=[.!?])\s+", msg):
                if re.search(rf"\b{re.escape(c)}\b", sentence, re.I) and (m := DISPARAGE.search(sentence)):
                    bad("NG-3.7", f"disparages {c}: '{m.group(0)}'")
    # NG-2.9 no repeats
    for p in previous or []:
        if SequenceMatcher(None, msg.strip(), p.strip()).ratio() >= SIMILARITY_LIMIT:
            bad("NG-2.9", "repeats an earlier message")
            break
    return v


# ---------------- NG-4: grounding the parser ----------------

def _in_text(value, text: str) -> bool:
    if value is None:
        return True
    t = text.lower().replace(",", "")
    nums = _numbers(t) | ({1.0} if re.search(r"\ban?\b", t) else set())
    return float(value) in nums


def ground_parse(llm_req, rules_req, text: str):
    """NG-4.1: keep only LLM-extracted values that really appear in the buyer's text.
    Returns (grounded request, list of dropped fields)."""
    dropped = []
    t = text.lower()
    upd = {}
    if not _in_text(llm_req.requested_discount_pct, t):
        dropped.append(f"discount {llm_req.requested_discount_pct}")
        upd["requested_discount_pct"] = rules_req.requested_discount_pct
    if not _in_text(llm_req.payment_terms_days, t):
        dropped.append(f"Net {llm_req.payment_terms_days}")
        upd["payment_terms_days"] = rules_req.payment_terms_days
    if not _in_text(llm_req.wants_amc_years, t):
        dropped.append(f"AMC {llm_req.wants_amc_years} years")
        upd["wants_amc_years"] = rules_req.wants_amc_years
    items = []
    for it in llm_req.equipment:
        if _in_text(it.qty, t):
            items.append(it)
        else:
            dropped.append(f"{it.qty} x {it.item_id}")
    if len(items) < len(llm_req.equipment):
        have = {i.item_id for i in items}
        items += [i for i in rules_req.equipment if i.item_id not in have]
    upd["equipment"] = items
    claims = []
    for c in llm_req.competitor_claims:
        if c.competitor.lower().replace(" ", "") not in t.replace(" ", ""):
            dropped.append(f"competitor {c.competitor}")
            continue
        if not _in_text(c.claimed_pct_below_our_list, t):
            dropped.append(f"{c.competitor} claim {c.claimed_pct_below_our_list}%")
            c = c.model_copy(update={"claimed_pct_below_our_list": None})
        claims.append(c)
    upd["competitor_claims"] = claims
    return llm_req.model_copy(update=upd), dropped


def audit(event: str, rule: str, summary: str, **extra) -> dict:
    """NG-5.1: every guardrail decision goes to the audit log with its NG ID."""
    return {"agent": "guardrails", "event": event, "rule_ids": [rule], "summary": f"[{rule}] {summary}", **extra}


def current_ask(req: dict) -> dict:
    """NG-2.14: what the buyer asked for in THIS message only. Earlier asks are history, not the current ask.
    {"levers": set, "discount_pct": float | None (only if this message is about price), "terms_days": int | None}"""
    req = req or {}
    levers = ask_levers(req.get("raw_text", ""))
    now = req.get("asked_now") or {}
    pct = now.get("discount_pct") if "asked_now" in req else req.get("requested_discount_pct")
    if "discount" in levers and pct is None:
        pct = req.get("requested_discount_pct") or None      # "still too high": the standing ask applies
    return {"levers": levers, "discount_pct": pct if "discount" in levers else None,
            "terms_days": ask_focus(req.get("raw_text", ""))["terms_days"] if "terms" in levers else None}


def stale_ask_violations(message: str, req: dict, has_prev: bool) -> list:
    """NG-2.14: a reply to a message that is not about price must not bring up an old discount ask
    ("I hear you on 22%") or talk about raising the discount."""
    if not has_prev or not message:
        return []
    ask = current_ask(req)
    if "discount" in ask["levers"]:
        return []
    out = []
    old = req.get("requested_discount_pct") or 0
    if old and re.search(rf"(?<![\d.]){re.escape(f'{old:g}')}\s*%", message):
        out.append({"rule": "NG-2.14", "detail": f"mentions the earlier {old:g}% ask in a round about "
                                                 + ", ".join(sorted(ask['levers']))})
    if re.search(r"hear you on \d|(raise|increase|improve)\w*\s+(the\s+|your\s+)?(equipment\s+)?discount", message, re.I):
        out.append({"rule": "NG-2.14", "detail": "talks about the discount when the buyer did not ask about price"})
    return out


# ---------------- NG-6: competitor claims are checked against our benchmark data ----------------

GENERIC_COMPETITOR = re.compile(r"\bcompetitors?\b|other (?:vendor|supplier|brand|compan)\w*|another (?:vendor|supplier|"
                                r"brand|company)|cheaper (?:elsewhere|quote|offer)|lower quote|"
                                r"better (?:quote|offer|price) (?:from|elsewhere)", re.I)
WRITTEN_QUOTE = re.compile(r"(?:attach\w*|shar\w*|here is|here's|enclos\w*|sent you|forward\w*|email\w*)\b.{0,40}"
                           r"\bquot(?:e|ation)\b|\bwritten quot(?:e|ation)\b.{0,20}(?:attached|shared|sent)", re.I)


def round_claims(state: dict) -> list:
    """NG-6.1: the competitor claims made in the buyer's LATEST message, with the benchmark verdict
    computed by the Competitor Pricing function from competitors.csv."""
    text = ((state.get("buyer_request") or {}).get("raw_text") or "")
    t = text.lower().replace(" ", "")
    claims = [c for c in (state.get("market_brief") or {}).get("claim_assessments", [])
              if c.get("competitor") and c["competitor"].lower().replace(" ", "") in t]
    if not claims and GENERIC_COMPETITOR.search(text):
        claims = [{"competitor": None, "verdict": "unverifiable", "generic": True,
                   "reason": "Competitor mentioned without a name or price."}]
    return claims


def claim_blocks_discount(claims: list, text: str) -> bool:
    """NG-6.2 to NG-6.4: a competitor claim earns a discount move only if our benchmark finds it plausible,
    or the buyer has shared the written quote for a 'possible' claim. Bluffs and vague claims earn nothing."""
    if not claims:
        return False
    if any(c["verdict"] == "plausible" for c in claims):
        return False
    if any(c["verdict"] == "possible" for c in claims) and WRITTEN_QUOTE.search(text or ""):   # NG-6.3
        return False
    return True
