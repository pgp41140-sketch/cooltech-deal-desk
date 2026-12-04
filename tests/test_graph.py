from app.graph import build_analysis_graph
from scenarios import CIPLA_REQUEST, cipla_buyer_ask, cipla_counter


def run(offer=None):
    s = {"customer_id": "C001", "buyer_request": CIPLA_REQUEST, "retries": 0}
    if offer:
        s["proposed_offer"] = offer.model_dump()
    return build_analysis_graph().invoke(s)


def test_parallel_analysis_without_offer():
    st = run()
    assert st["customer_profile"]["tier"] == "growth"
    assert st["market_brief"]["claim_assessments"][0]["verdict"] == "unlikely"
    assert st["policy_context"]
    agents = [e["agent"] for e in st["audit_log"]]
    assert {"customer_value", "competitor_pricing", "policy_rag"} <= set(agents)
    assert agents[-1] == "orchestrator" and "margin_check" not in st


def test_counter_offer_flows_to_send_offer():
    st = run(cipla_counter(3))
    assert st["margin_check"]["decision"] == "APPROVE" and st["status"] == "offer_ready"


def test_buyer_ask_goes_back_to_strategist():
    st = run(cipla_buyer_ask())
    assert st["margin_check"]["decision"] == "BLOCK" and st["status"] == "needs_new_offer"
