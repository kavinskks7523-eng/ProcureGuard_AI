"""Phase 2 tests: navigation, every page, filters/search, guards, logout."""
from datetime import date, timedelta
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from components.navigation import PAGES
from services.sample_data import load_alerts, load_transactions

APP = str(Path(__file__).resolve().parent.parent / "app.py")
USER, EMAIL, PW = "admin", "admin@test.local", "S3cure-Test-Pass"


@pytest.fixture
def at(tmp_path, monkeypatch):
    monkeypatch.setenv("PROCUREGUARD_DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setenv("ADMIN_USERNAME", USER)
    monkeypatch.setenv("ADMIN_EMAIL", EMAIL)
    monkeypatch.setenv("ADMIN_PASSWORD", PW)
    st.cache_resource.clear()
    app = AppTest.from_file(APP, default_timeout=60).run()
    app.text_input(key="login_identifier").set_value(USER)
    app.text_input(key="login_password").set_value(PW)
    app.button[0].click()
    return app.run()


def md(at):
    return " ".join(m.value for m in at.markdown)


def test_sample_data_shape_and_categories():
    tx, al = load_transactions(), load_alerts()
    assert tx["transaction_id"].is_unique and al["alert_id"].is_unique
    assert set(tx["risk_category"]) == {"High", "Medium", "Low"}
    assert tx.loc[tx.risk_category == "High", "risk_score"].min() >= 70
    assert tx.loc[tx.risk_category == "Low", "risk_score"].max() < 40
    assert set(al["transaction_id"]) <= set(tx["transaction_id"])


def test_overview_is_default_after_login(at):
    assert not at.exception
    assert "Overview" in md(at) and "DEMO DATA" in md(at)
    assert len(at.sidebar.radio[0].options) == len(PAGES) == 8
    assert at.sidebar.button(key="logout_btn")


def test_overview_kpis_match_data(at):
    tx = load_transactions()
    text = md(at)
    assert f"{len(tx):,}" in text
    for cat in ("High", "Medium", "Low"):
        assert f"{(tx.risk_category == cat).sum():,}" in text


@pytest.mark.parametrize("label,expected", [
    ("Overview", "Overview"), ("Fraud Alerts", "Fraud Alerts"), ("Invoice History", "Invoice History"),
    ("Product History", "Product History"), ("Supplier Analysis", "Supplier Analysis"),
    ("AI Assistant", "AI Assistant"), ("Reports", "Reports"), ("Data Upload", "Data Upload"),
])
def test_every_page_renders(at, label, expected):
    radio = at.sidebar.radio[0]
    target = next(o for o in radio.options if label in o)
    at = radio.set_value(target).run()
    assert not at.exception, at.exception
    assert f"<h1>{expected}</h1>" in md(at)
    assert "auth_user" in at.session_state          # still authenticated


def test_navigation_round_trip_keeps_session(at):
    for label in ("Reports", "Fraud Alerts", "Overview"):
        r = at.sidebar.radio[0]
        at = r.set_value(next(o for o in r.options if label in o)).run()
        assert at.session_state["auth_user"]["username"] == USER
        assert f"<h1>{label}</h1>" in md(at)


def test_overview_date_filter_reduces_kpis(at):
    tx = load_transactions()
    lo = (tx["date"].max() - timedelta(days=30)).date()
    next(d for d in at.date_input if d.key.startswith("ov_dates")).set_value((lo, tx["date"].max().date())).run()
    at = at.run()
    expected = int((tx["date"] >= str(lo)).sum())
    assert not at.exception
    assert f"{expected:,}" in md(at) and f"{len(tx):,}" not in md(at)


def test_overview_search_filters_recent_table(at):
    at.text_input(key="ov_tx_search").set_value("zzz-no-match").run()
    assert not at.exception
    assert any("No records match" in i.value for i in at.info)


def test_history_pages_are_database_only_empty_state(at):
    """Phase 4: history pages never show demo data; an empty DB shows guidance."""
    r = at.sidebar.radio[0]
    at = r.set_value(next(o for o in r.options if "Invoice" in o)).run()
    assert not at.exception
    assert any("No invoices are stored" in i.value for i in at.info)


def test_alerts_filters(at):
    r = at.sidebar.radio[0]
    at = r.set_value(next(o for o in r.options if "Fraud" in o)).run()
    at.multiselect(key="fa_sev").set_value(["High"]).run()
    assert not at.exception


def test_logout_returns_to_login_and_blocks_pages(at):
    at.sidebar.button(key="logout_btn").click().run()
    assert "auth_user" not in at.session_state
    assert len(at.text_input) == 2 and not at.sidebar.radio
    assert "<h1>Overview</h1>" not in md(at)


@pytest.mark.parametrize("fn", ["render_overview", "render_fraud_alerts", "render_invoice_history",
                                "render_product_history", "render_supplier_analysis",
                                "render_ai_assistant", "render_reports", "render_data_upload"])
def test_each_page_function_is_guarded_when_logged_out(fn):
    mod = {"render_overview": "overview", "render_fraud_alerts": "fraud_alerts",
           "render_invoice_history": "invoice_history", "render_product_history": "product_history",
           "render_supplier_analysis": "supplier_analysis", "render_ai_assistant": "ai_assistant",
           "render_reports": "reports", "render_data_upload": "data_upload"}[fn]

    def script():
        import importlib, sys
        m = importlib.import_module("views." + sys.argv[0])
        getattr(m, sys.argv[1])()

    app = AppTest.from_function(script, args=None, default_timeout=60)
    import sys
    sys.argv = [mod, fn]
    app.run()
    assert not app.exception
    assert app.warning and "sign in" in app.warning[0].value
    assert "<h1>" not in md(app)
