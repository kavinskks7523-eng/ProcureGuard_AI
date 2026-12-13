"""Overview dashboard (protected)."""
from __future__ import annotations

import streamlit as st

from auth import require_login
from components.alerts import alert_list
from components.charts import (
    monthly_transactions_chart,
    risk_distribution_chart,
    supplier_transactions_chart,
    suspicious_trend_chart,
)
from components.filters import apply_search, date_range_filter, filter_by_date, search_box
from components.header import data_banner, page_header, section_title
from components.kpi import kpi_row
from components.tables import TRANSACTION_COLUMNS, data_table, show_table
from config.settings import COLORS, CURRENCY, RISK_COLORS
from services.alerts import get_alert_frame, recent_suspicious, summary
from services.data_provider import get_transactions, has_real_data


def _panel(title: str, fig, key: str) -> None:
    with st.container(border=True):
        st.markdown(f"**{title}**")
        st.plotly_chart(fig, width="stretch", key=key, config={"displayModeBar": False})


@require_login
def render_overview() -> None:
    page_header("Overview", "Procurement activity and risk at a glance")
    data_banner()

    tx_all = get_transactions()
    alerts_all = get_alert_frame()
    f1, _ = st.columns([1, 2])
    with f1:
        start, end = date_range_filter(tx_all, key="ov")
    tx = filter_by_date(tx_all, start, end)
    # alerts belong to the period of their TRANSACTION (alerts are created when detection runs, which can be much later)
    alerts = alerts_all[(alerts_all["txn_date"] >= start) & (alerts_all["txn_date"] <= end)]

    total = len(tx)
    counts = tx["risk_category"].value_counts()

    unscored = int((tx["risk_category"] == "Unscored").sum())

    def pct(n: int) -> str:
        return f"{n / total:.1%} of transactions" if total else "–"

    kpi_row([
        {"label": "Total Transactions", "value": f"{total:,}",
         "subtext": f"Total value {CURRENCY}{tx['amount'].sum():,.0f}" + (f" · {unscored:,} unscored" if unscored else ""),
         "accent": COLORS["navy"]},
        {"label": "High Risk", "value": f"{counts.get('High', 0):,}",
         "subtext": pct(counts.get("High", 0)), "accent": RISK_COLORS["High"]},
        {"label": "Medium Risk", "value": f"{counts.get('Medium', 0):,}",
         "subtext": pct(counts.get("Medium", 0)), "accent": RISK_COLORS["Medium"]},
        {"label": "Low Risk", "value": f"{counts.get('Low', 0):,}",
         "subtext": pct(counts.get("Low", 0)), "accent": RISK_COLORS["Low"]},
    ])

    section_title("Fraud alert management", "Each alert is counted once; alerts are placed by their transaction date")
    af = alerts
    s = summary(af)
    kpi_row([
        {"label": "Total Alerts", "value": f"{s['total']:,}", "subtext": f"{s['suspicious_transactions']:,} suspicious transactions", "accent": COLORS["navy"]},
        {"label": "High-Risk Alerts", "value": f"{s['High']:,}", "accent": RISK_COLORS["High"]},
        {"label": "Medium-Risk Alerts", "value": f"{s['Medium']:,}", "accent": RISK_COLORS["Medium"]},
        {"label": "Low-Risk Alerts", "value": f"{s['Low']:,}", "accent": RISK_COLORS["Low"]},
        {"label": "Pending Reviews", "value": f"{s['pending']:,}", "subtext": "Open or Under Review", "accent": COLORS["blue"]},
    ])
    st.caption("Indicators are suspicious signs for review, not confirmed fraud. Risk categories use initial demonstration thresholds.")
    rs = recent_suspicious(af)
    if not rs.empty:
        st.markdown("**Recently detected suspicious transactions**")
        show_table(rs[["date", "transaction_id", "supplier_name", "amount", "risk_score", "risk_category", "alerts", "indicators"]],
                   {"date": st.column_config.DateColumn("Detected", format="YYYY-MM-DD"),
                    "transaction_id": st.column_config.TextColumn("Transaction"), "supplier_name": st.column_config.TextColumn("Supplier"),
                    "amount": st.column_config.NumberColumn("Amount", format=f"{CURRENCY}%.2f"),
                    "risk_score": st.column_config.ProgressColumn("Risk Score", min_value=0, max_value=100, format="%.0f"),
                    "risk_category": st.column_config.TextColumn("Risk"), "alerts": st.column_config.NumberColumn("Alerts"),
                    "indicators": st.column_config.TextColumn("Indicators", width="large")},
                   ["risk_category"], height=min(80 + 36 * len(rs), 340), key="ov_recent_susp")

    if has_real_data():
        _supplier_attention()

    section_title("Analytics", "Reflects the selected date range")
    c1, c2 = st.columns(2)
    with c1:
        _panel("Risk distribution", risk_distribution_chart(tx), "ov_risk")
    with c2:
        _panel("Monthly procurement transactions", monthly_transactions_chart(tx), "ov_monthly")
    c3, c4 = st.columns(2)
    with c3:
        _panel("Supplier transaction analysis (top 10)", supplier_transactions_chart(tx), "ov_supplier")
    with c4:
        _panel("Suspicious transaction trends", suspicious_trend_chart(tx), "ov_trend")

    left, right = st.columns([3.1, 1])
    with left:
        section_title("Recent Transactions", "Latest 15 matching records")
        q = search_box("ov_tx", "Search by transaction ID, supplier, invoice or status…")
        recent = apply_search(tx, q, ["transaction_id", "supplier_name", "invoice_number", "status"])
        data_table(recent.head(15), TRANSACTION_COLUMNS, height=560, key="ov_tx_table")
    with right:
        section_title("Recent Fraud Alerts")
        alert_list(alerts, limit=6)


def _supplier_attention() -> None:
    """Phase 7: suppliers with the most risk indicators (imported data only; indicators are not findings of fraud)."""
    from components.navigation import goto
    from config.settings import RISK_COLORS as _RC
    from fraud.settings_store import load_config
    from services import suppliers as S
    frames = S.get_frames()
    t = S.build_supplier_table(frames, load_config())
    if t.empty:
        return
    n = S.dashboard_numbers(t)
    section_title("Supplier analysis", "Suppliers with triggered risk indicators; indicators need human verification")
    kpi_row([
        {"label": "Suppliers", "value": f"{n['suppliers']:,}", "accent": COLORS["navy"]},
        {"label": "High-Risk Indicators", "value": f"{n['high_risk_suppliers']:,}", "subtext": "suppliers", "accent": _RC["High"]},
        {"label": "Repeated Alerts", "value": f"{n['repeated_alert_suppliers']:,}", "subtext": "suppliers", "accent": _RC["Medium"]},
    ])
    att = t[t["indicator_count"] > 0].head(5)
    if not att.empty:
        show_table(att[["supplier_name", "indicator_count", "alerts_active", "risk_category", "indicators"]],
                   {"supplier_name": st.column_config.TextColumn("Supplier"), "indicator_count": st.column_config.NumberColumn("Indicators"),
                    "alerts_active": st.column_config.NumberColumn("Active Alerts"), "risk_category": st.column_config.TextColumn("Category"),
                    "indicators": st.column_config.TextColumn("Matched", width="large")},
                   ["risk_category"], height=min(80 + 36 * len(att), 260), key="ov_sup_attention")
    st.button("Open Supplier Analysis →", key="ov_go_sup", on_click=goto, args=("supplier_analysis",))
