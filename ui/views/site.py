"""Public CoolTech website (dummy). Open with ?page=site.

On entry a pop-up asks the visitor to sign up (name, email, password, industry) or log in.
The Lead Generation Agent then emails a personal negotiation link (?invite=<token>).
The link is sent ONLY by email: the website never shows it. Fictional company, for an academic demo only.
"""
import os

import streamlit as st

from common import DISCLAIMER, asset_uri
from app.agents.lead_gen import INDUSTRIES
from app.tools import accounts

st.markdown("""
<style>
[data-testid="stHeader"] {background: transparent;}
.block-container {max-width: 1150px; padding-top: 1.2rem;}
.nav {display:flex; justify-content:space-between; align-items:center; padding:.6rem 0 1rem;}
.nav .brand {font-size:1.35rem; font-weight:700; color:#0B2A6B;}
.nav .links span {margin-left:1.4rem; color:#3D5A86; font-size:.92rem;}
.nav .links a.desk {margin-left:1.4rem; background:#0B2A6B; color:#fff !important; padding:.35rem .9rem;
  border-radius:999px; font-size:.88rem; text-decoration:none;}
.hero-site {background: linear-gradient(120deg,#0B2A6B 0%,#1E5BD8 60%,#5FA2FF 100%); color:#fff;
  border-radius:24px; padding:2.6rem 2.4rem; margin-bottom:1.6rem; box-shadow:0 18px 40px rgba(11,42,107,.25);}
.hero-site h1 {font-size:2.5rem; margin:0 0 .6rem; line-height:1.15; color:#fff;}
.hero-site p {font-size:1.08rem; color:#dbe8ff; margin:0;}
.hero-site .tag {display:inline-block; background:rgba(255,255,255,.15); border:1px solid rgba(255,255,255,.35);
  padding:.25rem .8rem; border-radius:999px; font-size:.78rem; letter-spacing:.06em; margin-bottom:.9rem;}
.prod {background:#fff; border:1px solid #BFD9F7; border-radius:18px; padding:1.1rem 1.1rem 1rem; height:100%;
  box-shadow:0 6px 18px rgba(107,143,199,.15);}
.prod .ic {font-size:1.7rem;} .prod h4 {margin:.4rem 0 .2rem; color:#0A1F44;} .prod p {color:#475569; font-size:.9rem; margin:0;}
.st-key-lead_card {background:#F3F8FF; border:1px solid #BFD9F7; border-radius:20px; padding:1.4rem 1.4rem .6rem;}
.bot-hero {position:relative; border-radius:18px; overflow:hidden; padding:1.1rem 1.1rem 1.1rem 1rem;
  display:flex; gap:.9rem; align-items:center; margin-bottom:.8rem; color:#fff;
  background: linear-gradient(110deg, rgba(11,42,107,.92) 0%, rgba(30,91,216,.80) 55%, rgba(30,91,216,.45) 100%),
              var(--bot-bg) center / cover no-repeat;}
.bot-hero img {width:118px; flex:0 0 118px; filter:drop-shadow(0 8px 14px rgba(0,0,0,.35));
  animation: bob 2.6s ease-in-out infinite;}
@keyframes bob {0%,100% {transform:translateY(0)} 50% {transform:translateY(-6px)}}
.bubble {background:#fff; color:#0B2A6B; border-radius:16px 16px 16px 4px; padding:.7rem .9rem;
  box-shadow:0 8px 20px rgba(0,0,0,.18); position:relative;}
.bubble b.big {display:block; font-size:1.12rem; line-height:1.25; margin-bottom:.2rem;}
.bubble span {font-size:.88rem; color:#334155;}
.bot-perks {display:flex; gap:.4rem; flex-wrap:wrap; margin-top:.55rem;}
.bot-perks i {font-style:normal; font-size:.74rem; background:rgba(255,255,255,.16); border:1px solid rgba(255,255,255,.35);
  color:#fff; padding:.18rem .55rem; border-radius:999px;}
div[role="dialog"] {border-radius:22px !important; overflow:hidden;}
.foot-site {text-align:center; color:#64748B; font-size:.78rem; margin-top:2rem;}
</style>""", unsafe_allow_html=True)

st.markdown("""
<div class="nav"><div class="brand">❄️ CoolTech Engineering</div>
<div class="links"><span>Products</span><span>Industries</span><span>Service & AMC</span><span>Contact</span>
<a href="?page=desk" target="_self" class="desk">🤝 AI Deal Desk</a></div></div>
<div class="hero-site"><div class="tag">INDUSTRIAL COOLING · SINCE 1998</div>
<h1>Cooling that keeps critical operations running</h1>
<p>Chillers, air handling units, cooling towers and AMC service for pharma clean rooms, data centres,
hospitals and industrial plants across India.</p></div>""", unsafe_allow_html=True)

cols = st.columns(4)
for col, (ic, name, text) in zip(cols, [
        ("🧊", "Screw chillers", "100 TR and above, built for 24x7 duty"),
        ("🌀", "Air handling units", "10,000 CFM units for clean rooms and offices"),
        ("🏭", "Cooling towers", "150 TR towers for process cooling"),
        ("🛠️", "AMC & spares", "4 to 48-hour response, parts included")]):
    col.markdown(f"<div class='prod'><div class='ic'>{ic}</div><h4>{name}</h4><p>{text}</p></div>",
                 unsafe_allow_html=True)

st.write("")
left, right = st.columns([1, 1.25], gap="large")
with left:
    st.markdown("### Get your price in minutes")
    st.markdown("Skip the long email back-and-forth. Sign up and we'll email you a personal link "
                "to our **AI Deal Desk**: describe what you need, negotiate price, payment terms and AMC "
                "online, and receive a formal quotation the moment you agree.")
    st.markdown("- ✅ Real-time counteroffers, 24x7\n- ✅ Quotation PDF on acceptance\n- ✅ Our team steps in "
                "for anything special")


def auth_forms(p: str = "") -> None:
    """Sign up / Log in. Shown in the pop-up (and on the page if the pop-up is closed)."""
    up, inn = st.tabs(["Sign up", "Log in"])
    with up, st.form(p + "signup_form"):
        name = st.text_input("Name", key=p + "su_name", placeholder="Your name or company name")
        email = st.text_input("Email", key=p + "su_email", value=os.getenv("DEMO_EMAIL", ""),
                              help="Your negotiation link is sent to this inbox.")
        pw = st.text_input("Set a password", type="password", key=p + "su_pw")
        industry = st.selectbox("Industry", list(INDUSTRIES), format_func=INDUSTRIES.get, key=p + "su_industry")
        if st.form_submit_button("Sign up", type="primary", use_container_width=True):
            try:
                with st.spinner("Creating your account and emailing your link…"):
                    r = accounts.sign_up(name, email, pw, industry)
                st.session_state.lead_done = {"name": r["name"], "to": email.strip().lower(),
                                              "status": r["email"]["status"], "how": "signup"}
                st.rerun()
            except ValueError as e:
                st.error(str(e))
    with inn, st.form(p + "login_form"):
        email = st.text_input("Email", key=p + "li_email")
        pw = st.text_input("Password", type="password", key=p + "li_pw")
        if st.form_submit_button("Log in", type="primary", use_container_width=True):
            try:
                r = accounts.log_in(email, pw)
                st.session_state.lead_done = {"name": r["name"], "to": email.strip().lower(),
                                              "status": r["email"]["status"], "how": "login"}
                st.rerun()
            except ValueError as e:
                st.error(str(e))


BOT_HERO = f"""<div class="bot-hero" style="--bot-bg:url('{asset_uri('industrial_ac_photo.jpg')}')">
<img src="{asset_uri('bot.svg')}" alt="CoolTech AI negotiator">
<div><div class="bubble"><b class="big">Hi! I'm CoolBot, your AI negotiator 👋</b>
<span>Think you can get a better deal? <b>Try negotiating with me!</b> Log in now and start negotiating
your price, payment terms and AMC in minutes.</span></div>
<div class="bot-perks"><i>⚡ Live counteroffers</i><i>🕐 Open 24x7</i><i>📄 Instant quotation</i></div></div></div>"""


@st.dialog("Negotiate your best deal with AI", width="large")
def auth_popup() -> None:
    st.markdown(BOT_HERO, unsafe_allow_html=True)
    st.caption("Sign up or log in. Your personal negotiation link is sent to your email.")
    auth_forms("pop_")


with right, st.container(key="lead_card"):
    done = st.session_state.get("lead_done")
    if done:
        st.success(f"Thank you, {done['name'].split()[0]}! "
                   f"{'Your account is ready. ' if done['how'] == 'signup' else 'Welcome back. '}"
                   f"We've emailed your personal negotiation link to **{done['to']}**.")
        st.markdown("📬 Open your inbox and click the link in our email to start negotiating.")
        if done["status"] != "sent":
            st.info("Demo mode: email sending (SMTP) is not set up on this server, so the email was saved to "
                    "the outbox folder instead of being sent.")
        if st.button("Log out", key="site_logout"):
            del st.session_state["lead_done"]
            st.rerun()
    else:
        st.markdown(BOT_HERO, unsafe_allow_html=True)
        st.caption("Sign up or log in. Your personal negotiation link is sent to your email.")
        auth_forms()
        if not st.session_state.get("popup_seen"):
            st.session_state.popup_seen = True
            auth_popup()

st.markdown(f"<div class='foot-site'>⚠️ {DISCLAIMER}<br>CoolTech Engineering is a fictional company.</div>",
            unsafe_allow_html=True)
