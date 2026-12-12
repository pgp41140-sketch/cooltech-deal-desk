"""Smoke tests of the Streamlit app using AppTest.

Sales Negotiation opens without a login and follows the settings saved on the
Negotiation Strategy page (login). The Strategy login is shown in its card footer.
"""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from app import settings_store

APP = str(Path(__file__).resolve().parents[1] / "ui" / "main.py")
CREDS = {"strategy": ("strategy", "strategy@123")}

def desk_app(t=120):
    """Staff start page (the website opens at the bare address; staff sign in at ?page=desk)."""
    at = AppTest.from_file(APP, default_timeout=t)
    at.query_params["page"] = "desk"
    return at.run()



@pytest.fixture(autouse=True)
def tmp_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("COOLTECH_SETTINGS_FILE", str(tmp_path / "settings.json"))


def login(role, pw=None):
    at = desk_app(120)
    user, good = CREDS[role]
    at.text_input(key=f"u_{role}").input(user)
    at.text_input(key=f"p_{role}").input(pw or good)
    [b for b in at.button if b.label.startswith("Sign in")][0].click().run()
    return at


def open_sales():
    at = desk_app(120)
    at.button(key="open_sales").click().run()
    return at


def approve_if_asked(at):
    if any("Manager approval needed" in m.value for m in at.markdown):
        [b for b in at.button if "Approve" in b.label][0].click().run()
        return True
    return False


def run_bot_rounds(at):
    at.button(key="start_btn").click().run()
    for _ in range(10):
        if approve_if_asked(at):
            continue
        nxt = [b for b in at.button if b.label.startswith("▶ Next")]
        if not nxt:
            break
        nxt[0].click().run()
    return at


def test_start_page_has_two_cards_and_strategy_login_in_footer():
    at = desk_app(60)
    assert not at.exception
    text = " ".join(m.value for m in at.markdown) + " ".join(c.value for c in at.caption)
    for title in ("Sales Negotiation", "Negotiation Strategy"):
        assert title in text
    assert "Executive Insights" not in text
    assert "strategy@123" in text                                # demo login shown in the Strategy card footer
    assert not any(t.key == "u_sales" for t in at.text_input)   # sales has no login
    at = login("strategy", pw="nope")
    assert any("Wrong login ID" in e.value for e in at.error)


def test_sales_opens_without_login_and_has_no_setup_controls():
    at = open_sales()
    assert not at.exception
    assert any("Sales Negotiation" in m.value for m in at.markdown)
    assert not at.radio and not at.selectbox      # nothing to choose: settings come from Strategy page
    labels = [e.label for e in at.expander]
    assert any("Ask the policy" in l for l in labels) and any("Audit log" in l for l in labels)
    run_bot_rounds(at)
    assert not at.exception
    assert any("WON" in s.value for s in at.success)
    labels = [e.label for e in at.expander]
    assert len(labels) == 2                                   # only Ask the policy + Audit log
    assert not any(w in " ".join(labels) for w in ("Customer Value", "Competitor", "Margin Guard", "guardrails"))
    assert any("Quotation QT-" in m.value for m in at.markdown)   # quotation ready to download


def test_strategy_settings_drive_sales_page_big_deal_approval():
    at = login("strategy")
    assert any("Negotiation Strategy" in m.value for m in at.markdown)
    at.radio(key="s_strategy").set_value("rules").run()
    at.selectbox(key="s_persona").select("service_first").run()
    at.button(key="save_settings").click().run()
    assert any("Saved" in s.value for s in at.success)
    assert settings_store.load()["persona"] == "service_first"

    sales = open_sales()
    sales.button(key="start_btn").click().run()
    assert any("Yotta" in c.value for c in sales.caption)
    assert not any("approval" in m.value.lower() for m in sales.markdown)   # no mid-deal ₹1 crore pause
    saw_accepted = False
    for _ in range(10):
        if any("WON" in s.value for s in sales.success):
            break
        if any("Manager approval needed" in m.value for m in sales.markdown):
            saw_accepted |= any("ACCEPTED" in w.value for w in sales.warning)
            [b for b in sales.button if "Approve" in b.label][0].click().run()
            continue
        [b for b in sales.button if b.label.startswith("▶ Next")][0].click().run()
    assert saw_accepted                                    # manager approves the final accepted value
    assert not sales.exception and any("WON" in s.value for s in sales.success)


def test_live_buyer_mode_from_strategy():
    settings_store.save({"strategy": "rules", "buyer_mode": "human"}, "strategy")
    at = open_sales()
    at.button(key="start_btn").click().run()
    at.selectbox(key="sales_customer").select("C005").run()      # customer account picked next to the chat
    at.chat_input[0].set_value("We need 3 cooling towers, 15% off").run()
    assert at.selectbox(key="sales_customer").disabled            # locked once the negotiation starts
    assert not at.exception and len(at.chat_message) >= 2
    at.chat_input[0].set_value("Can you do Net 45?").run()
    assert not at.exception and len(at.chat_message) >= 4


def test_changed_settings_show_notice_on_running_negotiation():
    at = open_sales()
    at.button(key="start_btn").click().run()
    settings_store.save({"persona": "fake_quote"}, "strategy")
    at.run()
    assert any("settings have changed" in i.value for i in at.info)


def test_logout_returns_to_start():
    at = login("strategy")
    at.button(key="logout").click().run()
    assert any(b.key == "open_sales" for b in at.button)
