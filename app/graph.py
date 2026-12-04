"""LangGraph wiring.

Full negotiation graph (build_graph):

    START → input_guard ──injection──> refuse ───────────────────────────┐
                │ clean                                                  │
             parser                                                      │
      ┌─────────┼──────────┐   (parallel)                                │
 customer_value  competitor_pricing  policy_rag                          │
      └─────────┼──────────┘                                             │
           analysis_done → strategist → margin_guard                     │
                              ↑   BLOCK │  APPROVE → send_offer ──────────┤
                              └─────────┤  ESCALATE → human_approval     │
                                        │      (interrupt: manager)      │
                                        │   approve → send_offer         │
                                        │   reject  → send_message       ↓
               reject / no package → send_message (hold)          buyer_turn
                    explicit accept only (NG-1.1) → close_deal → END
                    counter / walk threat → input_guard (next round, never ends)
    Guardrails: data/negotiation_guardrails.md, enforced in app/guardrails.py.

build_analysis_graph() is the smaller one-shot graph from the previous step
(analysis agents + Margin Guard on a given offer), kept for demos and tests.
"""
import os

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from app.agents.buyer_bot import PERSONAS, buyer_bot_node, route_after_buyer
from app.agents.competitor_pricing import competitor_pricing_node
from app.agents.customer_value import customer_value_node
from app.agents.deal_flow import (close_deal_node, human_approval_node, manager_review_node, route_after_human,
                                  route_after_manager_review, send_message_node, send_offer_node)
from app.tools.quotation import issue_documents_node
from app.agents.input_guard import input_guard_node, refuse_node, route_after_guard
from app.agents.margin_guard import margin_guard_node, route_after_margin_guard
from app.agents.parser import parser_node
from app.agents.strategist import route_after_strategist, strategist_node
from app.state import DealState
from app.tools.rag import retrieve_policy_node

ANALYSTS = ("customer_value", "competitor_pricing", "policy_rag")


def analysis_done(state: DealState) -> dict:
    p, m = state["customer_profile"], state["market_brief"]
    return {"audit_log": [{"agent": "orchestrator", "event": "analysis_complete",
                           "ceiling_pct": p["justified_discount_ceiling_pct"],
                           "position": m["recommended_position"]}]}


def _add_analysts(g: StateGraph, source: str) -> None:
    g.add_node("customer_value", customer_value_node)
    g.add_node("competitor_pricing", competitor_pricing_node)
    g.add_node("policy_rag", retrieve_policy_node)
    g.add_node("analysis_done", analysis_done)
    for n in ANALYSTS:
        g.add_edge(source, n)
    g.add_edge(list(ANALYSTS), "analysis_done")


def route_after_close(state: DealState) -> str:
    """WON -> quotation PDF + email to procurement (switched off for batch simulations)."""
    return "issue_documents" if state.get("status") == "won" and state.get("issue_documents", True) else END


def build_graph(checkpointer=None, pause_before_buyer: bool = False):
    """pause_before_buyer=True stops before each Buyer Bot reply (the UI's "Next round" button)."""
    g = StateGraph(DealState)
    g.add_node("input_guard", input_guard_node)
    g.add_node("refuse", refuse_node)
    g.add_node("parser", parser_node)
    _add_analysts(g, "parser")
    g.add_node("strategist", strategist_node)
    g.add_node("margin_guard", margin_guard_node)
    g.add_node("human_approval", human_approval_node)
    g.add_node("send_offer", send_offer_node)
    g.add_node("send_message", send_message_node)
    g.add_node("buyer_turn", buyer_bot_node)
    g.add_node("close_deal", close_deal_node)
    g.add_node("manager_review", manager_review_node)
    g.add_node("issue_documents", issue_documents_node)

    g.add_edge(START, "input_guard")
    g.add_conditional_edges("input_guard", route_after_guard, {"refuse": "refuse", "parser": "parser"})
    g.add_edge("refuse", "buyer_turn")
    g.add_edge("analysis_done", "strategist")
    g.add_conditional_edges("strategist", route_after_strategist,
                            {"margin_guard": "margin_guard", "send_message": "send_message"})
    g.add_conditional_edges("margin_guard", route_after_margin_guard,
                            {"send_offer": "send_offer", "strategist": "strategist",
                             "human_approval": "human_approval"})
    g.add_conditional_edges("human_approval", route_after_human,
                            {"send_offer": "send_offer", "send_message": "send_message"})
    g.add_edge("send_offer", "buyer_turn")
    g.add_edge("send_message", "buyer_turn")
    g.add_conditional_edges("buyer_turn", route_after_buyer,
                            {"close_deal": "close_deal", "input_guard": "input_guard",
                             "manager_review": "manager_review"})
    g.add_conditional_edges("manager_review", route_after_manager_review,
                            {"close_deal": "close_deal", "send_message": "send_message", "input_guard": "input_guard"})
    g.add_conditional_edges("close_deal", route_after_close, {"issue_documents": "issue_documents", END: END})
    g.add_edge("issue_documents", END)
    return g.compile(checkpointer=checkpointer or InMemorySaver(),
                     interrupt_before=["buyer_turn"] if pause_before_buyer else None)


def start_state(persona: str = "tough_negotiator", buyer_mode: str = "bot", opening: str | None = None,
                customer_id: str | None = None, auto_manager: str | None = None,
                strategy: str | None = None, max_rounds: int | None = None,
                issue_documents: bool = True) -> dict:
    p = PERSONAS[persona]
    return {"strategy_mode": strategy or os.getenv("COOLTECH_STRATEGY", "llm"),"customer_id": customer_id or p.customer_id, "persona": persona, "buyer_mode": buyer_mode,
            "messages": [{"role": "buyer", "agent": "buyer", "text": opening or p.opening}],
            "round": 0, "retries": 0, "injection_count": 0, "manager_rejected": 0,
            "auto_manager": auto_manager, "status": "negotiating", "max_rounds": max_rounds,
            "walk_threats": 0, "manager_notified": False, "hold_count": 0, "issue_documents": issue_documents,
            "manager_reviewed": False, "final_approved": False}


# ---------- one-shot analysis graph (previous step) ----------

def record_next_step(state: DealState) -> dict:
    return {"status": {"send_offer": "offer_ready", "strategist": "needs_new_offer",
                       "human_approval": "escalated"}[route_after_margin_guard(state)]}


def build_analysis_graph():
    g = StateGraph(DealState)
    _add_analysts(g, START)
    g.add_node("margin_guard", margin_guard_node)
    g.add_node("record_next_step", record_next_step)
    g.add_conditional_edges("analysis_done",
                            lambda s: "margin_guard" if s.get("proposed_offer") else END,
                            {"margin_guard": "margin_guard", END: END})
    g.add_edge("margin_guard", "record_next_step")
    g.add_edge("record_next_step", END)
    return g.compile()
