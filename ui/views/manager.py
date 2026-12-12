"""Manager window (login): track purchase orders and decide negotiation exceptions.

Purchase orders are approved or rejected ONLY from the manager's email (views/po_decision.py);
this window shows their status and documents.
"""
from pathlib import Path

import streamlit as st
from langgraph.types import Command

from common import header, shared_graph
from app.tools import portal_store as store
from app.tools.pricing_calc import format_inr
from app.tools.purchase_order import requests
from app.tracing import run_config

header("👔 Manager Approvals", "Purchase orders and negotiation exceptions waiting for your decision")
who = f"{st.session_state.get('user', 'manager')} (Manager)"


def files(rec: dict, prefix: str):
    cols = st.columns(3)
    for col, (label, key) in zip(cols, [("Quotation", "quote_path"), ("Action plan", "plan_path"),
                                        ("Purchase order", "po_path")]):
        p = rec.get(key)
        if p and Path(p).exists():
            col.download_button(f"⬇️ {label}", Path(p).read_bytes(), file_name=Path(p).name,
                                mime="application/pdf", key=f"{prefix}_{key}", use_container_width=True)


# ---------------- purchase orders ----------------
pending = requests("pending")
st.subheader(f"🧾 Purchase orders awaiting approval ({len(pending)})")
st.caption("Purchase orders are approved or rejected only from the APPROVE / REJECT links in the approval email.")
if not pending:
    st.caption("Nothing waiting. A request appears here when a buyer accepts and the action plan is created.")
for rec in pending:
    with st.container(border=True):
        st.markdown(f"#### {rec['customer']} · {rec['quote_number']}")
        m1, m2, m3 = st.columns(3)
        m1.metric("Contract value", format_inr(rec["contract_value"]))
        m2.metric("Incl. GST", format_inr(rec["total_incl_gst"]))
        m3.metric("Site", rec["city"])
        st.markdown("Proposed schedule: " + " · ".join(f"**{k}:** {v}" for k, v in rec["key_dates"]))
        files(rec, rec["token"])
        st.info(f"📧 Waiting for the manager's decision by email "
                f"({'sent' if rec.get('email_status') == 'sent' else 'saved to outbox'}).")

# ---------------- negotiation exceptions from invite links ----------------
g = shared_graph()
waiting = []
for inv in store.load("invites").values():
    snap = g.get_state(run_config(inv["thread_id"], "you", inv["customer_id"], "human"))
    req = next((i.value for i in snap.interrupts if i.value.get("type") == "approval_request"), None)
    if req:
        waiting.append((inv, req))
st.subheader(f"💬 Live negotiations needing a decision ({len(waiting)})")
if not waiting:
    st.caption("Nothing waiting. Requests such as Net 60 or the final-offer review appear here.")
for inv, req in waiting:
    with st.container(border=True):
        st.markdown(f"#### {inv['company']} · {inv['name']}")
        st.warning(req["summary"])
        if req.get("offer_line"):
            st.markdown(f"**Offer:** {req['offer_line']}")
        for c in req.get("citations", []):
            st.caption(c)
        a, r = st.columns(2)
        cfg = run_config(inv["thread_id"], "you", inv["customer_id"], "human")
        if a.button("✅ Approve", type="primary", use_container_width=True, key=f"nok_{inv['token']}"):
            g.invoke(Command(resume={"approved": True, "by": who}), cfg)
            st.rerun()
        if r.button("❌ Reject", use_container_width=True, key=f"nno_{inv['token']}"):
            g.invoke(Command(resume={"approved": False, "by": who}), cfg)
            st.rerun()

# ---------------- history ----------------
done = [r for r in requests() if r["status"] != "pending"]
with st.expander(f"📚 Decided purchase orders ({len(done)})", expanded=False):
    for rec in done:
        icon = "✅" if rec["status"] == "approved" else "❌"
        st.markdown(f"{icon} **{rec['customer']}** · {rec['quote_number']} · {rec['status']} by "
                    f"{rec.get('decided_by', '')} on {rec.get('decided_at', '')[:16].replace('T', ' ')}"
                    + (f" · PO **{rec['po_number']}**" if rec.get("po_number") else "")
                    + (f" · “{rec['reason']}”" if rec.get("reason") else ""))
        files(rec, f"h_{rec['token']}")
leads = sorted(store.load("invites").values(), key=lambda r: r["created"], reverse=True)
with st.expander(f"🌐 Website leads ({len(leads)})"):
    for inv in leads:
        st.markdown(f"**{inv['company']}** · {inv['name']} · {inv['email']} · {inv['industry']} · "
                    f"{inv.get('status', 'invited')} · invite email {inv['email_status']}")
