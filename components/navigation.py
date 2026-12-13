"""Sidebar navigation. Add future pages by appending to PAGES and ROUTES (app.py)."""
from __future__ import annotations

import html

import streamlit as st

from auth import current_user, logout_user
from auth.persistent import end_persistent_session
from config.settings import APP_NAME, APP_VERSION

# (label, key) in sidebar order. Logout is a button below the menu.
PAGES: list[tuple[str, str]] = [
    ("📊  Overview", "overview"),
    ("🚨  Fraud Alerts", "fraud_alerts"),
    ("🧾  Invoice History", "invoice_history"),
    ("📦  Product History", "product_history"),
    ("🏢  Supplier Analysis", "supplier_analysis"),
    ("🤖  AI Assistant", "ai_assistant"),
    ("📄  Reports", "reports"),
    ("📤  Data Upload", "data_upload"),
]


def render_sidebar() -> str:
    """Draw the sidebar and return the selected page key."""
    user = current_user() or {}
    with st.sidebar:
        st.markdown(f"### 🛡️ {html.escape(APP_NAME)}")
        st.caption(APP_VERSION)
        st.divider()

        labels = [p[0] for p in PAGES]
        choice = st.radio("Navigation", labels, label_visibility="collapsed", key="nav_choice")
        page_key = dict(PAGES)[choice]

        from services.data_provider import has_real_data
        if has_real_data():                                   # manual override: view the demo data instead
            st.toggle("Show demo data", key="use_demo", help="Temporarily view the built-in sample data. "
                      "Your imported records are not changed.")
        st.divider()
        st.caption("Signed in as")
        st.markdown(f"**{html.escape(user.get('username', ''))}**")
        st.caption(html.escape(user.get("email", "")))
        if st.button("🚪  Logout", key="logout_btn"):
            end_persistent_session()
            logout_user()
            st.rerun()
    return page_key


def goto(page_key: str, **state) -> None:
    """Button callback: open another page with some of its filters pre-set (e.g. goto("invoice_history", ih_sup="Acme")).
    Use as ``st.button(..., on_click=goto, args=("invoice_history",), kwargs={"ih_sup": name})``."""
    st.session_state["nav_choice"] = next(label for label, key in PAGES if key == page_key)
    st.session_state.update(state)
