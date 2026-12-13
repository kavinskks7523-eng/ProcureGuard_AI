"""Supplier Analysis page (protected): Phase 7 advanced analysis plus the original Phase 2 risk-mix view."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from auth import require_login
from auth.session import current_user
from components.charts import supplier_transactions_chart
from components.filters import apply_search, date_range_filter, filter_by_date, search_box
from components.header import data_banner, db_banner, page_header, section_title
from config.settings import CURRENCY, RISK_ORDER_ALL
from fraud.settings_store import load_config
from services import suppliers as S
from services.data_provider import get_transactions, has_real_data
from services.supplier_relationships import find_relationships
from views.supplier_compare import render_compare_tab
from views.supplier_dashboard import render_supplier_dashboard
from views.supplier_overview import render_suppliers_tab
from views.supplier_relationships_view import render_relationships_tab


@require_login
def render_supplier_analysis() -> None:
    page_header("Supplier Analysis", "Supplier behaviour, risk indicators, comparison and possible connections")
    data_banner()
    user = current_user() or {}
    tab_sup, tab_dash, tab_cmp, tab_rel, tab_mix = st.tabs(["📋  Suppliers", "📊  Dashboard", "⚖️  Compare", "🔗  Relationships", "📈  Risk Mix"])
    if has_real_data():
        ctx = _context(user)
        with tab_sup:
            render_suppliers_tab(ctx)
        with tab_dash:
            render_supplier_dashboard(ctx)
        with tab_cmp:
            render_compare_tab(ctx)
        with tab_rel:
            render_relationships_tab(ctx)
    else:
        for tab in (tab_sup, tab_dash, tab_cmp, tab_rel):
            with tab:
                st.info("Advanced supplier analysis uses imported records only. Upload Suppliers, Purchase Orders, Invoices and Payments on the "
                        "**Data Upload** page first.")
    with tab_mix:
        _risk_mix_tab()


def _context(user: dict) -> dict:
    """Shared filters (name/ID search, date range, risk category) and the supplier table they produce."""
    cfg, frames = load_config(), S.get_frames()
    db_banner()
    dates = pd.concat([frames["txns"]["txn_date"], frames["invoices"]["invoice_date"]]).dropna()
    bounds = pd.DataFrame({"date": [dates.min(), dates.max()]}) if len(dates) else pd.DataFrame({"date": pd.to_datetime([])})
    f1, f2, f3 = st.columns([2, 2, 2])
    with f1:
        q = st.text_input("Search supplier name or ID", placeholder="Search suppliers…", key="sup_q").strip()
    with f2:
        start, end = date_range_filter(bounds, key="sup", label="Activity date range")
    with f3:
        cats = st.multiselect("Risk category", RISK_ORDER_ALL, default=RISK_ORDER_ALL, key="sup_cat")
    full_window = len(dates) == 0 or (start <= dates.min() and end >= dates.max())
    window = S.build_supplier_table(frames, cfg, None if full_window else start, None if full_window else end)
    table = S.filter_table(window, q, cats)
    return {"frames": frames, "cfg": cfg, "user": user, "privileged": S.can_view_sensitive(user), "detected": bool(frames["detected"]),
            "table": table, "window_table": window, "groups": find_relationships(frames["suppliers"], reveal=False)}


def _risk_mix_tab() -> None:
    """Original Phase 2 view (works on demo or imported data); kept unchanged."""
    tx = get_transactions()
    c1, c2 = st.columns([1, 2])
    with c1:
        start, end = date_range_filter(tx, key="sa")
    with c2:
        q = search_box("sa", "Search suppliers…")
    df = filter_by_date(tx, start, end)

    section_title("Risk mix – top 10 suppliers")
    with st.container(border=True):
        st.plotly_chart(supplier_transactions_chart(df), width="stretch", key="sa_chart", config={"displayModeBar": False})

    g = df.groupby(["supplier_id", "supplier_name"])
    summary = g.agg(
        transactions=("transaction_id", "count"),
        total_spend=("amount", "sum"),
        avg_risk=("risk_score", "mean"),
        high=("risk_category", lambda s: int((s == "High").sum())),
        medium=("risk_category", lambda s: int((s == "Medium").sum())),
    ).reset_index().sort_values("avg_risk", ascending=False)
    summary = apply_search(summary, q, ["supplier_id", "supplier_name"])

    section_title("Supplier summary", "Sorted by average risk score")
    if summary.empty:
        st.info("No suppliers match the current filters.")
        return
    st.dataframe(
        summary, hide_index=True, width="stretch", height=480,
        column_config={
            "supplier_id": "Supplier ID", "supplier_name": "Supplier Name",
            "transactions": st.column_config.NumberColumn("Transactions", format="%d"),
            "total_spend": st.column_config.NumberColumn("Total Spend", format=f"{CURRENCY}%.0f"),
            "avg_risk": st.column_config.ProgressColumn("Avg Risk Score", min_value=0, max_value=100, format="%.0f"),
            "high": st.column_config.NumberColumn("High", format="%d"),
            "medium": st.column_config.NumberColumn("Medium", format="%d"),
        },
    )
