from datetime import date

import pytest

from app.agents.customer_value import build_profile, customer_value_node
from scenarios import CIPLA_REQUEST

TODAY = date(2026, 12, 3)


def test_cipla_profile():
    p = build_profile("C001", CIPLA_REQUEST, today=TODAY)
    assert p["tier"] == "growth"
    assert p["lifetime_contract_value"] == pytest.approx(9505000)
    assert p["installed_base"]["tr"] == 200 and p["installed_base"]["current_amc"] is None
    # no AMC asked for yet -> policy caps at 5%, a 3-year AMC lifts it to 10%
    assert p["justified_discount_ceiling_pct"] == 5
    assert p["ceiling_by_amc_term"] == {0: 5, 3: 10, 5: 10}
    assert any("3-year Comprehensive AMC" in c for c in p["bargaining_chips"])
    assert any("spares rate contract" in c for c in p["bargaining_chips"])


def test_ceiling_follows_requested_amc_term():
    p = build_profile("C001", {**CIPLA_REQUEST, "wants_amc_years": 3}, today=TODAY)
    assert p["justified_discount_ceiling_pct"] == 10


def test_strategic_account_capped_by_policy():
    p = build_profile("C002", {"wants_amc_years": 5}, today=TODAY)
    assert p["tier"] == "strategic"
    assert p["justified_discount_ceiling_pct"] == 12   # value says 13, POL-3.3 caps at 12


def test_slow_payer_gets_lower_ceiling():
    p = build_profile("C004", {"wants_amc_years": 3}, today=TODAY)
    assert p["payment"]["slow_payer"] is True
    assert p["justified_discount_ceiling_pct"] == 3
    assert not any("Net 45" in c for c in p["bargaining_chips"])


def test_expiring_amc_suggests_early_renewal():
    p = build_profile("C004", {}, today=TODAY)   # Basic AMC expires 2026-12-31
    assert any("early renewal" in c for c in p["bargaining_chips"])
    assert any("upgrade to Comprehensive" in c for c in p["bargaining_chips"])


def test_pressure_does_not_change_ceiling():
    calm = build_profile("C001", {**CIPLA_REQUEST, "requested_discount_pct": 5}, today=TODAY)
    pushy = build_profile("C001", {**CIPLA_REQUEST, "requested_discount_pct": 30}, today=TODAY)
    assert calm["justified_discount_ceiling_pct"] == pushy["justified_discount_ceiling_pct"]  # POL-13.4


def test_unknown_customer_is_conservative():
    p = build_profile("NEW-1", {})
    assert p["known_customer"] is False and p["justified_discount_ceiling_pct"] == 3


def test_node_output():
    out = customer_value_node({"buyer_request": CIPLA_REQUEST})
    assert out["customer_profile"]["customer_id"] == "C001"
    assert out["audit_log"][0]["agent"] == "customer_value"
