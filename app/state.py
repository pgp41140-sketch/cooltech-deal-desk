"""Shared memory of the LangGraph deal desk."""
import operator
from typing import Annotated, List, Optional, TypedDict


class DealState(TypedDict, total=False):
    messages: Annotated[list, operator.add]   # full negotiation chat
    customer_id: str
    buyer_request: dict          # parsed ask (schemas.BuyerRequest)
    customer_profile: dict       # Customer Value Agent output
    market_brief: dict           # Competitor Pricing Agent output
    policy_context: List[dict]   # rules fetched by the policy RAG
    proposed_offer: dict         # Strategist output (schemas.Offer)
    deal_lines: List[dict]       # priced lines of the current offer
    contract_term: Optional[int]
    payment_milestones: dict
    blended_margin: float
    margin_check: dict           # Margin Guard verdict
    retries: int                 # strategist retries after a block
    round: int                   # negotiation rounds
    status: str                  # negotiating / at_risk / approved_by_manager / won / open
    audit_log: Annotated[list, operator.add]   # every decision + reason (parallel-safe)
    # negotiation loop
    guard: dict                  # Input Guard verdict for the latest buyer message
    injection_count: int
    draft_message: str           # Strategist's message for the current offer
    alternatives: List[dict]     # other approved packages
    last_sent_offer: Optional[dict]
    offer_history: Annotated[list, operator.add]
    buyer_mode: str              # "bot" (simulated) or "human" (pauses for typed replies)
    persona: str                 # Buyer Bot persona key
    strategy_mode: str           # "llm" (LLM picks each move) or "rules" (fixed concession plan)
    buyer_action: str            # accept / counter / walk
    auto_manager: Optional[str]  # "approve"/"reject" to skip the approval pause (tests, batch runs)
    manager_rejected: int
    human_decision: dict
    final_summary: dict
    # guardrails (data/negotiation_guardrails.md)
    max_rounds: Optional[int]    # NG-1.8 technical cap for unattended runs (None = HARD_ROUND_CAP)
    walk_threats: int            # NG-1.3
    manager_notified: bool       # NG-1.6
    hold_count: int              # NG-1.4/1.5 holding messages sent
    manager_reviewed: bool       # final negotiated offer reviewed by the manager (after round 4 / big deal)
    final_approved: bool         # manager approved the final offer: no further concessions
    approved_escalations: List[str]   # rules a human already approved (e.g. POL-7.3 Net 60)
    final_price_stated: bool     # NG-2.13: agent told the buyer this is the maximum / final price
    issue_documents: bool        # create quotation PDF + email procurement when won
    quotation: dict
    email: dict
    action_plan: dict            # post-deal action plan PDF summary
    action_plan_email: dict
