"""Supplier dashboard tab (Phase 7)."""
from __future__ import annotations

import streamlit as st

from components.charts import supplier_category_chart, supplier_monthly_chart, supplier_value_chart
from components.header import section_title
from components.kpi import kpi_row
from components.tables import show_table
from config.settings import COLORS, CURRENCY, RISK_COLORS
from services import suppliers as S


def render_supplier_dashboard(ctx: dict) -> None:
    t, frames = ctx["table"], ctx["frames"]
    if t.empty:
        st.info("No suppliers match the current filters.")
        return
    n = S.dashboard_numbers(t)
    kpi_row([
        {"label": "Suppliers", "value": f"{n['suppliers']:,}", "accent": COLORS["navy"]},
        {"label": "Total procurement value", "value": S.money(n["total_value"]), "subtext": "invoiced", "accent": COLORS["blue"]},
        {"label": "High-risk indicators", "value": f"{n['high_risk_suppliers']:,}", "subtext": "suppliers", "accent": RISK_COLORS["High"]},
        {"label": "Repeated suspicious alerts", "value": f"{n['repeated_alert_suppliers']:,}", "subtext": "suppliers", "accent": RISK_COLORS["Medium"]},
    ])
    st.caption(S.DISCLAIMER)
    if not ctx["detected"]:
        st.info("Alert-based indicators are not evaluated until detection has been run and saved.")
    c1, c2 = st.columns([3, 2])
    with c1:
        with st.container(border=True):
            st.markdown("**Top suppliers by invoiced value** (colour = supplier indicator category)")
            st.plotly_chart(supplier_value_chart(t), width="stretch", key="sup_dash_value", config={"displayModeBar": False})
    with c2:
        with st.container(border=True):
            st.markdown("**Suppliers by indicator category**")
            st.plotly_chart(supplier_category_chart(t), width="stretch", key="sup_dash_cat", config={"displayModeBar": False})
    top = t.sort_values("invoice_value", ascending=False).head(5)
    with st.container(border=True):
        st.markdown("**Monthly activity of the 5 largest suppliers**")
        st.plotly_chart(supplier_monthly_chart(S.monthly_activity(frames, top["supplier_id"].tolist())), width="stretch",
                        key="sup_dash_monthly", config={"displayModeBar": False})
    left, right = st.columns(2)
    with left:
        section_title("Suppliers with the most indicators")
        att = t[t["indicator_count"] > 0].head(8)
        show_table(att[["supplier_name", "indicator_count", "alerts_active", "risk_category", "indicators"]],
                   {"supplier_name": st.column_config.TextColumn("Supplier"), "indicator_count": st.column_config.NumberColumn("Indicators"),
                    "alerts_active": st.column_config.NumberColumn("Active Alerts"), "risk_category": st.column_config.TextColumn("Category"),
                    "indicators": st.column_config.TextColumn("Matched", width="large")},
                   ["risk_category"], height=min(80 + 36 * max(len(att), 1), 340), key="sup_dash_att",
                   empty_message="No supplier has a triggered indicator.")
    with right:
        section_title("Recent supplier activity", "Latest transactions")
        rec = S.recent_activity(frames)
        show_table(rec, {"txn_date": st.column_config.DateColumn("Date", format="YYYY-MM-DD"),
                         "supplier_name": st.column_config.TextColumn("Supplier"), "transaction_id": st.column_config.TextColumn("Transaction"),
                         "amount": st.column_config.NumberColumn("Amount", format=f"{CURRENCY}%.2f"),
                         "risk_score": st.column_config.NumberColumn("Risk", format="%.0f"), "risk_category": st.column_config.TextColumn("Category")},
                   ["risk_category"], height=360, key="sup_dash_recent")
