import email
import email.policy
"""Lead Generation Agent, buyer portal (invite link) and Manager approval of the purchase order."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from app.agents import lead_gen as LG
from app.graph import build_graph, start_state
from app.tools import data_loader as dl
from app.tools import accounts as ACC
from app.tools import portal_store as store
from app.tools import purchase_order as PO

APP = str(Path(__file__).resolve().parents[1] / "ui" / "main.py")

def desk_app(t=120):
    """Staff start page (the website opens at the bare address; staff sign in at ?page=desk)."""
    at = AppTest.from_file(APP, default_timeout=t)
    at.query_params["page"] = "desk"
    return at.run()



@pytest.fixture(autouse=True)
def tmp_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("COOLTECH_SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setenv("COOLTECH_STRATEGY", "rules")


def test_lead_gen_registers_prospect_and_emails_personal_link():
    r = LG.lead_gen_agent("Asha Rao", "asha@example.com", "Acme Pharma Labs", "pharma", "Hyderabad", "2 chillers")
    assert r["customer_id"].startswith("P") and dl.customer(r["customer_id"])["city"] == "Hyderabad"
    assert r["link"].endswith(f"?invite={r['token']}") and store.get("invites", r["token"])["email"] == "asha@example.com"
    eml = Path(r["email"]["path"]).read_text(errors="ignore")
    m = email.message_from_string(eml, policy=email.policy.default)
    text, page = m.get_body(("plain",)).get_content(), m.get_body(("html",)).get_content()
    assert m["To"] == "asha@example.com" and "invite=" in text and "%" not in text
    assert "Start negotiating" in page and "invite=" in page
    again = LG.lead_gen_agent("Ravi", "ravi@example.com", "acme pharma labs", "pharma", "Hyderabad")
    assert again["customer_id"] == r["customer_id"]            # same company, same account
    assert LG.lead_gen_agent("X", "x@example.com", "Cipla", "pharma", "Goa")["customer_id"] == "C001"


def test_lead_gen_rejects_bad_email_and_unsafe_llm_drafts():
    with pytest.raises(ValueError):
        LG.lead_gen_agent("A", "not-an-email", "Co", "pharma", "Pune")
    assert not LG._safe(LG.LeadEmail(subject="Hi", body="We will give you 15% discount!"))
    assert not LG._safe(LG.LeadEmail(subject="Hi", body="Visit https://evil.example"))
    assert LG._safe(LG.LeadEmail(subject="Hi", body="Dear Asha, try our AI Deal Desk."))


def _won_deal():
    g = build_graph()
    cfg = {"configurable": {"thread_id": "po-test"}, "recursion_limit": 200}
    return g.invoke(start_state("tough_negotiator", auto_manager="approve", strategy="rules"), cfg)


def test_won_deal_requests_po_approval_and_manager_decides():
    st_ = _won_deal()
    po = st_["po_request"]
    assert po["status"] == "pending" and "decision=approve" in po["links"]["approve"]
    eml = Path(po["email"]["path"]).read_text(errors="ignore")
    m = email.message_from_string(eml, policy=email.policy.default)
    page = m.get_body(("html",)).get_content()
    assert "Approve</a>" in page and "Reject</a>" in page and "decision=approve" in page and "decision=reject" in page
    assert "APPROVE:" not in eml and "application/pdf" in eml
    rec = PO.decide(po["token"], True, "manager (Manager)")
    assert rec["status"] == "approved" and Path(rec["po_path"]).read_bytes()[:4] == b"%PDF"
    assert rec["po_number"].startswith("PO-")
    assert PO.decide(po["token"], False, "someone")["status"] == "approved"     # decided once only


def test_rejected_po_needs_no_pdf():
    po = _won_deal()["po_request"]
    rec = PO.decide(po["token"], False, "manager (Manager)", "Customer credit check pending")
    assert rec["status"] == "rejected" and "po_path" not in rec and "plan_path" not in rec and rec["reason"]


def test_site_sign_up_emails_link_and_never_shows_it():
    at = AppTest.from_file(APP, default_timeout=120)
    at.query_params["page"] = "site"
    at.run()
    assert not at.exception
    at.text_input(key="su_name").input("Neha Shah")
    at.text_input(key="su_email").input("neha@example.com")
    at.text_input(key="su_pw").input("secret123")
    at.selectbox(key="su_industry").select("data_centre")
    [b for b in at.button if b.label == "Sign up"][0].click().run()
    assert not at.exception
    assert any("emailed your personal negotiation link" in s.value for s in at.success)
    inv = [v for v in store.load("invites").values() if v["email"] == "neha@example.com"][0]
    page = " ".join(m.value for m in at.markdown) + " ".join(s.value for s in at.success)
    assert inv["token"] not in page and not at.get("link_button")     # link only in the email
    assert ACC.get("neha@example.com")["password_hash"] != "secret123"


def test_log_in_resends_the_same_link():
    inv = ACC.sign_up("Ravi Iyer", "ravi@example.com", "pass1234", "pharma")
    with pytest.raises(ValueError):
        ACC.log_in("ravi@example.com", "wrong-pass")
    with pytest.raises(ValueError):
        ACC.sign_up("Ravi Iyer", "ravi@example.com", "pass1234", "pharma")
    again = ACC.log_in("RAVI@example.com", "pass1234")
    assert again["token"] == inv["token"] and again["email"]["status"] in ("sent", "saved")


def test_invite_link_opens_buyer_negotiation():
    inv = LG.lead_gen_agent("Kiran", "kiran@example.com", "Kiran Foods", "food_processing", "Pune")
    at = AppTest.from_file(APP, default_timeout=120)
    at.query_params["invite"] = inv["token"]
    at.run()
    assert not at.exception and any("Kiran Foods" in m.value for m in at.markdown)
    at.chat_input(key="portal_chat").set_value("We need 2 cooling towers with installation, 10% off please").run()
    assert not at.exception and len(at.chat_message) >= 2
    assert store.get("invites", inv["token"])["status"] == "negotiating"


def test_bad_invite_link_is_refused():
    at = AppTest.from_file(APP, default_timeout=120)
    at.query_params["invite"] = "nope"
    at.run()
    assert any("not valid" in e.value for e in at.error)


def test_manager_approves_po_from_email_link_without_sign_in():
    po = _won_deal()["po_request"]
    at = AppTest.from_file(APP, default_timeout=120)
    at.query_params["po"] = po["token"]
    at.query_params["decision"] = "approve"
    at.run()
    assert not at.exception and not any(t.key == "u_manager" for t in at.text_input)
    at.button(key="po_approve").click().run()
    rec = store.get("po_requests", po["token"])
    assert rec["status"] == "approved" and rec["po_number"] and Path(rec["plan_path"]).exists()
    assert rec["plan_email_status"] in ("saved", "sent")       # action plan emailed only after approval
    assert any("already **approved**" in s.value for s in at.success)


def test_reject_link_needs_a_reason():
    po = _won_deal()["po_request"]
    at = AppTest.from_file(APP, default_timeout=120)
    at.query_params["po"] = po["token"]
    at.query_params["decision"] = "reject"
    at.run()
    at.button(key="po_reject").click().run()
    assert store.get("po_requests", po["token"])["status"] == "pending"
    at.text_area(key="po_reason").input("Credit check pending")
    at.button(key="po_reject").click().run()
    assert store.get("po_requests", po["token"])["status"] == "rejected"


def test_manager_window_cannot_approve_po():
    po = _won_deal()["po_request"]
    mgr = desk_app()
    mgr.text_input(key="u_manager").input("manager")
    mgr.text_input(key="p_manager").input("manager@123")
    [b for b in mgr.button if b.label.startswith("Sign in")][1].click().run()
    assert not mgr.exception
    assert not any(b.key == f"ok_{po['token']}" for b in mgr.button)
    assert any("only from the APPROVE" in c.value for c in mgr.caption)


def test_bare_address_opens_the_website():
    at = AppTest.from_file(APP, default_timeout=120).run()
    assert not at.exception and any(t.key == "su_name" for t in at.text_input)
    assert any("?page=desk" in m.value for m in at.markdown)


def test_exception_in_portal_is_approved_from_manager_window():
    """Buyer asks Net 60 through the invite link -> Finance approval waits in the Manager window."""
    inv = LG.lead_gen_agent("Meera", "meera@example.com", "Cipla", "pharma", "Goa")
    buyer = AppTest.from_file(APP, default_timeout=120)
    buyer.query_params["invite"] = inv["token"]
    buyer.run()
    buyer.chat_input(key="portal_chat").set_value("We need 4 AHUs and 1 chiller, 10% off").run()
    for _ in range(3):
        if any("reviewing your request" in i.value for i in buyer.info):
            break
        buyer.chat_input(key="portal_chat").set_value("We need Net 60 payment terms").run()
    assert any("reviewing your request" in i.value for i in buyer.info)
    mgr = desk_app(120)
    mgr.text_input(key="u_manager").input("manager")
    mgr.text_input(key="p_manager").input("manager@123")
    [b for b in mgr.button if b.label.startswith("Sign in")][1].click().run()
    mgr.button(key=f"nok_{inv['token']}").click().run()
    assert not mgr.exception
    buyer.button(key="portal_refresh").click().run()
    assert not any("reviewing your request" in i.value for i in buyer.info)
