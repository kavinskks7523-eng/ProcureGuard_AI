"""Reports and Data Export page (protected): five reports with preview, CSV and Excel downloads, plus the earlier raw exports."""
from __future__ import annotations

import streamlit as st

from auth import require_login
from auth.session import current_user
from components.filters import date_range_filter
from components.header import data_banner, page_header, section_title
from components.kpi import kpi_row
from components.tables import show_table
from config.settings import COLORS, CURRENCY
from services import reports as R
from services.data_provider import get_alerts, get_transactions, is_demo
from services.export import to_csv_bytes

MONEY_WORDS = ("amount", "value", "price", "balance", "paid", "pending", "total", "spend")


def _config(df) -> dict:
    cfg = {}
    for c in df.columns:
        if str(df[c].dtype).startswith(("float", "int")) and any(w in c.lower() for w in MONEY_WORDS) and "pct" not in c.lower() and "count" not in c.lower() \
                and "orders" not in c.lower() and "transactions" not in c.lower() and "invoices" not in c.lower():
            cfg[c] = st.column_config.NumberColumn(c.replace("_", " ").title(), format=f"{CURRENCY}%.2f")
    return cfg


@require_login
def render_reports() -> None:
    page_header("Reports", "Generate and download reports from the stored records")
    data_banner()
    user = current_user() or {}
    c1, c2 = st.columns([2, 2])
    with c1:
        key = st.selectbox("Report", list(R.REPORTS), format_func=R.REPORTS.get, key="rp_kind")
    with c2:
        start, end = date_range_filter(get_transactions(), key="rp", label="Period")
    full = get_transactions()
    full_period = full.empty or (start <= full["date"].min() and end >= full["date"].max())
    try:
        with st.spinner("Generating report…"):
            rep = R.build(key, user, None if full_period else start, None if full_period else end)
    except R.ReportUnavailable as exc:
        st.info(str(exc))
        rep = None
    except Exception:
        st.error("The report could not be generated. Nothing was changed; please try again or choose another period.")
        rep = None

    if rep is not None:
        st.caption(f"**{rep.title}** · period: {rep.period} · {rep.source}")
        kpi_row([{"label": k, "value": v, "accent": COLORS["navy"] if i % 2 == 0 else COLORS["blue"]} for i, (k, v) in enumerate(rep.summary[:5])])
        st.write("")
        names = list(rep.sheets)
        tabs = st.tabs(names) if len(names) > 1 else [st.container()]
        for i, (tab, name) in enumerate(zip(tabs, names)):
            with tab:
                df = rep.sheets[name]
                show_table(df, _config(df), [c for c in ("risk_category", "status", "severity") if c in df.columns], height=360, key=f"rp_tbl_{i}",
                           empty_message="Nothing to show in this section.")
        for n in rep.notes:
            st.caption(n)
        stem = R.file_stem(rep)
        d1, d2 = st.columns(2)
        d1.download_button("⬇️  Download CSV (main table)", R.csv_bytes(rep), f"{stem}.csv", "text/csv", key="rp_csv", width="stretch",
                           on_click=R.log_export, args=(user, key, "csv"))
        d2.download_button("⬇️  Download Excel (all sections)", R.excel_bytes(rep), f"{stem}.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="rp_xlsx", width="stretch",
                           on_click=R.log_export, args=(user, key, "xlsx"))

    section_title("Raw data exports", "Demo data" if is_demo() else "Imported records")
    c1, c2 = st.columns(2)
    with c1:
        st.download_button("⬇️  Transactions (CSV)", to_csv_bytes(get_transactions()),
                           "transactions.csv" if not is_demo() else "demo_transactions.csv", "text/csv", key="dl_tx", width="stretch")
    with c2:
        st.download_button("⬇️  Fraud alerts (CSV)", to_csv_bytes(get_alerts()),
                           "fraud_alerts.csv" if not is_demo() else "demo_alerts.csv", "text/csv", key="dl_alerts", width="stretch")
