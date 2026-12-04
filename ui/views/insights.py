"""Executive Insights (executive login): portfolio KPIs + what-if policy simulator.

Each run negotiates one deal per customer account (20 deals) through the real
LangGraph with scripted buyers and the LLM off, so it is free and repeatable.
"""
import pandas as pd
import streamlit as st

from common import base_css, header
from app.simulator import fairness, kpis, run_portfolio
from app.tools.pricing_calc import format_inr

ASKED, GIVEN = "#257de0", "#f47230"   # categorical slots 1 and 2 (validated pair)
base_css()


@st.cache_data(show_spinner=False)
def portfolio(blended_min: float, amc3: float) -> pd.DataFrame:
    return run_portfolio(blended_min=blended_min, amc3_limit=amc3)


def lakh(x: float) -> str:
    return f"₹{x / 1e7:,.2f} Cr" if abs(x) >= 1e7 else f"₹{x / 1e5:,.1f} L"


header("📊 Executive Insights",
       "One simulated negotiation per customer account (20 deals), run through the real agent graph. "
       "Buyers are scripted and the LLM is off, so results are repeatable.")

with st.container(border=True):
    st.markdown("**What-if policy simulator**: move a slider and every deal is re-negotiated under the new policy.")
    w1, w2 = st.columns(2)
    blended = w1.slider("Minimum blended margin (POL-2.5)", 18.0, 30.0, 22.0, 0.5, format="%.1f%%")
    amc3 = w2.slider("Max equipment discount with 3-yr AMC (POL-3.2)", 5.0, 15.0, 10.0, 1.0, format="%.0f%%")
    st.caption("Today's policy: 22% blended margin, 10% discount with a 3-year AMC. Tiles show the change against it.")

with st.spinner("Negotiating 20 deals…"):
    base = portfolio(22.0, 10.0)
    df = portfolio(blended, amc3)
kb, k = kpis(base), kpis(df)
is_baseline = blended == 22.0 and amc3 == 10.0


def delta(key, fmt="{:+.1f}", money=False):
    if is_baseline:
        return None
    d = k[key] - kb[key]
    return (("+" if d >= 0 else "-") + lakh(abs(d))) if money else fmt.format(d)


c = st.columns(4)
c[0].metric("Win rate", f"{k['win_rate_pct']:.0f}%", delta("win_rate_pct", "{:+.0f} pts"))
c[1].metric("Avg discount: asked → given", f"{k['avg_asked_pct']:.1f}% → {k['avg_given_pct']:.1f}%")
c[2].metric("Blended margin (won deals)", f"{k['avg_blended_margin_pct']:.1f}%",
            delta("avg_blended_margin_pct", "{:+.1f} pts"))
c[3].metric("Avg rounds to close", f"{k['avg_rounds']:.1f}", delta("avg_rounds"), delta_color="inverse")
c = st.columns(4)
c[0].metric("Contract value won", lakh(k["tcv_won"]), delta("tcv_won", money=True))
c[1].metric("AMC + spares revenue locked in", lakh(k["recurring_locked"]), delta("recurring_locked", money=True))
c[2].metric("Discount held back vs buyers' asks", lakh(k["margin_protected"]), delta("margin_protected", money=True))
c[3].metric("Still open (with a manager)", f"{k['escalated']} of {k['deals']}", delta("escalated", "{:+.0f}"),
            delta_color="inverse")

if not is_baseline:
    st.info(f"With a {blended:g}% blended-margin floor and {amc3:g}% max discount, the desk wins "
            f"{k['won']} deals instead of {kb['won']} ({k['escalated'] - kb['escalated']:+d} deals still open). "
            f"Contract value changes by {delta('tcv_won', money=True)}.")

left, right = st.columns([3, 2], gap="large")
with left:
    st.subheader("Discount asked vs given (won deals)")
    won = df[df.status == "won"].set_index("customer")
    if won.empty:
        st.warning("No deals won under this policy.")
    else:
        chart = won[["asked_discount_pct", "final_discount_pct"]].rename(
            columns={"asked_discount_pct": "Asked by buyer (%)", "final_discount_pct": "Given (%)"})
        st.bar_chart(chart, color=[ASKED, GIVEN], stack=False, horizontal=True, height=360)
with right:
    st.subheader("Outcomes")
    o = st.columns(3)
    o[0].metric("Won", k["won"])
    o[1].metric("Still open", k["escalated"])
    o[2].metric("Lost", k["lost"])
    st.caption("Guardrail NG-1.1: a deal only closes when the buyer explicitly accepts, so the agents never "
               "record a deal as lost. Still open = no acceptance after 8 simulated rounds; a sales manager "
               "approved the final offer after round 4 (POL-13.2) and the negotiation continues.")
    st.subheader("Fairness check (POL-13.4)")
    f = fairness(df)
    if not f.empty:
        st.dataframe(f.drop(columns=["mean"]).rename(columns={"count": "deals", "min": "min %", "max": "max %",
                                                              "spread": "spread"}),
                     hide_index=True, use_container_width=True)
        st.caption("Similar customers (same value tier) should get similar discounts. "
                   "A spread above 3 points is flagged for review.")

st.subheader("All deals")
show = df.copy()
for col in ("equipment_list", "tcv", "recurring_locked", "margin_protected"):
    show[col] = show[col].map(lambda v: format_inr(v) if v else "—")
st.dataframe(show.drop(columns=["customer_id"]), hide_index=True, use_container_width=True)
