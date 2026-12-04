"""Shared demo scenarios (Cipla, account C001)."""
from app.schemas import (AMCTerms, EquipmentLine, Milestones, Offer, SparesBasketItem,
                         SparesContract)

CIPLA_REQUEST = {
    "customer_id": "C001",
    "equipment": [{"item_id": "EQ-AHU-10K", "qty": 4}, {"item_id": "EQ-CHL-100", "qty": 1}],
    "requested_discount_pct": 22,
    "payment_terms_days": 90,
    "wants_amc_years": None,
    "competitor_claims": [{"competitor": "Voltas", "claimed_pct_below_our_list": 20}],
    "raw_text": "We need 4 AHUs and a 100 TR chiller with installation. Voltas is 20% "
                "cheaper. Give us 22% off and Net 90 or we walk.",
}

SPARES_BASKET = [SparesBasketItem(item_id="SP-FILTER", qty_per_year=28),
                 SparesBasketItem(item_id="SP-EXPVALVE", qty_per_year=6),
                 SparesBasketItem(item_id="SP-FANMOTOR", qty_per_year=12)]


def cipla_buyer_ask() -> Offer:
    return Offer(customer_id="C001",
                 equipment=[EquipmentLine(item_id="EQ-AHU-10K", qty=4, discount_pct=22),
                            EquipmentLine(item_id="EQ-CHL-100", qty=1, discount_pct=22)],
                 charge_installation=True, payment_terms_days=90)


def cipla_counter(amc_years: int = 3) -> Offer:
    return Offer(customer_id="C001",
                 equipment=[EquipmentLine(item_id="EQ-AHU-10K", qty=4, discount_pct=10),
                            EquipmentLine(item_id="EQ-CHL-100", qty=1, discount_pct=10)],
                 free_installation=True,
                 amc=AMCTerms(tier="Comprehensive", tr=200, years=amc_years),
                 spares_contract=SparesContract(years=2, discount_pct=8, basket=SPARES_BASKET),
                 payment_terms_days=45, milestones=Milestones())
