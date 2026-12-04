"""Shared UI helpers: login check, page styling, header bar."""
import hmac
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app  # noqa: E402,F401  (loads .env)
import streamlit as st  # noqa: E402

DISCLAIMER = ("Fictional data, for academic demo only. Customer and competitor names are real companies "
              "used as examples; all prices, payment records and behaviours are invented.")

# Demo logins. Change them in .env (COOLTECH_STRATEGY_USER / COOLTECH_STRATEGY_PASSWORD).
# The Sales Negotiation page needs no login. The other two do.
ROLES = {
    "sales": {"title": "Sales Negotiation", "icon": "🤝", "user": None, "password": None},
    "strategy": {"title": "Negotiation Strategy", "icon": "🎯", "user": "strategy", "password": "strategy@123"},
}


def credentials(role: str) -> tuple[str, str]:
    d = ROLES[role]
    return (os.getenv(f"COOLTECH_{role.upper()}_USER", d["user"]),
            os.getenv(f"COOLTECH_{role.upper()}_PASSWORD", d["password"]))


def check_login(role: str, user: str, password: str) -> bool:
    u, p = credentials(role)
    return hmac.compare_digest(user.strip().encode(), u.encode()) and hmac.compare_digest(password.encode(), p.encode())


def base_css() -> None:
    st.markdown("""
<style>
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], [data-testid="stSidebarNav"] {display: none;}
.block-container {padding-top: 1.6rem;}
</style>""", unsafe_allow_html=True)


def header(title: str, subtitle: str = "") -> None:
    left, right = st.columns([5, 1], vertical_alignment="center")
    with left:
        st.markdown(f"## {title}")
        if subtitle:
            st.caption(subtitle)
    with right:
        role = st.session_state.get("role")
        if role == "sales":
            st.caption("Open access (no login)")
        else:
            st.caption(f"Signed in: **{st.session_state.get('user', '')}** ({ROLES[role]['title'] if role else ''})")
        if st.button("Back to start" if role == "sales" else "Log out", use_container_width=True, key="logout"):
            for k in list(st.session_state.keys()):
                del st.session_state[k]
            st.rerun()
    st.caption("⚠️ " + DISCLAIMER)
