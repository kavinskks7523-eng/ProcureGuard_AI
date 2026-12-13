"""Phase 1 tests: hashing, login, invalid login, lockout, guard, persistence, logout."""
import sqlite3
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from auth.security import hash_password, verify_password

APP = str(Path(__file__).resolve().parent.parent / "app.py")
USER, EMAIL, PW = "admin", "admin@test.local", "S3cure-Test-Pass"


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setenv("PROCUREGUARD_DB_PATH", str(path))
    monkeypatch.setenv("ADMIN_USERNAME", USER)
    monkeypatch.setenv("ADMIN_EMAIL", EMAIL)
    monkeypatch.setenv("ADMIN_PASSWORD", PW)
    st.cache_resource.clear()
    return path


def fresh() -> AppTest:
    return AppTest.from_file(APP, default_timeout=30).run()


def login(at: AppTest, ident: str, pw: str) -> AppTest:
    at.text_input(key="login_identifier").set_value(ident)
    at.text_input(key="login_password").set_value(pw)
    at.button[0].click()
    return at.run()


# ---- hashing -------------------------------------------------------------
def test_hash_is_salted_and_verifies():
    h1, h2 = hash_password("abc12345"), hash_password("abc12345")
    assert h1 != h2 and "abc12345" not in h1
    assert verify_password("abc12345", h1)
    assert not verify_password("wrong", h1)


def test_password_stored_hashed_not_plain(db):
    fresh()
    row = sqlite3.connect(db).execute("SELECT password_hash FROM users").fetchone()
    assert row[0].startswith("$2") and PW not in row[0]


# ---- UI flows ------------------------------------------------------------
def test_login_page_shown_when_logged_out(db):
    at = fresh()
    assert not at.exception
    assert any("ProcureGuard AI" in m.value for m in at.markdown)
    assert len(at.text_input) == 2


def test_valid_login_by_username_and_email(db):
    for ident in (USER, EMAIL):
        st.cache_resource.clear()
        at = login(fresh(), ident, PW)
        assert not at.exception
        assert at.session_state["auth_user"]["username"] == USER
        assert any("Overview" in m.value for m in at.markdown)


def test_invalid_login_rejected(db):
    at = login(fresh(), USER, "wrong-password")
    assert at.error and "Invalid" in at.error[0].value
    assert "auth_user" not in at.session_state
    at = login(fresh(), "nobody", PW)
    assert at.error and "Invalid" in at.error[0].value  # same generic message


def test_empty_fields_rejected(db):
    at = login(fresh(), "", "")
    assert at.error and "auth_user" not in at.session_state


def test_session_persists_across_reruns_and_interaction(db):
    at = login(fresh(), USER, PW)
    for _ in range(3):
        at.run()
        assert at.session_state["auth_user"]["email"] == EMAIL
        assert not [t for t in at.text_input if t.key in ("login_identifier", "login_password")]  # login form not shown again
    at.sidebar.radio[0].set_value(at.sidebar.radio[0].options[0]).run()
    assert at.session_state["auth_user"]["username"] == USER


def test_logout_clears_session(db):
    at = login(fresh(), USER, PW)
    at.sidebar.button(key="logout_btn").click().run()
    assert "auth_user" not in at.session_state
    assert len(at.text_input) == 2  # back on login page


def test_dashboard_blocked_without_login(db):
    def script():
        from views.dashboard import render_dashboard
        render_dashboard()

    at = AppTest.from_function(script, default_timeout=30).run()
    assert not at.exception
    assert at.warning and "sign in" in at.warning[0].value
    # Guard stops the page body: no welcome header rendered.
    assert not any("Welcome" in m.value for m in at.markdown)


def test_lockout_after_repeated_failures(db):
    at = fresh()
    for _ in range(5):
        at = login(at, USER, "bad-password")
    at = login(at, USER, PW)  # correct password but locked
    assert "auth_user" not in at.session_state
    assert "Too many" in at.error[0].value


def test_missing_env_shows_config_error(tmp_path, monkeypatch):
    monkeypatch.setenv("PROCUREGUARD_DB_PATH", str(tmp_path / "x.db"))
    for k in ("ADMIN_USERNAME", "ADMIN_EMAIL", "ADMIN_PASSWORD"):
        monkeypatch.setenv(k, "")
    st.cache_resource.clear()
    at = fresh()
    assert any("not configured" in e.value for e in at.error)
