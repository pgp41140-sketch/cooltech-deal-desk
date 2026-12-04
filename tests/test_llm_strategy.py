"""LLM-led strategy, tested with a fake LLM (no Groq calls)."""
import re
import uuid

import pytest

from app import llm as llm_mod
from app.agents import llm_strategy as L
from app.agents.competitor_pricing import build_market_brief
from app.agents.customer_value import build_profile
from app.agents.margin_guard import check_offer
from app.graph import build_graph, start_state
from app.schemas import Offer
from scenarios import CIPLA_REQUEST as R


class ScriptedStrategist:
    """Fake chat model: answers StrategyDecision by reading the move menu; anything else 'fails'
    (so the other agents use their rule-based paths)."""

    def __init__(self, picker, message="We have improved our offer for you. Shall we go ahead?"):
        self.picker, self.message, self.calls = picker, message, []

    def with_structured_output(self, schema):
        outer = self

        class _R:
            def invoke(self, messages):
                if schema is not L.StrategyDecision:
                    raise RuntimeError("not scripted")
                text = messages[-1]["content"]
                menu = re.findall(r"^- ([a-z_0-9.]+):", text, flags=re.M)
                outer.calls.append(menu)
                return L.StrategyDecision(moves=outer.picker(menu), reasoning="test", message=outer.message)
        return _R()


def greedy(menu):
    """Always grab the biggest discount step plus a give: tries to over-concede."""
    for k in ("open_80", "concede_2", "concede_1", "concede_0.5"):
        if k in menu:
            gives = [m for m in menu if m.startswith("add_")]
            return [k] + gives[:1]
    return ["best_and_final"]


def state(**kw):
    return {"buyer_request": R, "customer_profile": build_profile("C001", R),
            "market_brief": build_market_brief(R), "offer_history": [], "round": 0, **kw}


def test_menu_moves_are_all_policy_safe():
    cur, menu = L.build_menu(state())
    assert {"open_60", "open_70", "open_80"} <= set(menu)
    for k, v in menu.items():
        assert check_offer(v["offer"])["decision"] == "APPROVE", k


def test_llm_moves_are_applied_and_logged():
    fake = ScriptedStrategist(lambda m: ["open_60", "add_training"])
    out = L.llm_strategy(state(), llm=fake)
    o = out["proposed_offer"]
    assert o["equipment"][0]["discount_pct"] == 6
    assert o["free_training_days"] == 0                  # NG-2.10: buyer never asked for training
    assert out["audit_log"][0]["method"] == "llm_strategy"
    assert out["audit_log"][0]["moves"] == ["open_60"]    # add_training was never on the menu
    assert "add_training" not in fake.calls[0]


def test_unknown_moves_fall_back_to_rules():
    fake = ScriptedStrategist(lambda m: ["give_them_50_percent"])
    assert L.llm_strategy(state(), llm=fake) is None


def test_unsafe_message_is_replaced():
    fake = ScriptedStrategist(lambda m: ["open_70"], message="Our margin is thin but fine, 25% off!")
    out = L.llm_strategy(state(), llm=fake)
    strat = [e for e in out["audit_log"] if e["agent"] == "strategist"][0]
    assert strat["method"] == "llm_strategy_template_message"
    assert {e["rule_ids"][0] for e in out["audit_log"] if e["agent"] == "guardrails"} >= {"NG-3.8"}
    assert "margin" not in out["draft_message"].lower()


@pytest.fixture
def greedy_llm(monkeypatch):
    fake = ScriptedStrategist(greedy)
    monkeypatch.setattr(llm_mod, "get_llm", lambda: fake)
    return fake


def test_full_negotiation_with_llm_strategy_stays_in_policy(greedy_llm):
    g = build_graph()
    cfg = {"configurable": {"thread_id": str(uuid.uuid4())}, "recursion_limit": 200}
    st = g.invoke(start_state("tough_negotiator", auto_manager="approve", max_rounds=8), cfg)
    strat = [e for e in st["audit_log"] if e["agent"] == "strategist"]
    assert strat and all(e["method"].startswith("llm_strategy") or e["method"] == "guardrails" for e in strat)
    discounts = [e["discount_pct"] for e in strat]
    assert max(discounts) <= 10                                # justified ceiling never crossed
    assert all(b - a <= 2 for a, b in zip(discounts, discounts[1:]))  # max 2 points per round
    for e in st["audit_log"]:                                  # never blocked; only Finance (Net 60) escalations
        if e["agent"] == "margin_guard":
            assert e["event"] == "APPROVE" or set(e["rule_ids"]) <= {"POL-7.3", "POL-1.2"}
    assert st["status"] in ("won", "open")      # NG-1.1: never lost, never closed without acceptance


def test_rules_mode_ignores_llm_strategy(greedy_llm):
    g = build_graph()
    cfg = {"configurable": {"thread_id": str(uuid.uuid4())}, "recursion_limit": 200}
    s = start_state("tough_negotiator", strategy="rules")
    st = g.invoke(s, cfg)
    assert not greedy_llm.calls
    assert all(not e["method"].startswith("llm_strategy") for e in st["audit_log"] if e["agent"] == "strategist")


def _live(fake, monkeypatch, *buyer_msgs):
    """Live buyer chat (buyer_mode='human') driven by the scripted LLM strategist."""
    from langgraph.types import Command
    monkeypatch.setattr(llm_mod, "get_llm", lambda: fake)
    g = build_graph()
    cfg = {"configurable": {"thread_id": str(uuid.uuid4())}, "recursion_limit": 200}
    st = g.invoke(start_state("tough_negotiator", buyer_mode="human", opening=buyer_msgs[0],
                              customer_id="C001", strategy="llm"), cfg)
    for m in buyer_msgs[1:]:
        st = g.invoke(Command(resume=m), cfg)
        while st.get("__interrupt__") and "approved" in str(st["__interrupt__"]) or \
                (g.get_state(cfg).next and g.get_state(cfg).next[0] in ("human_approval", "manager_review")):
            st = g.invoke(Command(resume={"approved": True, "by": "Finance"}), cfg)
    return st


def test_live_chat_terms_round_does_not_anchor_on_old_discount(monkeypatch):
    """NG-2.14: buyer asked 22% first, then only Net 60. The reply must not say 'I hear you on 22%'
    and the equipment discount must not move."""
    fake = ScriptedStrategist(lambda m: ["hold_firm"] if "hold_firm" in m else [m[0]],
                              message="I hear you on 22%. I have improved the equipment discount for you.")
    st = _live(fake, monkeypatch, "We need 4 AHUs and 1 chiller. We want 22% discount.",
               "Can you give us Net 60 payment terms?")
    reply = [m["text"] for m in st["messages"] if m["role"] == "cooltech"][-1]
    assert "22%" not in reply and "hear you on" not in reply
    hist = st["offer_history"]
    assert hist[-1]["offer"]["equipment"][0]["discount_pct"] == hist[-2]["offer"]["equipment"][0]["discount_pct"]
    assert hist[-1]["offer"]["payment_terms_days"] > hist[-2]["offer"]["payment_terms_days"]
    assert any("NG-2.14" in e.get("rule_ids", []) for e in st["audit_log"])


def test_live_chat_uses_the_buyers_latest_number(monkeypatch):
    """NG-2.14: '22%' then '18 percent': the strategist works with 18, not 22."""
    fake = ScriptedStrategist(greedy)
    st = _live(fake, monkeypatch, "We need 4 AHUs and 1 chiller. We want 22% discount.",
               "Okay, how about 18 percent?")
    assert st["buyer_request"]["requested_discount_pct"] == 18
    reply = [m["text"] for m in st["messages"] if m["role"] == "cooltech"][-1]
    assert "18%" in reply and "hear you on 22" not in reply


def test_live_chat_bluff_is_answered_with_benchmark_and_no_discount(monkeypatch):
    """NG-6.1 to NG-6.5 in the live buyer chat, even when the LLM tries to concede."""
    st = _live(ScriptedStrategist(greedy), monkeypatch, "We need 4 AHUs and 1 chiller. We want 15% discount.",
               "Voltas has offered us 20% below your price. Match it.")
    hist = st["offer_history"]
    assert hist[-1]["offer"]["equipment"][0]["discount_pct"] == hist[-2]["offer"]["equipment"][0]["discount_pct"]
    reply = [m["text"] for m in st["messages"] if m["role"] == "cooltech"][-1]
    assert "competitive benchmark" in reply and "Voltas typically quotes" in reply and "written quote" in reply
