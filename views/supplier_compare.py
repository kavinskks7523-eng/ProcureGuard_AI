"""Supplier comparison tab (Phase 7)."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from components.charts import supplier_compare_chart, supplier_monthly_chart, supplier_price_compare_chart
from components.header import section_title
from components.tables import show_table
from config.settings import CURRENCY
from services import suppliers as S

STATUS_TEXT = {"yes": "● Yes", "no": "–", "not evaluated": "Not evaluated", "insufficient data": "Insufficient data"}


def render_compare_tab(ctx: dict) -> None:
    full = ctx["window_table"]
    if len(full) < 2:
        st.info("At least two suppliers with activity are needed to compare.")
        return
    labels = {r.supplier_id: f"{r.supplier_name} ({r.supplier_id})" for r in full.itertuples()}
    default = list(full.sort_values("invoice_value", ascending=False)["supplier_id"].head(2))
    ids = st.multiselect("Select two or more suppliers", list(labels), format_func=labels.get, default=default, key="sup_cmp")
    if len(ids) < 2:
        st.info("Select at least two suppliers to compare.")
        return
    t, frames = full, ctx["frames"]
    st.caption(S.DISCLAIMER)
    section_title("Comparison table")
    st.dataframe(S.compare_matrix(t, ids), width="stretch", height=640, key="sup_cmp_matrix")

    num = S.compare_numeric(t, ids)
    c1, c2 = st.columns(2)
    with c1:
        with st.container(border=True):
            st.markdown("**Value comparison**")
            st.plotly_chart(supplier_compare_chart(num, {"purchase_value": "PO value", "invoice_value": "Invoiced", "payments_total": "Paid",
                                                          "avg_order_value": "Avg order"}), width="stretch", key="sup_cmp_value",
                            config={"displayModeBar": False})
    with c2:
        with st.container(border=True):
            st.markdown("**Orders, alerts and indicators**")
            st.plotly_chart(supplier_compare_chart(num, {"purchase_orders": "Orders", "alerts_total": "Alerts", "alerts_active": "Active alerts",
                                                          "high_risk_txns": "High-risk txns", "indicator_count": "Indicators"}),
                            width="stretch", key="sup_cmp_counts", config={"displayModeBar": False})

    section_title("Risk indicators side by side", "Result of each supplier-level indicator")
    sel = t[t["supplier_id"].isin(ids)]
    rows = [{"Indicator": label, **{r.supplier_name: STATUS_TEXT[r.indicator_details[code]["status"]] for r in sel.itertuples()}}
            for code, label in S.INDICATORS.items()]
    show_table(pd.DataFrame(rows), {}, [], height=330, key="sup_cmp_ind")

    section_title("Product prices", "Products bought from at least two of the selected suppliers (purchase-order unit prices)")
    prices = S.shared_product_prices(frames, ids)
    if prices.empty:
        st.info("None of the selected suppliers supply the same product, so prices cannot be compared.")
    else:
        prods = prices.drop_duplicates("product_key").set_index("product_key")["product"]
        pk = st.selectbox("Product", list(prods.index), format_func=prods.get, key="sup_cmp_prod")
        with st.container(border=True):
            st.plotly_chart(supplier_price_compare_chart(prices[prices["product_key"] == pk]), width="stretch", key="sup_cmp_price",
                            config={"displayModeBar": False})
        show_table(prices.drop(columns="product_key"),
                   {"avg_unit_price": st.column_config.NumberColumn("Avg Unit Price", format=f"{CURRENCY}%.2f"),
                    "vs_lowest_pct": st.column_config.NumberColumn("vs Lowest", format="%+.1f%%"),
                    "supplier_name": st.column_config.TextColumn("Supplier")}, [], height=min(80 + 36 * len(prices), 360), key="sup_cmp_prices")
    with st.container(border=True):
        st.markdown("**Monthly transaction value**")
        st.plotly_chart(supplier_monthly_chart(S.monthly_activity(frames, ids)), width="stretch", key="sup_cmp_monthly",
                        config={"displayModeBar": False})
