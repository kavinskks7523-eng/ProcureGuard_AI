"""Admin login page."""
from __future__ import annotations

import streamlit as st

from auth import login_user
from auth.persistent import start_persistent_session
from auth.service import authenticate
from components.header import brand_header


def render_login() -> None:
    _, mid, _ = st.columns([1, 1.2, 1])
    with mid:
        st.write("")
        brand_header()
        with st.form("login_form", clear_on_submit=False):
            st.markdown("#### Admin sign in")
            identifier = st.text_input("Username or email", placeholder="admin@example.com", key="login_identifier")
            password = st.text_input("Password", type="password", key="login_password")
            submitted = st.form_submit_button("Login", use_container_width=True)

        if submitted:
            result = authenticate(identifier, password)
            if result.success:
                login_user(result.user)
                start_persistent_session(result.user["id"])
                st.rerun()
            else:
                st.error(result.message)
