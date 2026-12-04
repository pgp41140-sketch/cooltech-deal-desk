from app.agents.competitor_pricing import (benchmark_amc, benchmark_equipment, build_market_brief,
                                           competitor_pricing_node, differentiators, judge_claim)
from scenarios import CIPLA_REQUEST

LINES = CIPLA_REQUEST["equipment"]


def claim(comp, pct, item=None):
    return {"competitor": comp, "claimed_pct_below_our_list": pct, "item_id": item}


def test_equipment_benchmark():
    b = {x["item_id"]: x for x in benchmark_equipment(LINES)}
    ahu = b["EQ-AHU-10K"]
    assert len(ahu["competitors"]) == 3
    assert ahu["market_low_best"] == 552000          # Blue Star 600000 at 8% off
    assert ahu["our_premium_vs_market_pct"] > 0


def test_twenty_percent_claim_is_a_bluff():
    j = judge_claim(claim("Voltas", 20), LINES)
    assert j["verdict"] == "unlikely" and j["recommendation"] == "hold_price"


def test_realistic_claim_is_plausible_and_name_matching_is_loose():
    j = judge_claim(claim("bluestar", 8), LINES)
    assert j["competitor"] == "Blue Star" and j["verdict"] == "plausible"


def test_edge_claim_needs_written_quote():
    assert judge_claim(claim("Blue Star", 14), LINES)["verdict"] == "possible"


def test_unknown_competitor_and_unsold_item():
    assert judge_claim(claim("Frosty Inc", 30), LINES)["verdict"] == "unverifiable"
    assert judge_claim(claim("Blue Star", 5, "AMC-PREM"), [])["verdict"] == "unverifiable"


def test_claimed_price_supported():
    j = judge_claim({"competitor": "Daikin", "item_id": "EQ-CHL-100", "claimed_price": 970000}, LINES)
    assert j["verdict"] == "plausible"


def test_amc_benchmark_and_differentiators():
    amc = {a["tier"]: a for a in benchmark_amc()}
    assert amc["Comprehensive"]["our_response_hours"] == 8
    pros, cons = differentiators(["Voltas"])
    assert any("8 h vs Voltas 24 h" in p for p in pros)
    _, cons_daikin = differentiators(["Daikin"])
    assert any("18-month warranty" in c for c in cons_daikin)


def test_market_brief_and_node():
    brief = build_market_brief(CIPLA_REQUEST)
    assert brief["claim_assessments"][0]["verdict"] == "unlikely"
    assert "bluff" in brief["summary"]
    lo, hi = brief["market_discount_band_pct"]
    assert 0 < lo < hi < 15
    out = competitor_pricing_node({"buyer_request": CIPLA_REQUEST})
    assert out["audit_log"][0]["agent"] == "competitor_pricing"
