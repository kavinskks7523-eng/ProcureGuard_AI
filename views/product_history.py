"""Product History (protected). Reads ONLY records stored in the database."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from auth import require_login
from components.charts import price_change_chart, price_history_chart, supplier_price_chart
from components.header import db_banner, page_header
from components.kpi import kpi_row
from components.tables import show_table
from config.settings import COLORS, CURRENCY, PRICE_UNUSUAL_PCT, RISK_COLORS
from services.export import to_csv_bytes
from services.history import (
    analyze_prices,
    get_purchases,
    product_summary,
    search_product_keys,
    supplier_price_summary,
)

MONEY = f"{CURRENCY}%.2f"
PCT = "%+.1f%%"


def money(v) -> str:
    return "—" if pd.isna(v) else f"{CURRENCY}{v:,.2f}"


def pct(v) -> str:
    return "—" if pd.isna(v) else f"{v:+.1f}%"


@require_login
def render_product_history() -> None:
    page_header("Product History", "Purchase dates, suppliers, quantities and price changes per product")
    purchases, links = get_purchases()
    if purchases.empty:
        st.info("No purchase orders are stored in the database yet. Import Purchase Orders (and Invoices, to "
                "see suppliers) on the **Data Upload** page, then come back.")
        return
    db_banner()

    c1, c2, c3 = st.columns([2, 2, 1])
    with c1:
        q = st.text_input("Product name or product ID", placeholder="Search products…", key="ph_q").strip()
    with c2:
        thr = st.slider("Unusual price change threshold (%)", 5, 100, int(PRICE_UNUSUAL_PCT), 5, key="ph_thr",
                        help="A purchase is Unusual when its unit price differs from the previous purchase or from "
                             "the median of earlier purchases by at least this much. Notable = half of it.")
    with c3:
        st.write("")
        st.write("")
        only_unusual = st.checkbox("Only unusual", key="ph_unusual")

    analyzed = analyze_prices(purchases, float(thr))
    summary = product_summary(analyzed, links)
    if q:
        keys = search_product_keys(purchases, q)
        summary = summary[summary["product_key"].isin(keys)]
    if only_unusual:
        summary = summary[summary["level"] == "Unusual"]

    kpi_row([
        {"label": "Products", "value": f"{len(summary):,}", "accent": COLORS["navy"]},
        {"label": "Purchases", "value": f"{int(summary['purchases'].sum()):,}", "accent": COLORS["blue"]},
        {"label": "Unusual latest price", "value": f"{(summary['level'] == 'Unusual').sum():,}",
         "subtext": f"change ≥ {thr}%", "accent": RISK_COLORS["High"]},
        {"label": "Suppliers", "value": f"{int(summary['suppliers'].max()) if len(summary) else 0:,}",
         "subtext": "max per product", "accent": RISK_COLORS["Medium"]},
    ])
    st.write("")

    t_list, t_detail = st.tabs(["📦  Products", "📈  Product Details"])
    with t_list:
        _list_tab(summary)
    with t_detail:
        _detail_tab(summary, analyzed, links)


def _list_tab(summary: pd.DataFrame) -> None:
    if summary.empty:
        st.info("No products match the current search.")
        return
    cols = ["product_id", "product", "purchases", "suppliers", "last_purchase", "latest_price",
            "historical_median", "latest_change_pct", "flag"]
    cols = [c for c in cols if c in summary.columns]
    cfg = {
        "product_id": st.column_config.TextColumn("Product ID"),
        "product": st.column_config.TextColumn("Product"),
        "purchases": st.column_config.NumberColumn("Purchases"),
        "suppliers": st.column_config.NumberColumn("Suppliers"),
        "last_purchase": st.column_config.DateColumn("Last Purchase", format="YYYY-MM-DD"),
        "latest_price": st.column_config.NumberColumn("Latest Price", format=MONEY),
        "historical_median": st.column_config.NumberColumn("Historical Median", format=MONEY),
        "latest_change_pct": st.column_config.NumberColumn("Latest Change", format=PCT),
        "flag": st.column_config.TextColumn("Price Flag"),
    }
    show_table(summary[cols], cfg, ["flag"], height=420, key="ph_table")
    st.download_button("⬇️  Download product summary (CSV)", to_csv_bytes(summary[cols]),
                       "product_summary.csv", "text/csv", key="ph_dl")
    with st.container(border=True):
        st.markdown("**Largest latest-price changes**")
        st.plotly_chart(price_change_chart(summary, 12), width="stretch", key="ph_change_chart",
                        config={"displayModeBar": False})


def _detail_tab(summary: pd.DataFrame, analyzed: pd.DataFrame, links: pd.DataFrame) -> None:
    if summary.empty:
        st.info("No products match the current search.")
        return
    labels = {r.product_key: f"{r.product} ({r.product_id})" if r.product_id else r.product
              for r in summary.itertuples()}
    key = st.selectbox("Choose a product", list(labels), format_func=labels.get, key="ph_sel")
    s = summary[summary["product_key"] == key].iloc[0]
    one = analyzed[analyzed["product_key"] == key].sort_values("approval_date")
    latest = one.iloc[-1]

    kpi_row([
        {"label": "Latest unit price", "value": money(s["latest_price"]), "accent": COLORS["navy"]},
        {"label": "Historical median", "value": money(s["historical_median"]), "accent": COLORS["blue"]},
        {"label": "Latest change", "value": pct(s["latest_change_pct"]), "accent": RISK_COLORS["Medium"]},
        {"label": "Price range", "value": f"{money(one['unit_price'].min())} – {money(one['unit_price'].max())}",
         "accent": COLORS["blue"]},
        {"label": "Purchases / suppliers", "value": f"{len(one)} / {int(s['suppliers'])}", "accent": COLORS["navy"]},
    ])
    st.write("")

    if len(one) < 2:
        st.info("Only one purchase is stored for this product, so there is no price history to compare yet.")
    elif latest["level"] == "Unusual":
        st.warning(f"Latest purchase ({latest['po_id']}, {latest['approval_date']:%d %b %Y}) is **unusual**: "
                   f"{pct(latest['vs_previous_pct'])} vs the previous purchase and "
                   f"{pct(latest['vs_history_pct'])} vs the historical median.")
    elif latest["level"] == "Notable":
        st.info(f"Latest purchase is a notable move: {pct(latest['vs_previous_pct'])} vs the previous purchase.")
    else:
        st.success("Latest price is in line with this product's history.")

    with st.container(border=True):
        st.markdown("**Unit price over time**")
        st.plotly_chart(price_history_chart(one), width="stretch", key="ph_hist_chart",
                        config={"displayModeBar": False})

    ss = supplier_price_summary(one, links)
    if not ss.empty:
        with st.container(border=True):
            st.markdown("**Average unit price by supplier**")
            st.plotly_chart(supplier_price_chart(ss), width="stretch", key="ph_sup_chart",
                            config={"displayModeBar": False})

    t_hist, t_sup, t_unusual = st.tabs(["Purchase history", "Suppliers", "Unusual changes"])
    with t_hist:
        cols = ["po_id", "approval_date", "suppliers", "quantity", "unit_price", "change_pct", "level", "department"]
        cols = [c for c in cols if c in one.columns]
        cfg = {
            "po_id": st.column_config.TextColumn("PO ID"),
            "approval_date": st.column_config.DateColumn("Date", format="YYYY-MM-DD"),
            "suppliers": st.column_config.TextColumn("Suppliers"),
            "quantity": st.column_config.NumberColumn("Quantity", format="%g"),
            "unit_price": st.column_config.NumberColumn("Unit Price", format=MONEY),
            "change_pct": st.column_config.NumberColumn("Change", format=PCT),
            "level": st.column_config.TextColumn("Price Flag"),
            "department": st.column_config.TextColumn("Department"),
        }
        show_table(one.sort_values("approval_date", ascending=False)[cols], cfg, ["level"],
                   height=min(80 + 36 * len(one), 420), key="ph_hist_table")
    with t_sup:
        if ss.empty:
            st.info("No invoices are linked to these purchase orders, so suppliers are not known yet.")
        else:
            show_table(ss, {"supplier_name": st.column_config.TextColumn("Supplier"),"first_purchase": st.column_config.DateColumn("First Purchase", format="YYYY-MM-DD"),"last_purchase": st.column_config.DateColumn("Last Purchase", format="YYYY-MM-DD"),"avg_price": st.column_config.NumberColumn("Avg Price", format=MONEY),"min_price": st.column_config.NumberColumn("Min", format=MONEY),"max_price": st.column_config.NumberColumn("Max", format=MONEY),"last_price": st.column_config.NumberColumn("Last Price", format=MONEY),"total_quantity": st.column_config.NumberColumn("Total Qty", format="%g")}, [], height=min(80 + 36 * len(ss), 320), key="ph_sup_table")
    with t_unusual:
        flagged = one[one["level"].isin(["Unusual", "Notable"])]
        if flagged.empty:
            st.success("No unusual or notable price changes for this product.")
        else:
            cols = [c for c in ["po_id", "approval_date", "unit_price", "prev_price", "vs_previous_pct", "vs_history_pct",
                                "level"] if c in flagged.columns]
            show_table(flagged[cols], {
                "approval_date": st.column_config.DateColumn("Date", format="YYYY-MM-DD"),
                "unit_price": st.column_config.NumberColumn("Unit Price", format=MONEY),
                "prev_price": st.column_config.NumberColumn("Previous Price", format=MONEY),
                "vs_previous_pct": st.column_config.NumberColumn("vs Previous", format=PCT),
                "vs_history_pct": st.column_config.NumberColumn("vs History", format=PCT),
                "level": st.column_config.TextColumn("Flag"),
            }, ["level"], height=min(80 + 36 * len(flagged), 320), key="ph_unusual_table")
