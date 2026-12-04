"""Run a full negotiation.

    python run_negotiation.py                       # Buyer Bot (tough_negotiator) vs the deal desk
    python run_negotiation.py --persona service_first   # big deal -> you approve as the manager
    python run_negotiation.py --persona rule_breaker    # prompt-injection catch
    python run_negotiation.py --you                 # YOU type the buyer's messages
    python run_negotiation.py --all                 # run all 5 personas, manager auto-approves

Personas: tough_negotiator, fake_quote, long_credit, service_first, rule_breaker.
With no API key everything runs in offline rule mode. Add GROQ_API_KEY to .env
to let the LLM write messages, parse requests and play the buyer.
"""
import argparse
import uuid

from langgraph.types import Command

from app.agents.buyer_bot import PERSONAS
from app.graph import build_graph, start_state
from app.llm import model_name
from app.tracing import destination, flush, run_config


def show_message(m):
    who = "BUYER    " if m["role"] == "buyer" else "COOLTECH"
    print(f"\n{who} > " + m["text"].replace("\n", "\n            "))


def run(persona: str, you: bool, auto_manager=None, opening=None, strategy=None):
    graph = build_graph()
    state_in = start_state(persona, buyer_mode="human" if you else "bot", auto_manager=auto_manager,
                           opening=opening, strategy=strategy)
    cfg = run_config(str(uuid.uuid4()), persona, state_in["customer_id"], state_in["buyer_mode"])
    printed = 0
    result = graph.invoke(state_in, cfg)
    while True:
        msgs = result.get("messages", [])
        for m in msgs[printed:]:
            show_message(m)
        printed = len(msgs)
        pending = graph.get_state(cfg).interrupts
        if not pending:
            break
        req = pending[0].value
        if req["type"] == "approval_request":
            print("\n*** MANAGER APPROVAL NEEDED ***")
            print(req["summary"])
            for c in req["citations"]:
                print("  ", c)
            ans = input("Approve? [y/n] ").strip().lower()
            result = graph.invoke(Command(resume={"approved": ans.startswith("y"), "by": "you (Sales Head)"}), cfg)
        else:
            text = input("\nYour reply as the buyer (type 'deal' to accept, 'no deal' to walk): ")
            result = graph.invoke(Command(resume=text), cfg)
    print("\n=== RESULT ===")
    print(result["final_summary"]["text"])
    print("\nAudit trail:")
    for e in result["audit_log"]:
        if e["agent"] == "strategist" and e.get("moves"):
            print(f"  {'strategist (LLM)':18} {', '.join(e['moves']):20} {e.get('reasoning', '')[:90]}")
        elif e["agent"] not in ("policy_rag", "orchestrator"):
            print(f"  {e['agent']:18} {e['event']:20} {e.get('summary', '')[:90]}")
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--persona", default="tough_negotiator", choices=list(PERSONAS))
    ap.add_argument("--you", action="store_true", help="type the buyer's messages yourself")
    ap.add_argument("--all", action="store_true", help="run every persona (manager auto-approves)")
    ap.add_argument("--opening", help="custom first buyer message (with --you)")
    ap.add_argument("--strategy", choices=["llm", "rules"], default=None,
                    help="llm = Groq picks each move (default when a key is set); rules = fixed plan")
    a = ap.parse_args()
    print(f"LLM: {model_name()} | {destination()}")
    if a.all:
        for p in PERSONAS:
            print(f"\n\n######## {p} ########")
            run(p, False, auto_manager="approve", strategy=a.strategy)
    else:
        run(a.persona, a.you, opening=a.opening, strategy=a.strategy)
    flush()   # send the last LangSmith traces before the script exits
