"""Fixed data formats shared by all agents.

The LLM agents (Parser, Strategist) must fill these exact structures, so they
cannot invent terms the pricing engine does not understand.
"""
from typing import List, Literal, Optional

from pydantic import BaseModel, Field


class EquipmentLine(BaseModel):
    item_id: str
    qty: int = Field(gt=0)
    discount_pct: float = Field(default=0, ge=0, le=100)


class AMCTerms(BaseModel):
    tier: Literal["Basic", "Comprehensive", "Premium"]
    tr: float = Field(gt=0, description="Covered plant tonnage")
    years: Literal[1, 3, 5]
    loyalty_discount_pct: float = Field(default=0, ge=0)
    escalation_pct: float = Field(default=0, ge=0, description="Yearly price rise")
    is_renewal: bool = False


class SparesBasketItem(BaseModel):
    item_id: str
    qty_per_year: int = Field(gt=0)


class SparesContract(BaseModel):
    years: Literal[1, 2, 3]
    discount_pct: float = Field(default=0, ge=0)
    basket: List[SparesBasketItem]


class Milestones(BaseModel):
    advance_pct: float = 30
    on_delivery_pct: float = 60
    after_commissioning_pct: float = 10


class Offer(BaseModel):
    """One complete offer package that Margin Guard can price and check."""
    customer_id: str
    equipment: List[EquipmentLine] = []
    free_installation: bool = False
    charge_installation: bool = False
    free_training_days: int = 0
    amc: Optional[AMCTerms] = None
    spares_contract: Optional[SparesContract] = None
    payment_terms_days: int = 30
    milestones: Milestones = Milestones()
    warranty_extension_months: int = 0
    sla_penalty_cap_pct: Optional[float] = None  # None = no penalty clause


class CompetitorClaim(BaseModel):
    """What the buyer says a competitor offered."""
    competitor: str
    item_id: Optional[str] = None  # None = whole equipment order
    claimed_pct_below_our_list: Optional[float] = None
    claimed_price: Optional[float] = None


class BuyerRequest(BaseModel):
    """The buyer's ask, as the Request Parser extracts it from free text."""
    customer_id: str
    equipment: List[EquipmentLine] = []  # discount_pct here = what they ask for
    requested_discount_pct: float = 0
    payment_terms_days: int = 30
    wants_amc_years: Optional[int] = None
    competitor_claims: List[CompetitorClaim] = []
    raw_text: str = ""
