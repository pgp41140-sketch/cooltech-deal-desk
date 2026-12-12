"""Buyer portal: opened from the Lead Generation email link (?invite=<token>).

The buyer negotiates live with the agents (no staff screens, no audit log). Exceptions such as
Net 60 or the final-offer review go to the Manager window; the buyer sees that the team is reviewing.
"""
from pathlib import Path

import streamlit as st
from langgraph.types import Command

from common import DISCLAIMER, negotiation_background, shared_graph
from app import settings_store
from app.graph import start_state
from app.tools import data_loader as dl
from app.tools import portal_store as store
from app.tracing import run_config

st.markdown("""<style>[data-testid="stHeader"]{background:transparent;}
.block-container{max-width:900px;padding-top:1.4rem;}
.portal-head{background:linear-gradient(120deg,#0B2A6B,#1E5BD8);color:#fff;border-radius:18px;padding:1.2rem 1.4rem;
margin-bottom:1rem;} .portal-head h2{color:#fff;margin:0;} .portal-head p{color:#dbe8ff;margin:.3rem 0 0;}</style>""",
            unsafe_allow_html=True)

negotiation_background()
token = st.query_params.get("invite", "")
invite = store.get("invites", token)
if not invite:
    st.error("This negotiation link is not valid or has expired. Please request a new one on our website.")
    st.link_button("Go to the CoolTech website", "?page=site")
    st.stop()

customer_id = invite["customer_id"]
company = dl.customer(customer_id)["name"]
g = shared_graph()
cfg = run_config(invite["thread_id"], "you", customer_id, "human")
snap = g.get_state(cfg)
values, interrupts = snap.values, [i.value for i in snap.interrupts]

st.markdown(f"<div class='portal-head'><h2>❄️ CoolTech AI Deal Desk</h2>"
            f"<p>Welcome, {invite['name'].split()[0]}{'' if company == invite['name'] else ' from ' + company}. Tell us what you need, and negotiate "
            f"price, payment terms and service right here.</p></div>", unsafe_allow_html=True)


def show(text: str) -> str:
    out, prev = [], False
    for line in text.split("\n"):
        bullet = line.startswith("- ")
        out.append(("\n" if bullet and not prev else "\n\n" if not bullet else "\n") + line)
        prev = bullet
    return "".join(out).strip()


for m in values.get("messages", []):
    with st.chat_message("user" if m["role"] == "buyer" else "assistant",
                         avatar="🧑‍💼" if m["role"] == "buyer" else "❄️"):
        st.markdown(show(m["text"]))

approval = next((i for i in interrupts if i.get("type") == "approval_request"), None)
buyer_wait = next((i for i in interrupts if i.get("type") == "buyer_turn"), None)

if "final_summary" in values:
    if values["final_summary"]["status"] == "won":
        st.success("🎉 Thank you! Your order is confirmed. Your quotation is below, and our team will contact you "
                   "about the purchase order and delivery plan.")
        q = values.get("quotation")
        if q and Path(q["path"]).exists():
            st.download_button("⬇️ Download your quotation (PDF)", Path(q["path"]).read_bytes(),
                               file_name=Path(q["path"]).name, mime="application/pdf", key="portal_quote")
        store.update("invites", token, status="won", last_activity=store.now())
    else:
        st.info("Our sales manager will contact you to continue.")
elif approval:
    st.info("⏳ Our team is reviewing your request. This usually takes a few minutes. Tap refresh to see the reply.")
    store.update("invites", token, status="awaiting_approval", last_activity=store.now())
    if st.button("🔄 Refresh", key="portal_refresh"):
        st.rerun()
else:
    if not values:
        st.caption("Example: *We need 4 AHUs and a 100 TR chiller with installation. What is your best price "
                   "with a 3-year AMC?*")
    text = st.chat_input("Type your message…", key="portal_chat")
    if text:
        with st.spinner("CoolTech is preparing a reply…"):
            if not values:
                g.invoke(start_state("tough_negotiator", buyer_mode="human", opening=text, customer_id=customer_id,
                                     strategy=settings_store.load()["strategy"]), cfg)
            elif buyer_wait:
                g.invoke(Command(resume=text), cfg)
        store.update("invites", token, status="negotiating", last_activity=store.now())
        st.rerun()

st.caption("⚠️ " + DISCLAIMER)
