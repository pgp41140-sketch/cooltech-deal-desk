"""Sales Negotiation (no login).

Left: the negotiation chat. Right: Ask the policy (RAG search) and the audit log.
Strategy, buyer mode and persona come from the Negotiation Strategy page (app/settings_store.py).
In live-buyer mode the sales user picks the customer account here, next to the buyer's chat box.
When the buyer accepts, the quotation PDF and the post-deal action plan can be downloaded here; both are also emailed.
"""
from pathlib import Path
import uuid

import pandas as pd
import streamlit as st
from langgraph.types import Command

from common import base_css, header, negotiation_background
from app import settings_store
from app.agents.buyer_bot import PERSONA_LABELS, PERSONAS
from app.graph import build_graph, start_state
from app.llm import model_name
from app.tracing import destination, run_config
from app.tools import data_loader as dl
from app.tools.pricing_calc import format_inr
from app.tools.rag import get_policy_rag

base_css()
negotiation_background()


def as_markdown(text: str) -> str:
    """Bullets stay a list; every other line becomes its own paragraph."""
    out, prev_bullet = [], False
    for line in text.split("\n"):
        bullet = line.startswith("- ")
        out.append(("\n" if bullet and not prev_bullet else "\n\n" if not bullet else "\n") + line)
        prev_bullet = bullet
    return "".join(out).strip()


# ---------------- session ----------------
def reset_negotiation():
    for k in ("graph", "cfg"):
        st.session_state.pop(k, None)


def ensure_graph(pause_before_buyer: bool, persona: str, customer_id: str):
    if "graph" not in st.session_state:
        st.session_state.graph = build_graph(pause_before_buyer=pause_before_buyer)
        st.session_state.cfg = run_config(str(uuid.uuid4()), persona, customer_id,
                                          "bot" if pause_before_buyer else "human")
    return st.session_state.graph, st.session_state.cfg


def snapshot():
    if "graph" not in st.session_state:
        return {}, [], ()
    snap = st.session_state.graph.get_state(st.session_state.cfg)
    return snap.values, [i.value for i in snap.interrupts], snap.next


llm = model_name()
header("🤝 Sales Negotiation",
       f"LLM: {llm}{' (add GROQ_API_KEY to .env)' if llm == 'offline' else ''} · "
       f"{destination()}")

# ---------------- settings from the Negotiation Strategy page ----------------
saved = settings_store.load()
cust = dl.customers()
saved_active = {
    "strategy": saved["strategy"],
    "bot": saved["buyer_mode"] == "bot",
    "persona": saved["persona"],
    "fingerprint": settings_store.fingerprint(saved),
}


def describe(a: dict) -> str:
    who = (f"Buyer Bot: {PERSONA_LABELS.get(a['persona'], a['persona'])}" if a["bot"]
           else "Live buyer (type below)")
    strat = "LLM decides each move" if a["strategy"] == "llm" else "Fixed rules"
    if a["strategy"] == "llm" and llm == "offline":
        strat += " (no Groq key, using fixed rules)"
    return f"{who} · Strategy: {strat}"


def start_negotiation():
    reset_negotiation()
    st.session_state.active = dict(saved_active)
    a = st.session_state.active
    if a["bot"]:
        a["customer_id"] = PERSONAS[a["persona"]].customer_id
        g, cfg = ensure_graph(True, a["persona"], a["customer_id"])
        g.invoke(start_state(a["persona"], strategy=a["strategy"]), cfg)


active = st.session_state.get("active")
values, interrupts, next_nodes = snapshot()
status = values.get("status", "not started")
mc = values.get("margin_check") or {}
last_offer = values.get("last_sent_offer") or {}

with st.container(border=True):
    info_col, btn_col = st.columns([4, 1], vertical_alignment="center")
    with info_col:
        st.markdown(describe(active or saved_active))
        st.caption("Set by the Negotiation Strategy team" +
                   (f" ({saved['updated_by']}, {saved['updated_at']})" if saved["updated_at"] else " (default settings)"))
    with btn_col:
        label = "▶ Start negotiation" if not active else "🔄 New negotiation"
        if st.button(label, type="primary" if not active else "secondary",
                     use_container_width=True, key="start_btn"):
            start_negotiation()
            st.rerun()
    if active and active["fingerprint"] != saved_active["fingerprint"]:
        st.info("The Negotiation Strategy settings have changed since this negotiation started. "
                "Tap **New negotiation** to use the new settings.")

k1, k2, k3, k4 = st.columns(4)
k1.metric("Status", status.replace("_", " "))
k2.metric("Round", values.get("round", 0))
k3.metric("Offer on the table (TCV)", format_inr(mc["tcv"]) if mc and last_offer else "—")
k4.metric("Equipment discount",
          f"{last_offer['equipment'][0]['discount_pct']:g}%" if last_offer.get("equipment") else "—")

chat_col, side_col = st.columns([3, 2], gap="large")

# ---------------- chat ----------------
with chat_col:
    st.subheader("Negotiation")
    if not active:
        st.info("👋 Tap **Start negotiation** above to begin with the settings shown.")
    for m in values.get("messages", []):
        with st.chat_message("user" if m["role"] == "buyer" else "assistant",
                             avatar="🧑‍💼" if m["role"] == "buyer" else "❄️"):
            st.markdown(as_markdown(m["text"]))

    if status == "at_risk":
        st.warning("⚠️ The buyer threatened to walk. The agents keep the door open and trade, "
                   "without panic discounts.")
    graph_done = "final_summary" in values
    approval = next((i for i in interrupts if i.get("type") == "approval_request"), None)
    buyer_wait = next((i for i in interrupts if i.get("type") == "buyer_turn"), None)

    if approval:
        with st.container(border=True):
            st.markdown("#### 👔 Manager approval needed")
            st.warning(approval["summary"])
            if approval.get("offer_line"):
                st.markdown(f"**Final negotiated offer:** {approval['offer_line']}")
                a1, a2, a3 = st.columns(3)
                a1.metric("Contract value (TCV)", format_inr(approval["tcv"]))
                a2.metric("Equipment discount", f"{approval['discount_pct']:g}%")
                a3.metric("Rounds", approval.get("rounds", 0))
                if approval.get("buyer_said"):
                    st.caption(f"Buyer's latest message: “{approval['buyer_said']}”")
            for c in approval["citations"]:
                st.caption(c)
            a, r = st.columns(2)
            if a.button("✅ Approve", use_container_width=True, type="primary"):
                st.session_state.graph.invoke(Command(resume={"approved": True, "by": "Sales Head (UI)"}),
                                              st.session_state.cfg)
                st.rerun()
            if r.button("❌ Reject", use_container_width=True):
                st.session_state.graph.invoke(Command(resume={"approved": False, "by": "Sales Head (UI)"}),
                                              st.session_state.cfg)
                st.rerun()
    elif graph_done:
        s = values["final_summary"]
        (st.success if s["status"] == "won" else st.warning)(s["text"])
        q, mail = values.get("quotation"), values.get("email")
        if q and Path(q["path"]).exists():
            with st.container(border=True):
                st.markdown(f"#### 📄 Quotation {q['number']}")
                st.caption(f"Pre-invoice total {format_inr(q['total'])} including GST "
                           f"(subtotal {format_inr(q['subtotal'])}).")
                st.download_button("⬇️ Download quotation (PDF)", Path(q["path"]).read_bytes(),
                                   file_name=Path(q["path"]).name, mime="application/pdf", key="dl_quote")
                if mail:
                    icon = {"sent": "✅", "saved": "📥", "failed": "⚠️"}.get(mail["status"], "")
                    st.caption(f"{icon} Email to procurement ({mail['to']}): **{mail['status']}**. "
                               + mail.get("note", ""))
        po = values.get("po_request")
        if po:
            from app.tools import portal_store
            live = portal_store.get("po_requests", po["token"]) or po
            with st.container(border=True):
                st.markdown("#### 🏭 Purchase order")
                status_txt = {"pending": "⏳ Waiting for the manager's approval",
                              "approved": f"✅ Approved by {live.get('decided_by', '')}: PO {live.get('po_number', '')} "
                                          "released, manufacturing starts",
                              "rejected": f"❌ Rejected by {live.get('decided_by', '')}: {live.get('reason', '')}"}
                st.markdown(status_txt.get(live["status"], live["status"]))
                st.caption(f"Approval email to the manager ({po['email']['to']}): **{po['email']['status']}**. "
                           "The manager approves or rejects from the email. The action plan and the purchase "
                           "order are created only after approval.")
                if live.get("plan_path") and Path(live["plan_path"]).exists():
                    st.markdown(f"**🗓️ Action plan {live['plan_number']}** · " +
                                " · ".join(f"**{k}:** {v}" for k, v in live["key_dates"]))
                    st.caption(f"Action plan email to the departments: **{live.get('plan_email_status', '')}**.")
                    st.download_button("⬇️ Download action plan (PDF)", Path(live["plan_path"]).read_bytes(),
                                       file_name=Path(live["plan_path"]).name, mime="application/pdf", key="dl_plan")
                if live.get("po_path") and Path(live["po_path"]).exists():
                    st.download_button("⬇️ Download purchase order (PDF)", Path(live["po_path"]).read_bytes(),
                                       file_name=Path(live["po_path"]).name, mime="application/pdf", key="dl_po")
        st.caption("Tap **New negotiation** above to start another one.")
    elif active and active["bot"]:
        st.caption(f"Customer account: **{cust.loc[active['customer_id'], 'name']}** ({active['customer_id']}), "
                   f"played by the Buyer Bot")
        if st.button("▶ Next round (buyer replies)", type="primary"):
            st.session_state.graph.invoke(None, st.session_state.cfg)
            st.rerun()
    elif active:
        # customer account sits right next to where the buyer types
        ids = list(cust.index)
        started = bool(values)
        acc_col, _ = st.columns([3, 2], vertical_alignment="bottom")
        with acc_col:
            customer_id = st.selectbox(
                "Customer account", ids, key="sales_customer", disabled=started,
                index=ids.index(saved.get("customer_id")) if saved.get("customer_id") in ids else 0,
                format_func=lambda c: f"{cust.loc[c, 'name']} ({c})",
                help="Pick the buyer's company before the first message. Locked once the negotiation starts.")
        if started:
            customer_id = values.get("customer_id", customer_id)
        else:
            st.caption("Example: *We need 4 AHUs and a 100 TR chiller. Voltas is 20% cheaper. "
                       "Give us 22% off and Net 90.*")
        text = st.chat_input(f"Type as the buyer from {cust.loc[customer_id, 'name']}…") \
            or st.session_state.pop("pending_text", None)
        if text:
            g, cfg = ensure_graph(False, "you", customer_id)
            if not values:
                g.invoke(start_state(active["persona"], buyer_mode="human", opening=text,
                                     customer_id=customer_id, strategy=active["strategy"]), cfg)
            elif buyer_wait:
                g.invoke(Command(resume=text), cfg)
            st.rerun()

# ---------------- side panel: policy search + audit log only ----------------
with side_col:
    with st.expander("🔎 Ask the policy (RAG search)", expanded=True):
        _rag = get_policy_rag()
        _rag.refresh()
        st.caption(f"{len(_rag.chunks)} rules indexed ({len(_rag.added_rules())} added updates), "
                   f"refreshed {_rag.loaded_at}.")
        q = st.text_input("Question", placeholder="Can we give Net 60?", key="rag_q")
        if q:
            for h in get_policy_rag().search(q, k=3):
                st.markdown(f"**{h['rule_id']}** ({h['score']}) {h['text']}")
    log = values.get("audit_log", [])
    with st.expander(f"🧾 Audit log ({len(log)} entries)", expanded=bool(log)):
        if log:
            st.dataframe(pd.DataFrame([{"agent": e["agent"], "event": e["event"],
                                        "detail": str(e.get("summary", ""))[:160]} for e in log]),
                         hide_index=True, use_container_width=True, height=420)
        else:
            st.caption("Every agent decision is logged here once a negotiation starts.")
