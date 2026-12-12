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

# Demo logins. Change them in .env (COOLTECH_STRATEGY_USER / COOLTECH_STRATEGY_PASSWORD,
# COOLTECH_MANAGER_USER / COOLTECH_MANAGER_PASSWORD). The Sales Negotiation page needs no login.
ROLES = {
    "sales": {"title": "Sales Negotiation", "icon": "🤝", "user": None, "password": None},
    "strategy": {"title": "Negotiation Strategy", "icon": "🎯", "user": "strategy", "password": "strategy@123"},
    "manager": {"title": "Manager Approvals", "icon": "👔", "user": "manager", "password": "manager@123"},
}


@st.cache_resource
def shared_graph():
    """One graph + checkpointer for the whole app process, so a negotiation started from an invite link
    can be approved from the Manager window in another browser session."""
    from langgraph.checkpoint.memory import InMemorySaver
    from app.graph import build_graph
    return build_graph(checkpointer=InMemorySaver())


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


ASSETS = Path(__file__).resolve().parent / "assets"


def asset_uri(name: str) -> str:
    """Data URI for a file in ui/assets (works the same locally and on Streamlit Cloud)."""
    import base64
    mime = {"svg": "image/svg+xml", "jpg": "image/jpeg", "png": "image/png"}[name.rsplit(".", 1)[1]]
    return f"data:{mime};base64," + base64.b64encode((ASSETS / name).read_bytes()).decode()


def negotiation_background() -> None:
    """Negotiation-room picture behind the page, softened so the chat stays easy to read."""
    st.markdown(f"""<style>
[data-testid="stAppViewContainer"] {{
  background: linear-gradient(rgba(240,246,255,.40), rgba(240,246,255,.62)),
              url("{asset_uri('negotiation_room.svg')}") center bottom / cover no-repeat fixed;}}
[data-testid="stHeader"] {{background: transparent;}}
[data-testid="stChatMessage"] {{background: rgba(255,255,255,.93); border-radius: 14px;
  box-shadow: 0 4px 14px rgba(11,42,107,.10); padding: .7rem .9rem; margin-bottom: .5rem;}}
[data-testid="stBottom"] > div {{background: transparent;}}
</style>""", unsafe_allow_html=True)
