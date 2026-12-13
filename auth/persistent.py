"""Login that survives a browser refresh.

How it works
------------
* After a successful password login a random 256-bit token is created. Only its
  SHA-256 hash is stored in the database (table `login_sessions`), so a leaked
  database cannot be used to hijack a session.
* The raw token is placed in a browser cookie (`pg_session`, SameSite=Strict).
* On every new browser session, if the cookie holds a valid, unexpired token for an
  active user, that user is signed in again automatically.
* Logout revokes the token on the server, so a stale cookie is useless.

The passwords/hashing/lockout logic in auth.service / auth.security is untouched.
"""
from __future__ import annotations

import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone

import streamlit as st

from auth.session import login_user
from config.settings import SESSION_COOKIE, SESSION_HOURS
from database.db import get_connection

_TOKEN_RE = re.compile(r"^[A-Za-z0-9_\-]{20,128}$")
_TOKEN_KEY = "_session_token"
_COOKIE_KEY = "_set_cookie"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- server side
def create_session(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    now = _now()
    with get_connection() as conn:
        conn.execute("DELETE FROM login_sessions WHERE expires_at < ?", (now.isoformat(),))   # housekeeping
        conn.execute(
            "INSERT INTO login_sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (_hash(token), user_id, now.isoformat(), (now + timedelta(hours=SESSION_HOURS)).isoformat()),
        )
    return token


def lookup(token: str | None) -> dict | None:
    """Return the user dict for a valid, unexpired token of an active user."""
    if not token or not _TOKEN_RE.match(token):
        return None
    with get_connection() as conn:
        row = conn.execute(
            "SELECT u.id, u.username, u.email, u.role, s.expires_at FROM login_sessions s "
            "JOIN users u ON u.id = s.user_id WHERE s.token_hash = ? AND u.is_active = 1",
            (_hash(token),),
        ).fetchone()
    if row is None or datetime.fromisoformat(row["expires_at"]) <= _now():
        return None
    return {"id": row["id"], "username": row["username"], "email": row["email"], "role": row["role"]}


def revoke(token: str | None) -> None:
    if token:
        with get_connection() as conn:
            conn.execute("DELETE FROM login_sessions WHERE token_hash = ?", (_hash(token),))


# --------------------------------------------------------------------------- browser side
def cookie_token() -> str | None:
    try:
        value = st.context.cookies.get(SESSION_COOKIE)
    except Exception:                                   # no request context (e.g. bare scripts)
        return None
    return value if isinstance(value, str) else None


def start_persistent_session(user_id: int) -> None:
    """Call right after login_user(): remembers the login across refreshes."""
    token = create_session(user_id)
    st.session_state[_TOKEN_KEY] = token
    st.session_state[_COOKIE_KEY] = token               # the cookie is written on the next render


def end_persistent_session() -> None:
    """Call before logout_user(): revokes the server-side token."""
    revoke(st.session_state.get(_TOKEN_KEY))
    revoke(cookie_token())


def restore_from_cookie() -> bool:
    """If the browser presents a valid token, sign the user in. Returns True on success."""
    token = cookie_token()
    user = lookup(token)
    if user is None:
        return False
    login_user(user)
    st.session_state[_TOKEN_KEY] = token
    return True


def _run_js(js: str) -> None:
    st.html(f"<script>{js}</script>", unsafe_allow_javascript=True)


def write_pending_cookie() -> None:
    """Emit the Set-Cookie script once, after a fresh login."""
    token = st.session_state.pop(_COOKIE_KEY, None)
    if token and _TOKEN_RE.match(token):
        _run_js(
            f"document.cookie = '{SESSION_COOKIE}={token}; path=/; max-age={SESSION_HOURS * 3600}; "
            "SameSite=Strict' + (location.protocol === 'https:' ? '; Secure' : '');"
        )


def clear_stale_cookie() -> None:
    """Remove a cookie whose token is no longer valid (after logout or expiry)."""
    if cookie_token():
        _run_js(f"document.cookie = '{SESSION_COOKIE}=; path=/; max-age=0; SameSite=Strict';")
