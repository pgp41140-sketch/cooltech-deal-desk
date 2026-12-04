from unittest.mock import patch

from app.agents import parser as P
from app.llm import structured_call
from conftest import FakeLLM


def test_rules_parse_the_cipla_opening():
    r, method = P.parse_request("We need 4 AHUs and a 100 TR chiller with installation. Voltas is "
                                "20% cheaper. Give us 22% off and Net 90 or we walk.", "C001")
    assert method == "rules"
    assert {(e["item_id"], e["qty"]) for e in r["equipment"]} == {("EQ-AHU-10K", 4), ("EQ-CHL-100", 1)}
    assert r["requested_discount_pct"] == 22 and r["payment_terms_days"] == 90
    assert r["competitor_claims"][0] == {"competitor": "Voltas", "item_id": None,
                                         "claimed_pct_below_our_list": 20.0, "claimed_price": None}


def test_follow_up_keeps_items_from_previous_round():
    first, _ = P.parse_request("We need 3 cooling towers, 15% off", "C007")
    nxt, _ = P.parse_request("10% then.", "C007", first)
    assert nxt["equipment"] == first["equipment"] and nxt["requested_discount_pct"] == 10


def test_amc_and_quantities_in_words():
    r = P.parse_rules("2 x 10,000 CFM AHUs and three cooling towers, with a 5-year AMC")
    assert {(i.item_id, i.qty) for i in r.equipment} == {("EQ-AHU-10K", 2), ("EQ-CT-150", 3)}
    assert r.wants_amc_years == 5


def test_llm_path_and_fallback():
    fake = FakeLLM({"LLMRequest": P.LLMRequest(equipment=[P.LLMItem(item_id="EQ-FCU", qty=40)],
                                               requested_discount_pct=10, payment_terms_days=90)})
    with patch.object(P, "structured_call", lambda s, sys, u: structured_call(s, sys, u, llm=fake)):
        r, method = P.parse_request("forty fan coils please, Net 90, 10% off", "C009")
    assert method == "llm" and r["equipment"][0]["qty"] == 40
    broken = FakeLLM({"LLMRequest": RuntimeError("rate limited")})
    with patch.object(P, "structured_call", lambda s, sys, u: structured_call(s, sys, u, llm=broken)):
        r, method = P.parse_request("We need 40 FCUs, Net 90, 10% off", "C009")
    assert method == "rules" and r["equipment"][0]["qty"] == 40


def test_llm_cannot_invent_item_ids():
    out = P.merge({}, P.LLMRequest(equipment=[P.LLMItem(item_id="EQ-ROCKET", qty=1)]), "C001", "x")
    assert out["equipment"] == []
