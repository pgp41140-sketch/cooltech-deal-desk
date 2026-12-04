"""Margin Guard scenarios (the original 11)."""
import pytest

from app.agents.margin_guard import check_offer, route_after_margin_guard, margin_guard_node
from app.schemas import AMCTerms, EquipmentLine, Offer, SparesBasketItem, SparesContract
from app.tools.pricing_calc import floor_price, format_inr, max_discount_pct, price_offer
from scenarios import cipla_buyer_ask, cipla_counter


def rules(v, severity=None):
    return {f["rule_id"] for f in v["findings"] if severity is None or f["severity"] == severity}


def test_floor_price_and_max_discount():
    assert floor_price(460000, 20) == pytest.approx(575000)
    assert max_discount_pct(650000, 460000, 20) == pytest.approx(11.54, abs=0.01)
    assert format_inr(6388800) == "₹63,88,800"


def test_buyer_ask_is_blocked():
    v = check_offer(cipla_buyer_ask())
    assert v["decision"] == "BLOCK"
    assert {"POL-3.5", "POL-2.1", "POL-7.4"} <= rules(v, "block")


def test_cipla_counter_is_approved():
    v = check_offer(cipla_counter(3))
    assert v["decision"] == "APPROVE"
    assert v["tcv"] == pytest.approx(6388800)
    assert v["blended_margin_pct"] == pytest.approx(22.6, abs=0.05)


def test_five_year_variant_blocked_on_blended_margin():
    v = check_offer(cipla_counter(5))
    assert v["decision"] == "BLOCK"
    assert rules(v, "block") == {"POL-2.5"}
    assert v["blended_margin_pct"] == pytest.approx(21.86, abs=0.05)


def test_over_limit_discount_escalates():
    o = Offer(customer_id="C005", equipment=[EquipmentLine(item_id="EQ-CT-150", qty=2, discount_pct=8)])
    v = check_offer(o)
    assert v["decision"] == "ESCALATE" and "POL-3.4" in rules(v)


def test_slow_payer_cannot_get_net45():
    o = Offer(customer_id="C004",
              equipment=[EquipmentLine(item_id="EQ-CT-150", qty=1, discount_pct=5)],
              amc=AMCTerms(tier="Basic", tr=400, years=3), payment_terms_days=45)
    v = check_offer(o)
    assert v["decision"] == "BLOCK" and "POL-7.5" in rules(v, "block")


def test_deal_over_one_crore_escalates():
    o = Offer(customer_id="C002",
              equipment=[EquipmentLine(item_id="EQ-CHL-100", qty=8, discount_pct=5)],
              amc=AMCTerms(tier="Premium", tr=600, years=3))
    v = check_offer(o)
    assert v["tcv"] > 1_00_00_000
    assert v["decision"] == "ESCALATE" and "POL-1.2" in rules(v)


def test_amc_renewal_with_loyalty_discount_approved():
    o = Offer(customer_id="C003",
              amc=AMCTerms(tier="Comprehensive", tr=250, years=3, loyalty_discount_pct=3, is_renewal=True))
    v = check_offer(o)
    assert v["decision"] == "APPROVE"


def test_refrigerant_stays_at_list_in_spares_contract():
    o = Offer(customer_id="C001", spares_contract=SparesContract(
        years=2, discount_pct=8,
        basket=[SparesBasketItem(item_id="SP-R134A", qty_per_year=10),
                SparesBasketItem(item_id="SP-FILTER", qty_per_year=20)]))
    line = [l for l in price_offer(o).lines if l.item_id == "SP-R134A"][0]
    assert line.discount_pct == 0 and line.revenue == 14000 * 20
    assert check_offer(o)["decision"] == "APPROVE"


def test_free_installation_without_amc_blocked():
    o = Offer(customer_id="C001", equipment=[EquipmentLine(item_id="EQ-FCU", qty=10)], free_installation=True)
    assert "POL-6.2" in rules(check_offer(o), "block")


def test_net60_prompt_payer_escalates_to_finance():
    o = cipla_counter(3)
    o.payment_terms_days = 60
    v = check_offer(o)
    assert v["decision"] == "ESCALATE" and "POL-7.3" in rules(v)


def test_node_and_routing():
    out = margin_guard_node({"proposed_offer": cipla_buyer_ask().model_dump(), "retries": 0})
    assert out["retries"] == 1
    assert route_after_margin_guard({**out}) == "strategist"
    assert route_after_margin_guard({**out, "retries": 3}) == "human_approval"
    ok = margin_guard_node({"proposed_offer": cipla_counter(3).model_dump(), "retries": 0})
    assert route_after_margin_guard(ok) == "send_offer"
    assert ok["margin_check"]["citations"][0].startswith("[POL-")
