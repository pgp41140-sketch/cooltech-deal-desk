from datetime import datetime
import email
import email.policy
import uuid
from pathlib import Path

import pytest
from langgraph.types import Command

from app.agents import buyer_bot
from app.graph import build_graph, start_state


def approve_po(st):
    """The manager approves from the email: only then are the action plan and PO created."""
    from app.tools import purchase_order as PO
    rec = PO.decide(st["po_request"]["token"], True, "Manager (test)")
    return {**st, "action_plan": {"path": rec["plan_path"], "number": rec["plan_number"],
                                  "key_dates": rec["key_dates"], "industry": rec["plan_industry"]},
            "action_plan_email": {"status": rec["plan_email_status"], "path": rec["plan_email_path"]}}


def run(persona, **kw):
    g = build_graph()
    cfg = {"configurable": {"thread_id": str(uuid.uuid4())}, "recursion_limit": 200}
    return g, cfg, g.invoke(start_state(persona, **kw), cfg)


@pytest.mark.parametrize("persona,discount", [("tough_negotiator", 10), ("fake_quote", 3), ("long_credit", 7.5)])
def test_personas_close_within_policy(persona, discount):
    _, _, st = run(persona, auto_manager="approve")     # Finance approves Net 60 when a buyer asks for it
    assert st["status"] == "won"
    s = st["final_summary"]
    assert s["final_equipment_discount_pct"] == discount
    assert s["blended_margin_pct"] >= 22


def test_tough_negotiator_demo_story():
    g, cfg, st = run("tough_negotiator")
    req = g.get_state(cfg).interrupts[0].value                      # buyer asked Net 60 -> Finance approval
    assert "Finance approval" in req["summary"] and "Net 60" in req["offer_line"]
    st = g.invoke(Command(resume={"approved": True, "by": "Finance"}), cfg)
    assert st["final_summary"]["final_equipment_discount_pct"] == 10 and st["round"] == 3
    assert st["buyer_request"]["requested_discount_pct"] == 14   # buyer came down from 22
    sent = [m["text"] for m in st["messages"] if m["role"] == "cooltech"]
    assert len(set(sent)) == len(sent)                              # every reply is different


def test_big_deal_pauses_for_manager_then_approved():
    g, cfg, st = run("service_first")
    pending = g.get_state(cfg).interrupts
    assert pending and pending[0].value["type"] == "approval_request"
    assert "POL-1.2" in [r["rule_id"] for r in pending[0].value["reasons"]]
    st = g.invoke(Command(resume={"approved": True, "by": "Sales Head"}), cfg)
    while g.get_state(cfg).interrupts:
        st = g.invoke(Command(resume={"approved": True, "by": "Sales Head"}), cfg)
    assert st["status"] == "won" and st["final_summary"]["tcv"] > 1_00_00_000


def test_manager_rejection_does_not_end_the_negotiation():
    g, cfg, _ = run("service_first")
    st = g.invoke(Command(resume={"approved": False, "by": "Sales Head"}), cfg)
    assert "final_summary" not in st and st["status"] != "won"          # NG-1.4: still negotiating
    hold = [m["text"] for m in st["messages"] if m["role"] == "cooltech"][-1]
    assert "Sales Head" in hold and "?" in hold                          # tells the buyer, asks a question
    assert any(e.get("rule_ids") == ["NG-1.4"] for e in st["audit_log"])
    while g.get_state(cfg).interrupts:                                   # next request is approved
        st = g.invoke(Command(resume={"approved": True, "by": "Sales Head"}), cfg)
    assert st["status"] == "won"


def test_human_buyer_mode():
    g, cfg, st = run("tough_negotiator", buyer_mode="human")
    assert g.get_state(cfg).interrupts[0].value["type"] == "buyer_turn"
    st = g.invoke(Command(resume="Make it 12% off"), cfg)
    st = g.invoke(Command(resume="ok, deal"), cfg)
    assert st["status"] == "won"


def stubborn(monkeypatch):
    p = buyer_bot.Persona("stubborn", "C001", "never accepts", "4 AHUs, 30% off",
                          accept_discount=99, counters=["No. 30% off."])
    monkeypatch.setitem(buyer_bot.PERSONAS, "stubborn", p)


def test_stubborn_buyer_never_ends_the_deal(monkeypatch):
    stubborn(monkeypatch)
    _, _, st = run("stubborn", max_rounds=9, auto_manager="approve")
    assert st["status"] == "open" and st["round"] == 9                 # NG-1.8: batch cap, recorded as open
    assert st["manager_reviewed"] and st["final_approved"]             # NG-1.6 after round 4
    assert "NG-1.1" in st["final_summary"]["text"]
    sent = [m["text"] for m in st["messages"] if m["role"] == "cooltech"]
    assert len(set(sent)) == len(sent)                                 # NG-2.9: never the same message twice


def test_after_round_4_manager_approves_the_final_negotiated_value(monkeypatch):
    stubborn(monkeypatch)
    g, cfg, st = run("stubborn")
    pending = g.get_state(cfg).interrupts
    assert pending and st["round"] == 4
    req = pending[0].value
    from app.agents.margin_guard import check_offer
    from app.schemas import Offer
    on_table = check_offer(Offer(**st["last_sent_offer"]))["tcv"]
    assert req["reason"] == "round_limit" and req["tcv"] == on_table   # the real final value, not a new offer
    assert req["discount_pct"] == st["last_sent_offer"]["equipment"][0]["discount_pct"]
    st = g.invoke(Command(resume={"approved": True, "by": "Sales Head"}), cfg)
    final_msg = [m["text"] for m in st["messages"] if m["role"] == "cooltech"][4]
    assert "approved this package as our final offer" in final_msg
    discounts = {h["offer"]["equipment"][0]["discount_pct"] for h in st["offer_history"][3:]}
    assert len(discounts) == 1                                         # no concessions after approval


def test_won_deal_creates_quotation_pdf_and_emails_procurement():
    _, _, st = run("tough_negotiator", auto_manager="approve")
    q, mail = st["quotation"], st["email"]
    pdf = Path(q["path"])
    assert pdf.exists() and pdf.read_bytes()[:4] == b"%PDF"
    assert q["subtotal"] == st["final_summary"]["tcv"] and q["total"] == round(q["subtotal"] * 1.18)
    assert mail["status"] == "saved" and Path(mail["path"]).exists()   # no SMTP in tests -> outbox
    eml = Path(mail["path"]).read_text(errors="ignore")
    assert "Quotation" in eml and "application/pdf" in eml
    assert [e["event"] for e in st["audit_log"] if e["agent"] == "documents"] == [
        "quotation_created", "email_saved", "po_approval_email_saved"]
    assert "action_plan" not in st                    # nothing for the departments before the manager approves


def test_won_deal_creates_department_action_plan():
    _, _, st = run("tough_negotiator", auto_manager="approve")
    st = approve_po(st)
    ap, mail = st["action_plan"], st["action_plan_email"]
    pdf = Path(ap["path"])
    assert pdf.exists() and pdf.read_bytes()[:4] == b"%PDF"
    assert ap["number"].startswith("AP-")
    assert mail["status"] == "saved" and Path(mail["path"]).exists()
    eml = Path(mail["path"]).read_text(errors="ignore")
    assert "Action plan" in eml and "application/pdf" in eml
    msg = email.message_from_string(eml, policy=email.policy.default)
    body = msg.get_body(("plain",)).get_content()
    for dept in ("Procurement", "Manufacturing", "Logistics", "Installation"):
        assert dept.upper() in body
    dates = {label: datetime.strptime(d, "%d %b %Y") for label, d in ap["key_dates"]}
    assert dates["Dispatch from plant"] < dates["Delivery at site"] < dates["Handover"]
    assert dates["Advance due"] <= dates["Production starts"] < dates["Dispatch from plant"]
    for word in ("margin", "cost price", "floor price"):
        assert word not in body.lower()


def test_walk_threat_keeps_negotiation_open():
    g, cfg, st = run("tough_negotiator", buyer_mode="human")
    st = g.invoke(Command(resume="This is useless, we will go with another vendor."), cfg)
    assert "final_summary" not in st and st["walk_threats"] == 1
    reply = [m["text"] for m in st["messages"] if m["role"] == "cooltech"][-1]
    assert "door" in reply or "work" in reply                          # retention line (NG-1.3)
    d = [h["offer"]["equipment"][0]["discount_pct"] for h in st["offer_history"]]
    assert d[1] - d[0] <= 0.5                                          # no panic concession (NG-2.3)
    st = g.invoke(Command(resume="Agreed in principle, but only if you do Net 60."), cfg)
    assert "final_summary" not in st                                   # conditional = counter (NG-1.2)
    if g.get_state(cfg).interrupts[0].value["type"] == "approval_request":   # Net 60 -> Finance decides
        st = g.invoke(Command(resume={"approved": True, "by": "Finance"}), cfg)
    st = g.invoke(Command(resume="Okay, that works for us. Let's sign."), cfg)
    assert st["status"] == "won"


def test_payment_terms_ask_is_answered_on_terms_not_discount():
    g, cfg, st = run("tough_negotiator", buyer_mode="human",
                     opening="We need 4 AHUs and a 100 TR chiller. Give us 12% off.", strategy="rules")
    d0 = st["last_sent_offer"]["equipment"][0]["discount_pct"]
    st = g.invoke(Command(resume="Can you make it Net 90?"), cfg)
    o = st["last_sent_offer"]
    assert o["equipment"][0]["discount_pct"] == d0                     # NG-2.10: no discount for a terms ask
    assert o["payment_terms_days"] == 45 and o["milestones"]["advance_pct"] == 30   # only payment terms moved
    reply = [m["text"] for m in st["messages"] if m["role"] == "cooltech"][-1]
    assert "Net 90 is outside our credit policy" in reply and "Net 45" in reply
    st = g.invoke(Command(resume="We really need Net 60."), cfg)               # next step on the same lever
    req = g.get_state(cfg).interrupts[0].value
    assert req["type"] == "approval_request" and "Finance approval" in req["summary"]
    st = g.invoke(Command(resume={"approved": True, "by": "Finance"}), cfg)
    o = st["last_sent_offer"]
    assert o["payment_terms_days"] == 60 and o["equipment"][0]["discount_pct"] == d0
    assert o["warranty_extension_months"] == 0 and o["free_training_days"] == 0   # nothing unasked moved
    assert "NG-2.12" in [r for e in st["audit_log"] if e["agent"] == "guardrails" for r in e["rule_ids"]]


def test_discount_moves_in_at_most_two_rounds_then_final_price_then_manager():
    g, cfg, st = run("tough_negotiator", buyer_mode="human",
                     opening="We need 4 AHUs and a 100 TR chiller. Give us 15% off.", strategy="rules")
    for ask in ("14% off please.", "13% off please.", "12% off please.", "11% off please."):
        if g.get_state(cfg).interrupts[0].value["type"] == "approval_request":
            break
        st = g.invoke(Command(resume=ask), cfg)
    d = [h["offer"]["equipment"][0]["discount_pct"] for h in st["offer_history"]]
    assert sum(1 for a, b in zip(d, d[1:]) if b > a) <= 2                # NG-2.11
    sent = " ".join(m["text"] for m in st["messages"] if m["role"] == "cooltech")
    assert "I can't go beyond 10% off equipment" in sent               # NG-2.13: says the limit plainly
    assert g.get_state(cfg).interrupts[0].value["type"] == "approval_request"   # then the manager decides


def test_unasked_levers_never_move():
    g, cfg, st = run("tough_negotiator", buyer_mode="human",
                     opening="We need 4 AHUs and a 100 TR chiller. Give us 12% off.", strategy="rules")
    first = st["last_sent_offer"]
    for ask in ("Can you add free training?", "Make it 12% off."):
        st = g.invoke(Command(resume=ask), cfg)
    o = st["last_sent_offer"]
    assert o["free_training_days"] == 1                                 # asked -> given
    assert o["payment_terms_days"] == first["payment_terms_days"]       # never asked -> unchanged
    assert o["warranty_extension_months"] == 0 and o["milestones"] == first["milestones"]
    d = [h["offer"]["equipment"][0]["discount_pct"] for h in st["offer_history"]]
    assert d[1] == d[0] and d[2] > d[1]                                 # discount moved only on the discount ask


def test_no_discount_when_buyer_never_asks_for_one():
    g, cfg, st = run("tough_negotiator", buyer_mode="human",
                     opening="We need 4 AHUs and a 100 TR chiller with a 4-hour SLA.", strategy="rules")
    assert st["last_sent_offer"]["equipment"][0]["discount_pct"] == 0


def test_action_plan_starts_when_negotiation_closed_and_uses_final_scope():
    _, _, st = run("tough_negotiator", auto_manager="approve")
    st = approve_po(st)
    ap = st["action_plan"]
    closed = datetime.fromisoformat(st["final_summary"]["closed_at"])
    assert dict(ap["key_dates"])["Deal accepted"] == f"{closed:%d %b %Y}"
    msg = email.message_from_string(Path(st["action_plan_email"]["path"]).read_text(errors="ignore"),
                                    policy=email.policy.default)
    body = msg.get_body(("plain",)).get_content()
    assert "FINAL NEGOTIATED SCOPE" in body and "Annual maintenance contract" in body
    amc = st["final_summary"]["final_terms"]["amc"]
    assert f"{amc['years']}-year {amc['tier']} AMC" in body


def test_action_plan_differs_by_industry():
    pharma = approve_po(run("tough_negotiator", auto_manager="approve", customer_id="C001")[2])
    dc = approve_po(run("tough_negotiator", auto_manager="approve", customer_id="C002")[2])
    assert pharma["action_plan"]["industry"].startswith("Pharma")
    assert dc["action_plan"]["industry"].startswith("Data centre")
    body = lambda st: email.message_from_string(Path(st["action_plan_email"]["path"]).read_text(errors="ignore"),
                                                policy=email.policy.default).get_body(("plain",)).get_content()
    assert "IQ / OQ" in body(pharma) and "IQ / OQ" not in body(dc)
    assert "Method of Procedure" in body(dc) and "Method of Procedure" not in body(pharma)
