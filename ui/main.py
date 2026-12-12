"""CoolTech Deal Desk — Streamlit entry point.

Run:  streamlit run ui/main.py

- Sales Negotiation     (no login)  -> negotiation chat, using the saved strategy settings
- Negotiation Strategy  (login)     -> choose strategy, buyer mode and persona
- Manager Approvals     (login)     -> approve purchase orders and negotiation exceptions
- (no parameters) / ?page=site     -> public CoolTech website, opens first; sign-up / login pop-up
- ?page=desk                        -> Deal Desk sign-in (linked from the website), staff pages above
- ?invite=<token>                   -> buyer negotiation opened from the lead email
- ?po=<token>&decision=approve      -> manager's email link: one-click purchase order decision
"""
import base64
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import streamlit as st  # noqa: E402

from common import DISCLAIMER, ROLES, base_css, check_login, credentials  # noqa: E402

st.set_page_config(page_title="CoolTech Deal Desk", page_icon="❄️", layout="wide",
                   initial_sidebar_state="collapsed")
base_css()

ASSETS = Path(__file__).resolve().parent / "assets"
BLURBS = {
    "sales": "Run the live negotiation with the buyer. The AI agents negotiate inside company policy and "
             "issue the quotation when the buyer accepts.",
    "strategy": "Choose how the agents negotiate: LLM or fixed rules, a Buyer Bot persona or a live buyer.",
    "manager": "Decide exceptions from live negotiations and track purchase orders (approved from the email).",
}


def login_css() -> None:
    bg = base64.b64encode((ASSETS / "industrial_ac_photo.jpg").read_bytes()).decode()
    st.markdown(f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Poppins:wght@400;500;600;700&display=swap');
[data-testid="stApp"] {{
  background:
    linear-gradient(135deg, rgba(4,20,52,.78) 0%, rgba(11,61,140,.50) 50%, rgba(30,111,217,.30) 100%),
    url("data:image/jpeg;base64,{bg}") center center / cover no-repeat fixed;
}}
[data-testid="stHeader"] {{background: transparent;}}
[data-testid="stApp"] *:not([data-testid="stIconMaterial"]) {{font-family: 'Poppins', 'Segoe UI', sans-serif;}}
.block-container {{padding-top: 3rem; max-width: 1250px;}}
.site-link {{text-align:center; margin-top:1.2rem;}} .site-link a {{color:#bfe0ff;}}
.hero {{text-align: center; color: #eaf3ff; margin-bottom: 1.6rem;}}
.hero .badge {{display: inline-block; padding: .3rem .9rem; border-radius: 999px; font-size: .78rem;
  letter-spacing: .08em; text-transform: uppercase; background: rgba(127,195,255,.16);
  border: 1px solid rgba(127,195,255,.45); color: #bfe0ff;}}
.hero h1 {{font-size: 3rem; font-weight: 700; margin: .7rem 0 .3rem; line-height: 1.15;
  background: linear-gradient(90deg, #ffffff 0%, #bfe0ff 50%, #7fc3ff 100%);
  -webkit-background-clip: text; background-clip: text; color: transparent;}}
.hero p {{color: #c9ddf7; font-size: 1.05rem; margin: 0;}}
.chips {{display: flex; gap: .5rem; justify-content: center; flex-wrap: wrap; margin-top: 1rem;}}
.chips span {{padding: .35rem .8rem; border-radius: 10px; font-size: .8rem; color: #dcecff;
  background: rgba(255,255,255,.08); border: 1px solid rgba(255,255,255,.18);}}
.st-key-card_sales, .st-key-card_strategy, .st-key-card_manager {{
  background: linear-gradient(160deg, rgba(255,255,255,.18) 0%, rgba(255,255,255,.07) 100%);
  border: 1px solid rgba(191,224,255,.35); border-radius: 24px; padding: 1.6rem 1.6rem 1.2rem;
  backdrop-filter: blur(14px); -webkit-backdrop-filter: blur(14px);
  box-shadow: 0 20px 50px rgba(2,12,35,.45); min-height: 390px;}}
.st-key-card_sales h3, .st-key-card_strategy h3, .st-key-card_manager h3 {{color: #ffffff; font-weight: 600; margin-bottom: .2rem;}}
.st-key-card_sales p, .st-key-card_strategy p, .st-key-card_manager p, .st-key-card_sales label,
.st-key-card_strategy label, .st-key-card_manager label {{color: #d6e7fb !important;}}
.card-icon {{width: 54px; height: 54px; border-radius: 16px; display: flex; align-items: center;
  justify-content: center; font-size: 1.6rem; margin-bottom: .8rem;
  background: linear-gradient(135deg, #1e6fd9, #7fc3ff); box-shadow: 0 8px 20px rgba(30,111,217,.45);}}
.card-note {{color: #bfe0ff; font-size: .85rem; margin: .4rem 0 1rem;}}
.card-footer {{margin-top: 1rem; padding-top: .8rem; border-top: 1px dashed rgba(191,224,255,.35);
  color: #bfe0ff; font-size: .82rem;}}
.card-footer code {{background: rgba(4,20,52,.55); color: #ffffff; padding: .1rem .45rem; border-radius: 6px;}}
[data-testid="stApp"] .stButton button, [data-testid="stApp"] [data-testid="stFormSubmitButton"] button {{
  background: linear-gradient(90deg, #1e6fd9 0%, #3b8ff0 50%, #5fb0ff 100%); color: #fff; border: none;
  border-radius: 12px; font-weight: 600; padding: .6rem 1rem; box-shadow: 0 8px 22px rgba(30,111,217,.45);}}
[data-testid="stApp"] .stButton button:hover, [data-testid="stApp"] [data-testid="stFormSubmitButton"] button:hover {{
  filter: brightness(1.08); color: #fff;}}
[data-testid="stForm"] {{border: none; padding: 0;}}
[data-testid="stTextInput"] input {{border-radius: 10px; background: rgba(255,255,255,.92);}}
.foot {{text-align: center; color: #9fc2ea; font-size: .78rem; margin-top: 1.8rem;}}
</style>""", unsafe_allow_html=True)


def login_page():
    login_css()
    st.markdown("""
<div class="hero">
  <span class="badge">Agentic Deal Desk · Industrial HVAC</span>
  <h1>❄️ CoolTech Agentic Deal Desk</h1>
  <p>AI agents that negotiate B2B chiller, AHU and AMC deals inside company policy</p>
  <div class="chips"><span>LangGraph multi-agent</span><span>Policy RAG guardrails</span>
  <span>Manager approval</span><span>Auto quotation PDF</span></div>
</div>""", unsafe_allow_html=True)
    left, mid, right = st.columns(3, gap="medium")
    with left, st.container(key="card_sales"):
        st.markdown(f"<div class='card-icon'>🤝</div><h3>{ROLES['sales']['title']}</h3>"
                    f"<p>{BLURBS['sales']}</p><div class='card-note'>No login needed.</div>",
                    unsafe_allow_html=True)
        if st.button("Open Sales Negotiation  →", type="primary", use_container_width=True, key="open_sales"):
            st.session_state.role, st.session_state.user = "sales", "sales"
            st.rerun()
    for col, role in ((mid, "strategy"), (right, "manager")):
        with col, st.container(key=f"card_{role}"):
            st.markdown(f"<div class='card-icon'>{ROLES[role]['icon']}</div><h3>{ROLES[role]['title']}</h3>"
                        f"<p>{BLURBS[role]}</p>", unsafe_allow_html=True)
            with st.form(f"login_{role}"):
                user = st.text_input("Login ID", key=f"u_{role}")
                pw = st.text_input("Password", type="password", key=f"p_{role}")
                if st.form_submit_button("Sign in  →", type="primary", use_container_width=True):
                    if check_login(role, user, pw):
                        st.session_state.role, st.session_state.user = role, user.strip()
                        st.rerun()
                    else:
                        st.error("Wrong login ID or password.")
            u, p = credentials(role)
            st.markdown(f"<div class='card-footer'>Demo login · ID <code>{u}</code> · Password <code>{p}</code></div>",
                        unsafe_allow_html=True)
    st.markdown(f"<div class='foot'>⚠️ {DISCLAIMER}</div>", unsafe_allow_html=True)


qp = st.query_params
role = st.session_state.get("role")
if qp.get("invite"):
    pages = [st.Page("views/portal.py", title="CoolTech AI Deal Desk", icon="❄️", default=True)]
elif qp.get("po"):
    pages = [st.Page("views/po_decision.py", title="Purchase order approval", icon="👔", default=True)]
elif qp.get("page") != "desk" and (qp.get("page") == "site" or not role):
    pages = [st.Page("views/site.py", title="CoolTech Engineering", icon="❄️", default=True)]
elif role == "sales":
    pages = [st.Page("views/deal_desk.py", title="Sales Negotiation", icon="🤝", default=True)]
elif role == "strategy":
    pages = [st.Page("views/strategy.py", title="Negotiation Strategy", icon="🎯", default=True)]
elif role == "manager":
    pages = [st.Page("views/manager.py", title="Manager Approvals", icon="👔", default=True)]
else:
    pages = [st.Page(login_page, title="Sign in", icon="🔐", default=True)]
st.navigation(pages, position="hidden").run()
