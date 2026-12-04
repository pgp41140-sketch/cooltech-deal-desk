"""python run_analysis_demo.py  — runs the LangGraph analysis on the Cipla request.

Shows the Customer Value Agent, Competitor Pricing Agent and policy RAG working
in parallel, then Margin Guard checking the Strategist's counter-offer.
"""
import json
import sys

from app.graph import build_analysis_graph
from scenarios import CIPLA_REQUEST, cipla_counter


def main():
    graph = build_analysis_graph()
    state = graph.invoke({"customer_id": "C001", "buyer_request": CIPLA_REQUEST,
                          "proposed_offer": cipla_counter(3).model_dump(),
                          "retries": 0, "round": 1, "status": "negotiating"})

    print("BUYER:", CIPLA_REQUEST["raw_text"])
    print("\n--- Customer Value Agent ---")
    p = state["customer_profile"]
    print(p["summary"])
    for r in p["ceiling_reasons"]:
        print("  why:", r)
    for c in p["bargaining_chips"]:
        print("  chip:", c)

    print("\n--- Competitor Pricing Agent ---")
    m = state["market_brief"]
    print(m["summary"])

    print("\n--- Policy RAG (rules the Strategist will read) ---")
    for h in state["policy_context"]:
        print(f"  {h['rule_id']} ({h['score']}): {h['text'][:90]}")

    print("\n--- Margin Guard on the counter-offer ---")
    print(state["margin_check"]["summary"], "| next:", state["status"])

    print("\n--- Audit log ---")
    for e in state["audit_log"]:
        print(" ", e["agent"], "->", e["event"])
    if "--json" in sys.argv:
        print(json.dumps({k: state[k] for k in ("customer_profile", "market_brief")}, indent=2, default=str))


if __name__ == "__main__":
    main()
