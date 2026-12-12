"""LLM-led strategy: the LLM decides each round's negotiation move.

How it stays safe:
1. CODE builds a menu of moves from the current offer. Every move on the menu is
   already priced and checked by Margin Guard, and discounts are capped at the
   customer's justified ceiling. So any move the LLM picks is allowed by policy.
2. The LLM reads the buyer's message, the customer profile and the market brief,
   then picks up to 2 moves (for example "concede_1" + "add_warranty", or
   "hold_firm" to argue value instead of conceding) and writes the message.
3. Code applies the moves, Margin Guard checks the result again in the graph,
   and the message passes the same output check as before (no costs/margins, no
   invented numbers). If anything fails, the rule-based Strategist takes over.
"""
from difflib import SequenceMatcher
from typing import Dict, List, Optional

from pydantic import BaseModel, Field

from app import guardrails as G
from app.agents import strategist as S
from app.agents.margin_guard import check_offer
from app.llm import load_prompt, structured_call
from app.schemas import Offer
from app.tools.pricing_calc import format_inr

MAX_MOVES = 2
MAX_STEP_PER_ROUND = 2.0      # never concede more than 2 points of discount in one round
GIVE_TEXT = {
    "training": "add one free day of operator training",
    "warranty": "add a free 12-month warranty extension",
    "spares8": "improve the spares rate contract to 8% off",
    "net45": "ease payment terms to Net 45",
    "advance20": "reduce the advance to 20% (20/70/10 milestones)",
    "spares3yr": "lock spares prices for 3 years at 10% off (buyer commits to a longer spares contract)",
}
# "Get" moves: keep the offer, ask for a commitment in return (NG-2.7). They change no numbers.
ASK_TEXT = {
    "ask_commitment": "keep the terms, ask the buyer to commit (sign this week / confirm the PO) before moving further",
    "ask_priorities": "keep the terms, ask which part of the package matters most so the next move targets it",
}


class StrategyDecision(BaseModel):
    moves: List[str] = Field(description="1 or 2 move keys from the menu, e.g. ['concede_1', 'add_training']")
    reasoning: str = Field(description="One or two sentences: why these moves, for the sales team (not the buyer)")
    message: str = Field(description="The persuasive message to the buyer")


def _disc(o: Offer) -> float:
    return o.equipment[0].discount_pct if o.equipment else 0.0


def _ok(o: Offer) -> bool:
    return S._acceptable(check_offer(o))


def build_menu(state: dict) -> tuple[Optional[Offer], Dict[str, dict]]:
    """NG-2.1: the only levers the LLM can pull. NG-2.5: discounts capped at the ceiling and the ask.
    Current offer + {move_key: {"offer": Offer, "text": description}} — every entry policy-safe."""
    req, profile = state["buyer_request"], state["customer_profile"]
    if not req.get("equipment"):
        return None, {}
    by_term = {int(k): v for k, v in profile["ceiling_by_amc_term"].items()}
    slow = profile.get("payment", {}).get("slow_payer", False)
    asked_terms = req.get("payment_terms_days") or 30
    requested = req.get("requested_discount_pct") or 0
    prev = state.get("last_sent_offer")
    if prev:                     # NG-2.14: only this message's ask counts in later rounds
        requested = G.current_ask(req)["discount_pct"] or 0
    menu: Dict[str, dict] = {}

    if not prev:  # opening move: how high to open, plus an optional give
        base = S.build_packages({**state, "offer_history": []})
        base = next((p for p in base if p["label"] == "3yr_bundle"), None)
        if not base:
            return None, {}
        cur = Offer(**base["offer"])
        ceiling = by_term[3]
        for pct in (60, 70, 80):
            d = S._round_half(ceiling * pct / 100)
            if requested:
                d = min(d, requested)
            o, _ = S._settle(S._with_discount(cur, d))
            if o:
                menu[f"open_{pct}"] = {"offer": o, "text": f"open at {_disc(o):g}% off equipment "
                                                           f"({pct}% of the room we have)"}
        cur = menu.get("open_70", next(iter(menu.values()), {"offer": cur}))["offer"]
    else:
        cur = Offer(**prev)
        ceiling = by_term[5 if cur.amc and cur.amc.years >= 5 else 3]
        d0 = _disc(cur)
        max_step = G.max_discount_step(state)        # NG-2.2 / NG-2.3: shrinking concessions
        focus = G.ask_focus(req.get("raw_text", ""))
        if not focus["price"] or G.discount_rounds_used(state) >= G.MAX_DISCOUNT_ROUNDS:
            max_step = 0                             # NG-2.10 / NG-2.11: no discount move this round
        if G.claim_blocks_discount(G.round_claims(state), req.get("raw_text", "")):
            max_step = 0                             # NG-6.2: a claim our benchmark does not support earns nothing
        menu["hold_firm"] = {"offer": cur, "text": "keep the same terms and argue value instead of conceding"}
        for key, text in ASK_TEXT.items():
            menu[key] = {"offer": cur, "text": text}
        if any(c["verdict"] != "plausible" for c in state.get("market_brief", {}).get("claim_assessments", [])):
            menu["ask_written_quote"] = {"offer": cur, "text": "keep the terms, ask for the competitor's written "
                                                              "quote to compare like-for-like"}
        for step in (0.5, 1.0, 2.0):
            if step > max_step:
                continue
            d = min(ceiling, d0 + step)
            if d > d0:
                o = S._with_discount(cur, d)
                if _ok(o):
                    menu[f"concede_{step:g}"] = {"offer": o, "text": f"raise equipment discount {d0:g}% -> {d:g}%"}
        if requested and d0 < requested <= min(ceiling, d0 + min(MAX_STEP_PER_ROUND, max_step)):
            o = S._with_discount(cur, requested)
            if _ok(o):
                menu["match_ask"] = {"offer": o, "text": f"agree to the buyer's {requested:g}%"}
        if cur.amc and cur.amc.years == 3 and by_term[5] > d0 and max_step > 0:
            d5 = min(by_term[5], d0 + min(MAX_STEP_PER_ROUND, max_step))
            o = S._with_discount(cur.model_copy(update={"amc": cur.amc.model_copy(update={"years": 5})}), d5)
            if _ok(o):
                menu["switch_5yr"] = {"offer": o, "text": f"offer {d5:g}% if they sign a 5-year AMC instead of 3"}
        menu["best_and_final"] = {"offer": cur, "text": "declare this the best and final offer (no change)"}

    levers = G.ask_levers(req.get("raw_text", ""))        # NG-2.10: only levers the buyer asked about
    give_lever = {"training": "training", "warranty": "warranty", "spares8": "spares", "spares3yr": "spares",
                  "net45": "terms", "advance20": "advance"}
    if not prev and "discount" not in levers:
        menu = {"open_standard": {"offer": S._with_discount(cur, 0), "text": "open with the standard package, "
                                  "no equipment discount (the buyer has not asked for one)"}}
        cur = menu["open_standard"]["offer"]
    if prev and "amc_term" not in levers:
        menu.pop("switch_5yr", None)
    for give, text in GIVE_TEXT.items():
        if give_lever[give] not in levers:
            continue
        nxt = S._apply_give(cur, give, slow, asked_terms)
        if nxt is not None and _ok(nxt):
            menu[f"add_{give}"] = {"offer": nxt, "text": text, "give": give}
    return cur, menu


def apply_moves(cur: Offer, menu: Dict[str, dict], moves: List[str], state: dict) -> tuple[Offer, List[str]]:
    """Apply up to 2 valid moves. Discount moves set the discount/term; give moves add a give."""
    profile, req = state["customer_profile"], state["buyer_request"]
    slow = profile.get("payment", {}).get("slow_payer", False)
    asked_terms = req.get("payment_terms_days") or 30
    used, offer = [], cur
    for m in [m for m in moves if m in menu][:MAX_MOVES]:
        if m.startswith("add_"):
            nxt = S._apply_give(offer, menu[m]["give"], slow, asked_terms)
        else:
            chosen = menu[m]["offer"]
            nxt = S._with_discount(offer, _disc(chosen))
            if chosen.amc and offer.amc and chosen.amc.years != offer.amc.years:
                nxt = nxt.model_copy(update={"amc": offer.amc.model_copy(update={"years": chosen.amc.years})})
        if nxt is not None and _ok(nxt):
            offer, used = nxt, used + [m]
    return offer, used


def policy_for_round(state: dict, k: int = 5) -> List[dict]:
    """Fresh policy lookup every round, on the buyer's latest words, so newly added rules apply at once."""
    from app.tools.rag import get_policy_rag
    rag = get_policy_rag()
    seen, out = set(), []
    raw = (state.get("buyer_request") or {}).get("raw_text") or ""
    for h in rag.search(raw, k=k) + list(state.get("policy_context") or []):
        if h["rule_id"] not in seen and rag.get_rule(h["rule_id"]):
            seen.add(h["rule_id"])
            out.append({**h, "text": rag.get_rule(h["rule_id"]).text})   # always the current wording
    return out[:k + 3]


def llm_strategy(state: dict, llm=None) -> Optional[dict]:
    """Returns a strategist_node-style result, or None to fall back to the rule-based Strategist."""
    cur, menu = build_menu(state)
    if not menu:
        return None
    req, profile, brief = state["buyer_request"], state["customer_profile"], state.get("market_brief", {})
    offers_made = len(state.get("offer_history", []))
    walk = state.get("buyer_action") == "walk"
    facts = S.describe({"label": "current", "offer": cur.model_dump(), "discount_pct": _disc(cur)})
    menu_text = "\n".join(f"- {k}: {v['text']}" for k, v in menu.items())
    rules = policy_for_round(state)
    rules_text = "\n".join(f"- {r['text']}" for r in rules)
    user = (
        f"Round {offers_made + 1}. The negotiation continues until the buyer explicitly accepts (NG-1.1)"
        f"{'; a sales manager has been notified (POL-13.2)' if state.get('manager_notified') else ''}.\n"
        f"{'The buyer just threatened to walk away: retention mode (NG-1.3), keep the door open, no panic concession.' if walk else ''}\n"
        f"Buyer's latest message: {req.get('raw_text')}\n"
        f"{S._ask_line(req, bool(state.get('last_sent_offer')))}\n"
        f"Customer profile: {profile.get('summary')}\nWhat they value: {profile.get('values')}\n"
        f"Bargaining chips: {profile.get('bargaining_chips')}\nMarket brief: {brief.get('summary')}\n"
        f"Current offer on the table: {facts}\n"
        f"Facts you may use about CoolTech and competitors: {brief.get('differentiators')}\n"
        f"Company policy that applies to this ask (latest version, follow it; never quote rule IDs):\n{rules_text}\n\n"
        f"MOVE MENU (pick 1-2 keys, exactly as written):\n{menu_text}")
    d = structured_call(StrategyDecision, load_prompt("llm_strategy") + G.prompt_block(), user, llm=llm)
    if not d:
        return None
    offer, used = apply_moves(cur, menu, d.moves, state)
    if not used:
        return None
    pkg = {"label": f"{offer.amc.years}yr_bundle" if offer.amc else "equipment_only",
           "offer": offer.model_dump(), "discount_pct": _disc(offer), "tcv": check_offer(offer)["tcv"],
           "gives": [m[4:] for m in used if m.startswith("add_")]}
    prev = state.get("last_sent_offer")
    changes = S.changes_since(prev, pkg["offer"])
    is_final = bool(prev) and not changes
    final_count = sum(1 for e in state.get("audit_log", []) if e.get("event") == "best_and_final")
    reference = S.template_message(pkg, None, req, brief, profile, offers_made, changes, is_final, final_count)
    new_facts = S.describe(pkg)
    allowed = " ".join([reference, str(facts), str(new_facts), " ".join(v["text"] for v in menu.values()),
                        S.allowed_facts_text(state, new_facts)])
    # NG-3.3: the LLM writes the persuasion, code appends the exact figures
    violations = G.check_message(d.message, allowed, pkg["offer"], S.previous_messages(state),
                                 S.competitors_in_play(state), allow_rupees=False)
    violations += G.stale_ask_violations(d.message, req, bool(state.get("last_sent_offer")))
    if not S.message_is_safe(d.message, [pkg], allowed):
        violations.append({"rule": "NG-3.2", "detail": "percentage not offered"})
    composed = d.message.rstrip() + "\n" + S.package_line(new_facts)
    if not violations and any(SequenceMatcher(None, composed, p).ratio() >= G.SIMILARITY_LIMIT
                              for p in S.previous_messages(state)):
        violations.append({"rule": "NG-2.9", "detail": "repeats an earlier message"})
    safe = not violations          # NG-3.10: any violation -> the code-written message is sent
    message = composed if safe else reference
    return {
        "proposed_offer": pkg["offer"], "alternatives": [], "draft_message": message,
        "contract_term": offer.amc.years if offer.amc else None,
        "payment_milestones": pkg["offer"]["milestones"],
        "audit_log": [G.audit("llm_message_rejected", v["rule"], v["detail"]) for v in violations] + [
                      {"agent": "strategist", "event": "best_and_final" if is_final else "proposed",
                       "method": "llm_strategy" if safe else "llm_strategy_template_message",
                       "moves": used, "reasoning": d.reasoning, "changes": changes,
                       "package": pkg["label"], "discount_pct": pkg["discount_pct"], "gives": pkg["gives"],
                       "policy_used": [r["rule_id"] for r in rules],
                       "summary": f"LLM chose {', '.join(used)} -> {pkg['discount_pct']:g}% off, "
                                  f"TCV {format_inr(pkg['tcv'])}. Why: {d.reasoning}"}],
    }
