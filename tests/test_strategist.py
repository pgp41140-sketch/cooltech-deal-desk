from unittest.mock import patch

from app.agents import strategist as S
from app.agents.competitor_pricing import build_market_brief
from app.agents.customer_value import build_profile
from app.agents.margin_guard import check_offer
from app.llm import structured_call
from app.schemas import Offer
from conftest import FakeLLM
from scenarios import CIPLA_REQUEST as R


def state(req=R, cid="C001", offers_made=0, **kw):
    return {"buyer_request": req, "customer_profile": build_profile(cid, req),
            "market_brief": build_market_brief(req), "offer_history": [{}] * offers_made, **kw}


def strat(out):
    return [e for e in out["audit_log"] if e["agent"] == "strategist"][-1]


def test_concession_ladder_stops_at_ceiling_after_two_moves():
    d = [strat(S.strategist_node(state(NO_CLAIM if n else R, offers_made=n)))["discount_pct"] for n in range(4)]
    assert d == [7, 8.5, 10, 10]   # opening + at most 2 increases (NG-2.11), never past the 10% ceiling


def test_never_gives_more_than_asked():
    out = S.strategist_node(state({**R, "requested_discount_pct": 6}))
    assert strat(out)["discount_pct"] == 6


def test_every_package_passes_margin_guard():
    for n in range(3):
        for p in S.build_packages(state(offers_made=n)):
            assert check_offer(Offer(**p["offer"]))["decision"] == "APPROVE"


def test_only_asked_levers_are_in_the_package():
    out = S.strategist_node(state(offers_made=3))       # Cipla asked for 22% off and Net 90, nothing else
    o = out["proposed_offer"]
    assert o["equipment"][0]["discount_pct"] == 10 and o["free_installation"]
    assert o["amc"]["years"] == 3 and o["amc"]["tr"] == 200
    assert o["payment_terms_days"] == 45                   # asked: payment terms move
    assert o["warranty_extension_months"] == 0 and o["free_training_days"] == 0   # not asked: unchanged
    assert o["milestones"]["advance_pct"] == 30


NO_CLAIM = {**R, "raw_text": "Give us 22% off and Net 90 or we walk."}    # same asks, no competitor claim


def test_asked_levers_move_until_their_maximum_then_final_price():
    prev, hist = None, []
    for n in range(4):
        out = S.strategist_node(state(NO_CLAIM if n else R, offers_made=n, last_sent_offer=prev, offer_history=hist))
        if n in (1, 2):
            assert strat(out)["changes"], f"round {n + 1} repeated the last offer"
            assert "What's new in this offer" in out["draft_message"]
        prev = out["proposed_offer"]
        hist = hist + [{"offer": prev}]
    assert out.get("final_price_stated") and "maximum I can do" in out["draft_message"]
    assert prev["equipment"][0]["discount_pct"] == 10 and prev["payment_terms_days"] == 60


def test_best_and_final_when_nothing_left():
    only_price = {**R, "raw_text": "Give us 22% off."}
    prev = S.strategist_node(state(only_price, offers_made=6))["proposed_offer"]
    out = S.strategist_node(state(only_price, offers_made=7, last_sent_offer=prev))
    assert strat(out)["event"] == "best_and_final"
    assert "best and final" in out["draft_message"]
    assert "maximum I can do" in out["draft_message"] and out["final_price_stated"]   # NG-2.13


def test_messages_never_repeat_across_rounds():
    msgs, prev, hist = [], None, []
    for n in range(4):                       # the buyer repeats the Voltas bluff every round
        out = S.strategist_node(state(offers_made=n, last_sent_offer=prev, offer_history=hist))
        hist = hist + [{"offer": out["proposed_offer"]}]
        msgs.append(out["draft_message"])
        prev = out["proposed_offer"]
    assert len(set(msgs)) == len(msgs)


def test_slow_payer_gets_net30():
    req = {"customer_id": "C004", "equipment": [{"item_id": "EQ-CT-150", "qty": 2}],
           "requested_discount_pct": 20, "payment_terms_days": 60}
    out = S.strategist_node(state(req, "C004"))
    assert out["proposed_offer"]["payment_terms_days"] == 30


def test_template_message_is_buyer_safe():
    msg = S.strategist_node(state())["draft_message"]
    assert "margin" not in msg.lower() and "POL-" not in msg
    assert "written quote" in msg          # bluff answered politely (POL-12.1)
    assert "competitive benchmark" in msg and "Voltas typically quotes" in msg     # NG-6.5


def test_bluff_earns_no_discount_and_is_answered_with_benchmark():
    """NG-6.2 / NG-6.5: 'Voltas is 20% cheaper' is below anything Voltas quotes -> discount held, data shown."""
    first = S.strategist_node(state())
    prev = first["proposed_offer"]
    out = S.strategist_node(state(offers_made=1, last_sent_offer=prev, offer_history=[{"offer": prev}]))
    assert out["proposed_offer"]["equipment"][0]["discount_pct"] == prev["equipment"][0]["discount_pct"]
    assert "does not match our data" in out["draft_message"] and "lowest price we have seen from Voltas" in out["draft_message"]
    assert {e["event"] for e in out["audit_log"]} >= {"competitor_claim_rejected", "competitor_benchmark_quoted"}
    assert not out.get("final_price_stated")


def test_plausible_claim_can_move_the_discount():
    """NG-6.6: a claim inside the market range (Voltas 9% below list) may earn a normal concession step."""
    req = {**R, "competitor_claims": [{"competitor": "Voltas", "claimed_pct_below_our_list": 9}],
           "raw_text": "Voltas is 9% below your list price. Can you do better on the discount?"}
    prev = S.strategist_node(state())["proposed_offer"]
    out = S.strategist_node(state(req, offers_made=1, last_sent_offer=prev, offer_history=[{"offer": prev}]))
    assert out["proposed_offer"]["equipment"][0]["discount_pct"] > prev["equipment"][0]["discount_pct"]
    assert "in line with the market" in out["draft_message"]


def test_vague_or_unnamed_claims_are_unverifiable():
    from app.agents.competitor_pricing import judge_claim
    assert judge_claim({"competitor": "Blue Star"}, R["equipment"])["verdict"] == "unverifiable"
    from app import guardrails as G
    claims = G.round_claims({"buyer_request": {"raw_text": "Another vendor gave us a better price"}, "market_brief": {}})
    assert claims and G.claim_blocks_discount(claims, "Another vendor gave us a better price")


def _with_llm(fake, st):
    with patch.object(S, "structured_call", lambda s, sys, u: structured_call(s, sys, u, llm=fake)):
        return S.strategist_node(st)


def test_llm_message_used_when_safe():
    fake = FakeLLM({"StrategistChoice": S.StrategistChoice(
        choice=0, message="We can offer 7% off with free installation and a 3-year AMC.")})
    out = _with_llm(fake, state())
    assert out["audit_log"][-1]["method"] == "llm" and out["draft_message"].startswith("We can offer 7%")


def test_llm_message_rejected_if_it_leaks_or_invents_numbers():
    leak = FakeLLM({"StrategistChoice": S.StrategistChoice(choice=0, message="Our margin is thin, sorry.")})
    assert _with_llm(leak, state())["audit_log"][-1]["method"] == "llm_rejected_by_output_check"
    invent = FakeLLM({"StrategistChoice": S.StrategistChoice(choice=0, message="Fine, 20% off it is!")})
    out = _with_llm(invent, state())
    assert out["audit_log"][-1]["method"] == "llm_rejected_by_output_check"
    assert "20% off" not in out["draft_message"]
