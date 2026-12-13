"""Protected dashboard shell (no fraud detection yet)."""
from __future__ import annotations

import streamlit as st

from auth import current_user, require_login
from components.header import info_card, page_header


@require_login
def render_dashboard() -> None:
    user = current_user()
    page_header("Dashboard", f"Welcome, {user['username']}. Your secure workspace is ready.")

    c1, c2, c3 = st.columns(3)
    with c1:
        info_card("Account", user["email"])
    with c2:
        info_card("Role", user["role"].title())
    with c3:
        info_card("Status", "Authenticated session")

    st.write("")
    st.markdown(
        '<div class="pg-card"><span class="pg-badge">Phase 1</span>'
        "<h3 style='margin-top:0.6rem'>Foundation complete</h3>"
        "<p style='color:#5B6B82;margin:0'>Authentication, session handling and the "
        "application shell are in place. Procurement data and fraud analytics "
        "will be added in later phases.</p></div>",
        unsafe_allow_html=True,
    )
