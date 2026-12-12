"""Request Parser: turns the buyer's free text into a structured BuyerRequest.

LLM mode: the LLM fills the BuyerRequest schema (structured output).
Offline mode, or if the LLM fails: regex rules.
Either way, anything the buyer did not mention is carried over from the previous
round (for example the items they want), so a reply like "make it 15%" still works.
"""
import re
from typing import List, Optional

from pydantic import BaseModel, Field

from app import guardrails as G
from app.llm import load_prompt, structured_call
from app.schemas import BuyerRequest, CompetitorClaim, EquipmentLine

ITEM_WORDS = {
    "EQ-AHU-10K": r"ahus?|air handling units?",
    "EQ-CHL-100": r"chillers?|chiller compressors?|screw chillers?",
    "EQ-CT-150": r"cooling towers?",
    "EQ-FCU": r"fcus?|fan coil units?|fan coils?",
}
COMPETITORS = {"Voltas": r"voltas", "Daikin": r"daikin", "Blue Star": r"blue\s*star"}
WORD_NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
            "eight": 8, "ten": 10, "twelve": 12, "twenty": 20}


class LLMItem(BaseModel):
    item_id: str
    qty: int


class LLMClaim(BaseModel):
    competitor: str
    claimed_pct_below_our_list: Optional[float] = None
    claimed_price: Optional[float] = None


class LLMRequest(BaseModel):
    equipment: List[LLMItem] = Field(default_factory=list)
    requested_discount_pct: Optional[float] = None
    payment_terms_days: Optional[int] = None
    wants_amc_years: Optional[int] = None
    competitor_claims: List[LLMClaim] = Field(default_factory=list)


def last_buyer_text(state: dict) -> str:
    for m in reversed(state.get("messages", [])):
        if m["role"] == "buyer":
            return m["text"]
    return ""


def _num(tok: str) -> int:
    return int(tok) if tok.isdigit() else WORD_NUM.get(tok.lower(), 0)


def parse_rules(text: str) -> LLMRequest:
    t = text.lower()
    items = []
    for item_id, words in ITEM_WORDS.items():
        m = re.search(rf"\b(\d+|{'|'.join(WORD_NUM)})\b(?!\s*(?:tr|cfm|w)\b)(?![\d,])\s*(?:x\s*)?(?:\d[\d,]*\s*(?:tr|cfm)\s|[a-z]+\s){{0,3}}?(?:{words})\b", t)
        if m and _num(m.group(1)):
            items.append(LLMItem(item_id=item_id, qty=_num(m.group(1))))
    claims = []
    for name, pat in COMPETITORS.items():
        m = re.search(rf"{pat}\D{{0,60}}?(\d+(?:\.\d+)?)\s*%", t) or \
            re.search(rf"(\d+(?:\.\d+)?)\s*%\s*(?:cheaper|less|lower|below)\D{{0,40}}{pat}", t)
        if m:
            claims.append(LLMClaim(competitor=name, claimed_pct_below_our_list=float(m.group(1))))
        elif re.search(pat, t):
            claims.append(LLMClaim(competitor=name))
    claim_pcts = {c.claimed_pct_below_our_list for c in claims}
    disc = None
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*%\s*(?:off|discount)|(?:discount|off)\s*(?:of\s*)?(\d+(?:\.\d+)?)\s*%|make it\s*(\d+(?:\.\d+)?)\s*%", t):
        val = float(next(g for g in m.groups() if g))
        if val not in claim_pcts or disc is None:
            disc = val
    if disc is None:      # "18 percent", "settle at 18", "how about 18?", "meet us at 18"
        m = re.search(r"(\d+(?:\.\d+)?)\s*(?:percent|per cent|pc)\b", t) or re.search(
            r"(?:settle|meet (?:us|me)|agree|how about|what about|come (?:down )?to|go (?:up )?to|make it|"
            r"at least|we can do|do it (?:at|for))\s*(?:at|on|for)?\s*(\d{1,2}(?:\.\d+)?)\b(?!\s*(?:%|days?|tr|cfm|"
            r"years?|yrs?|units?|x|lakh|crore|ahus?|chillers?|months?|hours?))", t)
        if m and float(m.group(1)) <= 40 and not re.search(rf"net\s*-?\s*{re.escape(m.group(1))}\b", t):
            disc = float(m.group(1))
    if disc is None and not claims:
        bare = re.search(r"(\d+(?:\.\d+)?)\s*%", t)
        disc = float(bare.group(1)) if bare else None
    terms = re.search(r"net\s*-?\s*(\d{2,3})|(\d{2,3})\s*days?\s*(?:credit|payment)", t)
    amc = re.search(r"(\d|three|five|one)[\s-]*(?:year|yr)s?\s*amc|amc\D{0,15}(\d|three|five)[\s-]*(?:year|yr)", t)
    return LLMRequest(
        equipment=items, requested_discount_pct=disc,
        payment_terms_days=int(next(g for g in terms.groups() if g)) if terms else None,
        wants_amc_years=_num(next(g for g in amc.groups() if g)) if amc else None,
        competitor_claims=claims)


def merge(prev: dict, new: LLMRequest, customer_id: str, text: str) -> dict:
    prev = prev or {}
    valid_ids = set(ITEM_WORDS)
    eq = [EquipmentLine(item_id=i.item_id, qty=i.qty) for i in new.equipment if i.item_id in valid_ids and i.qty > 0]
    req = BuyerRequest(
        customer_id=customer_id,
        equipment=eq or [EquipmentLine(**e) for e in prev.get("equipment", [])],
        requested_discount_pct=new.requested_discount_pct if new.requested_discount_pct is not None
        else prev.get("requested_discount_pct", 0),
        payment_terms_days=new.payment_terms_days or prev.get("payment_terms_days", 30),
        wants_amc_years=new.wants_amc_years or prev.get("wants_amc_years"),
        competitor_claims=[CompetitorClaim(**c.model_dump()) for c in new.competitor_claims]
        or [CompetitorClaim(**c) for c in prev.get("competitor_claims", [])],
        raw_text=text,
    ).model_dump()
    # NG-2.14: what THIS message asked for. The standing ask above is history for context only;
    # each round negotiates on the latest message.
    levers = G.ask_levers(text)
    req["asked_now"] = {"levers": sorted(levers),
                        "discount_pct": new.requested_discount_pct if "discount" in levers else None,
                        "terms_days": new.payment_terms_days if "terms" in levers else None,
                        "previous_discount_pct": prev.get("requested_discount_pct")}
    return req


def parse_request(text: str, customer_id: str, previous: Optional[dict] = None,
                  dropped: Optional[list] = None) -> tuple[dict, str]:
    llm_out = structured_call(LLMRequest, load_prompt("parser") + "\nNever guess: only extract values written in "
                              "the message (guardrail NG-4.1).", text)
    method = "llm" if llm_out else "rules"
    if llm_out:     # NG-4.1: every LLM-extracted value must really be in the buyer's text
        llm_out, lost = G.ground_parse(llm_out, parse_rules(text), text)
        if lost and dropped is not None:
            dropped += lost
        method = "llm_grounded" if lost else "llm"
    return merge(previous, llm_out or parse_rules(text), customer_id, text), method


def parser_node(state: dict) -> dict:
    dropped: list = []
    req, method = parse_request(last_buyer_text(state), state["customer_id"], state.get("buyer_request"), dropped)
    guard = [G.audit("parser_values_dropped", "NG-4.1", "LLM extracted values not in the buyer's text: "
                     + ", ".join(dropped))] if dropped else []
    return {"buyer_request": req, "retries": 0,
            "audit_log": guard + [{"agent": "parser", "event": "parsed", "method": method,
                           "requested": req["requested_discount_pct"],
                           "asked_now": req["asked_now"]["levers"],
                           "summary": f"this message asks about {', '.join(req['asked_now']['levers'])}; "
                                      f"{len(req['equipment'])} item lines, {req['requested_discount_pct']:g}% off, "
                                      f"Net {req['payment_terms_days']}, claims {len(req['competitor_claims'])}"}]}
