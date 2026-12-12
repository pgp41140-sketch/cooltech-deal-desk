"""Purchase-order decision page, opened ONLY from the manager's email (?po=<token>&decision=approve|reject).

The private link in the email is the manager's authority for this one purchase order (NG-7.2), so no
sign-in is needed. The manager confirms with one click; a rejection needs a short reason.
"""
import streamlit as st

from common import DISCLAIMER, base_css
from app.tools.pricing_calc import format_inr
from app.tools.purchase_order import decide
from app.tools import portal_store as store

base_css()
token = st.query_params.get("po", "")
choice = st.query_params.get("decision", "approve")
rec = store.get("po_requests", token)

st.markdown("## 👔 Purchase order approval")
if not rec:
    st.error("This approval link is not valid. Please use the link in the latest approval email.")
    st.stop()

with st.container(border=True):
    st.markdown(f"#### {rec['customer']} · Quotation {rec['quote_number']}")
    m1, m2, m3 = st.columns(3)
    m1.metric("Contract value", format_inr(rec["contract_value"]))
    m2.metric("Incl. GST", format_inr(rec["total_incl_gst"]))
    m3.metric("Site", rec["city"] or "-")
    st.markdown(("Schedule: " if rec.get("plan_number") else "Proposed schedule: ") +
                " · ".join(f"**{k}:** {v}" for k, v in rec["key_dates"]))

if rec["status"] != "pending":
    icon = "✅" if rec["status"] == "approved" else "❌"
    st.success(f"{icon} This purchase order was already **{rec['status']}** by {rec.get('decided_by', 'the manager')} "
               f"on {str(rec.get('decided_at', ''))[:16].replace('T', ' ')}."
               + (f" PO number: **{rec['po_number']}**. Manufacturing has been told to start." if rec.get("po_number") else ""))
    st.stop()

if choice == "reject":
    reason = st.text_area("Reason for rejecting (sent to Sales)", key="po_reason")
    if st.button("❌ Confirm reject", type="primary", key="po_reject"):
        if not reason.strip():
            st.error("Please add a reason so Sales knows what to fix.")
        else:
            decide(token, False, "Manager (email link)", reason)
            st.rerun()
    st.caption("Changed your mind? Use the APPROVE link in the email instead.")
else:
    if st.button("✅ Confirm approve: place the purchase order", type="primary", key="po_approve"):
        decide(token, True, "Manager (email link)")
        st.rerun()
    st.caption("Approving creates the action plan and the purchase order, and emails both to the departments.")

st.caption(f"⚠️ {DISCLAIMER}")
