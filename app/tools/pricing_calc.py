"""All CoolTech deal maths, in plain Python. No LLM is involved here.

Margin % = (net price - cost) / net price.
Floor price = cost / (1 - min margin), the lowest price that still meets the floor.
"""
from dataclasses import dataclass, field, asdict
from typing import List

from app.schemas import Offer
from app.tools import data_loader as dl

AMC_YEAR_DISCOUNT_PCT = {1: 0, 3: 5, 5: 10}        # POL-4.2
SPARES_MAX_DISCOUNT_PCT = {1: 5, 2: 8, 3: 10}      # POL-5.1
INSTALL_PRICE_PCT = 8.0                            # POL-6.1, % of equipment list
WARRANTY_COST_PCT_PER_YEAR = 1.5                   # cost of 12 extra months, % of equipment cost
AMC_TIER_TO_ID = {"Basic": "AMC-BASIC", "Comprehensive": "AMC-COMP", "Premium": "AMC-PREM"}


def margin_pct(price: float, cost: float) -> float:
    if price <= 0:
        return -100.0 if cost > 0 else 0.0
    return (price - cost) / price * 100


def floor_price(cost: float, min_margin_pct: float) -> float:
    return cost / (1 - min_margin_pct / 100)


def max_discount_pct(list_price: float, cost: float, min_margin_pct: float) -> float:
    return (1 - floor_price(cost, min_margin_pct) / list_price) * 100


def format_inr(amount: float) -> str:
    """Indian lakh format: 6388800 -> '₹63,88,800'."""
    neg = amount < 0
    s = str(int(round(abs(amount))))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts) + "," + tail
    return ("-₹" if neg else "₹") + s


@dataclass
class PricedLine:
    kind: str            # equipment / installation / training / warranty / amc / spares
    item_id: str
    description: str
    qty: float
    revenue: float       # what the customer pays over the contract
    cost: float
    min_margin_pct: float
    discount_pct: float = 0.0

    @property
    def margin_pct(self) -> float:
        return margin_pct(self.revenue, self.cost)


@dataclass
class DealPricing:
    lines: List[PricedLine] = field(default_factory=list)
    equipment_list_value: float = 0.0

    @property
    def tcv(self) -> float:
        return sum(l.revenue for l in self.lines)

    @property
    def total_cost(self) -> float:
        return sum(l.cost for l in self.lines)

    @property
    def blended_margin_pct(self) -> float:
        return margin_pct(self.tcv, self.total_cost)

    def to_dict(self) -> dict:
        return {
            "lines": [dict(asdict(l), margin_pct=round(l.margin_pct, 2)) for l in self.lines],
            "equipment_list_value": self.equipment_list_value,
            "tcv": round(self.tcv, 2),
            "total_cost": round(self.total_cost, 2),
            "blended_margin_pct": round(self.blended_margin_pct, 2),
        }


def amc_annual_rate(tier: str, years: int, loyalty_pct: float = 0) -> float:
    base = dl.services().loc[AMC_TIER_TO_ID[tier], "list_rate"]
    return base * (1 - AMC_YEAR_DISCOUNT_PCT[years] / 100) * (1 - loyalty_pct / 100)


def price_offer(offer: Offer) -> DealPricing:
    eq, sp, sv = dl.equipment(), dl.spares(), dl.services()
    deal = DealPricing()

    for line in offer.equipment:
        row = eq.loc[line.item_id]
        list_value = row.list_price * line.qty
        deal.equipment_list_value += list_value
        deal.lines.append(PricedLine(
            "equipment", line.item_id, row["name"], line.qty,
            revenue=list_value * (1 - line.discount_pct / 100),
            cost=row.unit_cost * line.qty,
            min_margin_pct=row.min_margin_pct, discount_pct=line.discount_pct))

    equipment_cost = sum(l.cost for l in deal.lines)
    inst = sv.loc["SV-INSTALL"]
    if offer.free_installation or offer.charge_installation:
        deal.lines.append(PricedLine(
            "installation", "SV-INSTALL", inst["name"], 1,
            revenue=0.0 if offer.free_installation else deal.equipment_list_value * INSTALL_PRICE_PCT / 100,
            cost=deal.equipment_list_value * inst.unit_cost / 100,
            min_margin_pct=inst.min_margin_pct,
            discount_pct=100.0 if offer.free_installation else 0.0))

    if offer.free_training_days:
        tr = sv.loc["SV-TRAINING"]
        deal.lines.append(PricedLine(
            "training", "SV-TRAINING", tr["name"], offer.free_training_days,
            revenue=0.0, cost=tr.unit_cost * offer.free_training_days,
            min_margin_pct=tr.min_margin_pct, discount_pct=100.0))

    if offer.warranty_extension_months:
        deal.lines.append(PricedLine(
            "warranty", "WARRANTY-EXT", f"Warranty extension {offer.warranty_extension_months} months", 1,
            revenue=0.0,
            cost=equipment_cost * WARRANTY_COST_PCT_PER_YEAR / 100 * offer.warranty_extension_months / 12,
            min_margin_pct=0, discount_pct=100.0))

    if offer.amc:
        a = offer.amc
        row = sv.loc[AMC_TIER_TO_ID[a.tier]]
        rate = amc_annual_rate(a.tier, a.years, a.loyalty_discount_pct)
        revenue = sum(rate * a.tr * (1 + a.escalation_pct / 100) ** y for y in range(a.years))
        deal.lines.append(PricedLine(
            "amc", AMC_TIER_TO_ID[a.tier], f"AMC {a.tier}, {a.tr:g} TR x {a.years} yr", a.tr,
            revenue=revenue, cost=row.unit_cost * a.tr * a.years,
            min_margin_pct=row.min_margin_pct,
            discount_pct=(1 - rate / row.list_rate) * 100))

    if offer.spares_contract:
        sc = offer.spares_contract
        for b in sc.basket:
            row = sp.loc[b.item_id]
            at_list = row.priced_at_list_in_contracts == "yes"     # POL-5.2
            disc = 0.0 if at_list else sc.discount_pct
            units = b.qty_per_year * sc.years
            deal.lines.append(PricedLine(
                "spares", b.item_id, f"{row['name']} ({b.qty_per_year}/yr x {sc.years} yr)", units,
                revenue=row.list_price * units * (1 - disc / 100),
                cost=row.unit_cost * units,
                min_margin_pct=row.min_margin_pct, discount_pct=disc))
    return deal


def spares_basket_list_value_per_year(offer: Offer) -> float:
    if not offer.spares_contract:
        return 0.0
    sp = dl.spares()
    return sum(sp.loc[b.item_id, "list_price"] * b.qty_per_year for b in offer.spares_contract.basket)
