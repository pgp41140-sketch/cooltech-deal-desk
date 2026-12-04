"""Negotiation guardrails (data/negotiation_guardrails.md, app/guardrails.py)."""
import re
from pathlib import Path

import pytest

from app import guardrails as G
from app.agents import strategist as S
from app.agents.competitor_pricing import build_market_brief
from app.agents.customer_value import build_profile
from app.agents.parser import LLMClaim, LLMItem, LLMRequest, parse_rules
from scenarios import CIPLA_REQUEST as R

ROOT = Path(__file__).resolve().parents[1]
OFFER = {"equipment": [{"item_id": "EQ-AHU-10K", "qty": 4, "discount_pct": 10}], "payment_terms_days": 45,
         "free_installation": True, "free_training_days": 1, "warranty_extension_months": 0,
         "milestones": {"advance_pct": 30}}


# ---------- the rulebook ----------

def test_every_code_guardrail_is_enforced_somewhere_in_the_code():
    ids = re.findall(r"\*\*(NG-\d+\.\d+)\*\* \[code\]", G.guardrails_text())
    assert len(ids) >= 25
    code = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "app").rglob("*.py"))
    missing = [i for i in ids if not re.search(rf"{re.escape(i)}\b", code)]
    assert not missing, missing


def test_guardrails_go_into_the_llm_prompt():
    block = G.prompt_block()
    assert "NG-1.1" in block and "NG-3.3" in block and "MUST follow" in block


# ---------- NG-1: only explicit acceptance ends the deal ----------

@pytest.mark.parametrize("text", ["ok, deal", "Alright, that works for us. Let's go ahead with this package.",
                                  "We accept. Send the purchase order.", "Agreed, let's sign.",
                                  "Deal at 10%, let's sign."])
def test_explicit_acceptance(text):
    assert G.is_explicit_acceptance(text, OFFER)


@pytest.mark.parametrize("text", ["Agreed in principle.", "Deal if you do 12%.", "Fine, but Net 60.",
                                  "Deal at 12%", "Okay?", "No deal.", "We can't accept this.",
                                  "Make it 15% off", "Good offer, still need more.", ""])
def test_conditional_or_counter_is_not_acceptance(text):
    assert not G.is_explicit_acceptance(text, OFFER)


def test_cannot_close_without_an_offer_on_the_table():
    ok, why = G.can_close({"buyer_action": "accept", "messages": []})
    assert not ok and "no offer" in why
    ok, _ = G.can_close({"buyer_action": "walk", "last_sent_offer": OFFER, "messages": []})
    assert not ok


# ---------- NG-3: anti-hallucination output check ----------

ALLOWED = "10% off equipment, total ₹64,14,000, Net 45, 8-hour response, 3-year AMC, Voltas claim 20%"


def rules(msg, **kw):
    return {v["rule"] for v in G.check_message(msg, ALLOWED, OFFER, competitors_in_play=["Voltas"], **kw)}


def test_clean_message_passes():
    assert rules("We can do 10% off with a 3-year AMC and 8-hour response, total ₹64,14,000. Shall we go ahead?") == set()


@pytest.mark.parametrize("msg,rule", [
    ("We can do 12% off. Shall we go ahead?", "NG-3.2"),                         # invented %
    ("The total is ₹59,00,000. Shall we sign?", "NG-3.3"),                       # invented rupees
    ("We can offer Net 60. Shall we sign?", "NG-3.4"),                           # invented Net days
    ("We'll add free spares too. Shall we sign?", "NG-3.5"),                     # not free in the offer
    ("We guarantee the lowest price. Shall we sign?", "NG-3.6"),                 # promise
    ("This offer expires Friday. Shall we sign?", "NG-3.6"),                     # invented deadline
    ("Voltas is unreliable. Shall we sign?", "NG-3.7"),                          # disparaging
    ("Daikin would charge more. Shall we sign?", "NG-3.7"),                      # competitor not in play
    ("Our margin is thin. Shall we sign?", "NG-3.8"),                            # leak
    ("Take it or leave it.", "NG-1.7"),                                          # ending
    ("Here is our offer at 10%.", "NG-1.7"),                                     # no next step
])
def test_hallucinations_and_bad_conduct_are_caught(msg, rule):
    assert rule in rules(msg)


def test_llm_led_mode_may_not_write_rupees_and_may_not_repeat():
    msg = "Total ₹64,14,000. Shall we go ahead?"
    assert "NG-3.3" in rules(msg, allow_rupees=False)
    assert "NG-2.9" in rules("Shall we go ahead today?", previous=["Shall we go ahead today?"])


def test_code_written_messages_pass_their_own_guardrails():
    st = {"buyer_request": R, "customer_profile": build_profile("C001", R),
          "market_brief": build_market_brief(R), "offer_history": [], "messages": []}
    out = S.rules_strategist(st)
    facts = S.describe({"label": "x", "offer": out["proposed_offer"],
                        "discount_pct": out["proposed_offer"]["equipment"][0]["discount_pct"]})
    v = G.check_message(out["draft_message"], S.allowed_facts_text(st, facts), out["proposed_offer"], [],
                        S.competitors_in_play(st))
    assert v == []


# ---------- NG-2: levers and pacing ----------

def test_concessions_shrink_and_stall_when_buyer_does_not_move():
    hist = [{"offer": {"equipment": [{"discount_pct": d}]}} for d in (6, 7.5, 8.5)]
    assert G.max_discount_step({"offer_history": hist[:1]}) == 2.0
    assert G.max_discount_step({"offer_history": hist}) == 1.0              # last step was 1 point
    stalled = {"offer_history": hist, "audit_log": [{"agent": "parser", "requested": 12},
                                                    {"agent": "parser", "requested": 12}]}
    assert G.max_discount_step(stalled) == 0.5


def test_no_take_backs():
    prev = {**OFFER, "free_training_days": 1}
    worse = {**OFFER, "equipment": [{"discount_pct": 8}], "free_training_days": 0}
    assert len(G.regressions(prev, worse)) == 2 and G.regressions(prev, prev) == []


def test_three_year_spares_lever_is_policy_safe():
    from app.agents.margin_guard import check_offer
    from app.schemas import Offer
    st = {"buyer_request": R, "customer_profile": build_profile("C001", R),
          "market_brief": build_market_brief(R), "offer_history": []}
    base = Offer(**S.build_packages(st)[0]["offer"])
    base = S._apply_give(base, "spares8", False, 30)
    nxt = S._apply_give(base, "spares3yr", False, 30)
    assert nxt.spares_contract.years == 3 and nxt.spares_contract.discount_pct == 10
    assert S._acceptable(check_offer(nxt))


# ---------- NG-4: the parser may not invent values ----------

def test_llm_parser_values_must_be_in_the_text():
    text = "We need 4 AHUs. Voltas is cheaper. Give us 15% off."
    fake = LLMRequest(equipment=[LLMItem(item_id="EQ-AHU-10K", qty=4), LLMItem(item_id="EQ-CHL-100", qty=7)],
                      requested_discount_pct=25, payment_terms_days=90,
                      competitor_claims=[LLMClaim(competitor="Voltas", claimed_pct_below_our_list=30),
                                         LLMClaim(competitor="Daikin")])
    out, dropped = G.ground_parse(fake, parse_rules(text), text)
    assert out.requested_discount_pct == 15 and out.payment_terms_days is None
    assert [(i.item_id, i.qty) for i in out.equipment] == [("EQ-AHU-10K", 4)]
    assert [c.competitor for c in out.competitor_claims] == ["Voltas"]
    assert out.competitor_claims[0].claimed_pct_below_our_list is None
    assert len(dropped) == 5


def test_tracing_uses_agent_address_not_project(monkeypatch):
    from app import tracing
    for k in ("LANGSMITH_ENDPOINT", "LANGSMITH_AGENT_ID", "LANGSMITH_AGENT_ENVIRONMENT"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "test-key")
    monkeypatch.setenv("LANGSMITH_PROJECT", "cooltech-deal-desk")
    tracing.configure()
    import os
    assert os.environ["LANGSMITH_ENDPOINT"] == "https://api.smith.langchain.com"
    assert os.environ["LANGSMITH_AGENT_ID"] == "cool-tech"
    assert os.environ["LANGSMITH_AGENT_ENVIRONMENT"] == "local"
    assert "LANGSMITH_PROJECT" not in os.environ
    assert "agent cool-tech, local" in tracing.destination()
    from langsmith import address
    assert address.address_from_env() is not None        # the SDK accepts the address
