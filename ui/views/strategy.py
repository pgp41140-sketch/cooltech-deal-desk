"""Negotiation Strategy (login): decide how the Sales Negotiation page negotiates."""
import streamlit as st

from common import base_css, header
from app import settings_store
from app.agents.buyer_bot import PERSONA_LABELS, PERSONAS
from app.llm import model_name
from app.tools import data_loader as dl

base_css()
header("🎯 Negotiation Strategy",
       "Settings saved here are what the Sales Negotiation page uses for every new negotiation.")

current = settings_store.load()
cust = dl.customers()
llm = model_name()

left, right = st.columns([3, 2], gap="large")
with left, st.container(border=True):
    st.markdown("#### Negotiation settings")
    strategy = st.radio(
        "How should the agents negotiate?", ["llm", "rules"], key="s_strategy",
        index=0 if current["strategy"] == "llm" else 1, horizontal=True,
        format_func=lambda v: "LLM decides each move" if v == "llm" else "Fixed rules",
        help="LLM: Groq picks each round's move from a menu of policy-approved moves. "
             "Fixed rules: the coded concession plan (works offline).")
    if strategy == "llm" and llm == "offline":
        st.warning("No Groq key found on this computer, so the Sales page will fall back to fixed rules.")
    buyer_mode = st.radio(
        "Who plays the buyer?", ["bot", "human"], key="s_mode",
        index=0 if current["buyer_mode"] == "bot" else 1, horizontal=True,
        format_func=lambda v: "Buyer Bot persona (watch)" if v == "bot" else "Live buyer (sales user types)")
    personas = list(PERSONAS)
    if buyer_mode == "bot":
        persona = st.selectbox(
            "Buyer persona", personas, key="s_persona",
            index=personas.index(current["persona"]) if current["persona"] in personas else 0,
            format_func=lambda k: f"{PERSONA_LABELS.get(k, k)} ({dl.customer(PERSONAS[k].customer_id)['name']})")
        st.caption(PERSONAS[persona].description)
        customer_id = PERSONAS[persona].customer_id
    else:
        persona = current["persona"]
        customer_id = current["customer_id"]
        st.caption("The sales team picks the customer account on the Sales Negotiation page, "
                   "next to the buyer's chat box.")
    if st.button("💾 Save settings", type="primary", key="save_settings"):
        settings_store.save({"strategy": strategy, "buyer_mode": buyer_mode, "persona": persona,
                             "customer_id": customer_id}, st.session_state.get("user", "strategy"))
        st.success("Saved. The Sales Negotiation page will use these settings for its next negotiation.")
        current = settings_store.load()

with right, st.container(border=True):
    st.markdown("#### Live on the Sales page now")
    c = current
    st.markdown(f"**Strategy:** {'LLM decides each move' if c['strategy'] == 'llm' else 'Fixed rules'}")
    if c["buyer_mode"] == "bot":
        st.markdown(f"**Buyer:** Buyer Bot, {PERSONA_LABELS.get(c['persona'], c['persona'])}")
        st.markdown(f"**Customer:** {dl.customer(PERSONAS[c['persona']].customer_id)['name']}")
    else:
        st.markdown("**Buyer:** live buyer (typed on the Sales page)")
        st.markdown("**Customer:** chosen on the Sales page")
    st.caption(f"Last saved by {c['updated_by']} on {c['updated_at']}" if c["updated_at"]
               else "Default settings (not saved yet).")
    st.divider()
    st.caption("Guardrails always apply in every mode: Margin Guard checks every offer, discounts never pass "
               "the customer's justified ceiling, big deals pause for manager approval, and prompt-injection "
               "attempts are blocked.")
