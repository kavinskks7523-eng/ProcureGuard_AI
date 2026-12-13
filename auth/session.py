"""Session-based authentication state kept in st.session_state."""
from __future__ import annotations

from functools import wraps
from typing import Callable

import streamlit as st

_KEY = "auth_user"


def login_user(user: dict) -> None:
    # Reset the session first so no stale state survives a login.
    st.session_state.clear()
    st.session_state[_KEY] = user


def logout_user() -> None:
    st.session_state.clear()


def current_user() -> dict | None:
    return st.session_state.get(_KEY)


def is_authenticated() -> bool:
    return current_user() is not None


def require_login(page: Callable[[], None]) -> Callable[[], None]:
    """Decorator guarding every dashboard page. Unauthenticated visitors
    are sent back to the login screen and the page body never runs."""

    @wraps(page)
    def wrapper(*args, **kwargs):
        if not is_authenticated():
            st.warning("Please sign in to continue.")
            st.stop()  # halt this script run; never render the page body
            return None
        return page(*args, **kwargs)

    return wrapper
