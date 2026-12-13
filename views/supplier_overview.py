"""Suppliers tab: overview table, search/filters (shared), and the per-supplier detail panel (Phase 7)."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from components.charts import supplier_monthly_chart
from components.header import section_title
from components.kpi import detail_card, kpi_row
from components.navigation import goto
from components.tables import show_table
from config.settings import COLORS, CURRENCY, RISK_COLORS
from services import suppliers as S
from services.alerts import get_alert_frame
from services.export import to_csv_bytes
from services.supplier_relationships import for_supplier

LIST_CONFIG = {
    "supplier_id": st.column_config.TextColumn("Supplier ID", width="small"),
    "supplier_name": st.column_config.TextColumn("Supplier"),
    "contact": st.column_config.TextColumn("Contact"),
    "purchase_orders": st.column_config.NumberColumn("POs"),
    "invoice_value": st.column_config.NumberColumn("Invoice Value", format=f"{CURRENCY}%.2f"),
    "payments_total": st.column_config.NumberColumn("Payments", format=f"{CURRENCY}%.2f"),
    "transactions": st.column_config.NumberColumn("Transactions"),
    "alerts_total": st.column_config.NumberColumn("Alerts"),
    "alerts_active": st.column_config.NumberColumn("Active Alerts"),
    "avg_txn_value": st.column_config.NumberColumn("Avg Transaction", format=f"{CURRENCY}%.2f"),
    "latest_txn_date": st.column_config.DateColumn("Latest Transaction", format="YYYY-MM-DD"),
    "risk_category": st.column_config.TextColumn("Risk Category", width="small"),
    "indicator_count": st.column_config.NumberColumn("Indicators"),
}
LIST_COLS = ["supplier_id", "supplier_name", "contact", "purchase_orders", "invoice_value", "payments_total", "transactions",
             "alerts_total", "alerts_active", "avg_txn_value", "latest_txn_date", "risk_category", "indicator_count"]


def contact_text(r, privileged: bool) -> str:
    email = r.contact_email if privileged else S.mask_email(r.contact_email)
    phone = r.contact_phone if privileged else S.mask_phone(r.contact_phone)
    return " · ".join(x for x in (r.contact_person, email, phone) if isinstance(x, str) and x) or "–"


def display_frame(t: pd.DataFrame, privileged: bool) -> pd.DataFrame:
    d = t.copy()
    d["contact"] = [contact_text(r, privileged) for r in t.itertuples()]
    return d


def render_suppliers_tab(ctx: dict) -> None:
    t, privileged = ctx["table"], ctx["privileged"]
    if t.empty:
        st.info("No suppliers match the current filters.")
        return
    if not ctx["detected"]:
        st.info("Detection has not been saved yet: alert-based indicators are **not evaluated** and risk categories show as Unscored. "
                "Run detection under Fraud Alerts → Detection Engine.")
    kpi_row([
        {"label": "Suppliers shown", "value": f"{len(t):,}", "accent": COLORS["navy"]},
        {"label": "Total invoice value", "value": S.money(t["invoice_value"].sum()), "accent": COLORS["blue"]},
        {"label": "High-risk indicators", "value": f"{(t['risk_category'] == 'High').sum():,}", "subtext": "suppliers", "accent": RISK_COLORS["High"]},
        {"label": "With active alerts", "value": f"{(t['alerts_active'] > 0).sum():,}", "subtext": "suppliers", "accent": RISK_COLORS["Medium"]},
    ])
    st.caption(S.DISCLAIMER + " Counts reflect the selected date range.")
    n_po = S.unattributed_po_count()
    if n_po:
        st.caption(f"Data note: {n_po:,} purchase order(s) have neither an invoice nor a supplier_id, so they cannot be assigned to a supplier and are not counted above. Add the optional supplier_id column to the Purchase Orders upload to include them.")
    d = display_frame(t, privileged)
    show_table(d[LIST_COLS], LIST_CONFIG, ["risk_category"], height=420, key="sup_table")
    st.download_button("⬇️  Download supplier overview (CSV)", to_csv_bytes(d[LIST_COLS]), "suppliers.csv", "text/csv", key="sup_dl")
    if not privileged:
        st.caption("Contact details are masked. Full contact information is restricted to administrators and reviewers.")

    section_title("Supplier details")
    labels = {r.supplier_id: f"{r.supplier_name} ({r.supplier_id})" for r in t.itertuples()}
    if st.session_state.get("sup_detail") not in labels:
        st.session_state.pop("sup_detail", None)
    sid = st.selectbox("Choose a supplier", list(labels), format_func=labels.get, key="sup_detail")
    _detail(ctx, t[t["supplier_id"] == sid].iloc[0])


def _detail(ctx: dict, r: pd.Series) -> None:
    frames, privileged, cfg = ctx["frames"], ctx["privileged"], ctx["cfg"]
    sid = r["supplier_id"]
    kpi_row([
        {"label": "Purchase orders", "value": f"{r['purchase_orders']:,}", "subtext": f"{r['invoices']} invoices", "accent": COLORS["navy"]},
        {"label": "Invoice value", "value": S.money(r["invoice_value"]), "accent": COLORS["blue"]},
        {"label": "Payments completed", "value": S.money(r["payments_total"]), "subtext": f"{r['payments_count']} payments", "accent": RISK_COLORS["Low"]},
        {"label": "Active alerts", "value": f"{r['alerts_active']:,}", "subtext": f"{r['alerts_total']} in total", "accent": RISK_COLORS["Medium"]},
        {"label": "Indicator score", "value": f"{r['supplier_score']:.0f} / 100", "subtext": f"{r['risk_category']} · {r['indicator_count']} indicator(s)",
         "accent": RISK_COLORS.get(r["risk_category"], COLORS["navy"])},
    ])
    st.write("")
    sup = frames["suppliers"].set_index("supplier_id").loc[sid]
    c1, c2 = st.columns(2)
    with c1:
        detail_card("Supplier", {
            "Supplier ID": sid, "Name": r["supplier_name"], "Contact person": sup["contact_person"],
            "E-mail": sup["contact_email"] if privileged else S.mask_email(sup["contact_email"]),
            "Phone": sup["contact_phone"] if privileged else S.mask_phone(sup["contact_phone"]),
            "Average transaction": S.money(r["avg_txn_value"]),
            "Latest transaction": f"{r['latest_txn_date']:%d %b %Y}" if pd.notna(r["latest_txn_date"]) else "–",
        })
    with c2:
        detail_card("Restricted details" if not privileged else "Address and bank (restricted)", {
            "Address": sup["address"] if privileged else "Restricted to administrators and reviewers",
            "Bank": sup["bank_name"] if privileged else "Restricted",
            "Account": S.mask_tail(sup["bank_account_number"]) if privileged else "Restricted",
            "Registration number": sup["registration_number"] if privileged else "Restricted",
        })

    section_title("Risk indicators", S.DISCLAIMER)
    shown = False
    for code, label in S.INDICATORS.items():
        v = r["indicator_details"][code]
        if v["status"] == "yes":
            st.warning(f"**{label}**: {v['detail']}")
            shown = True
    if not shown:
        st.success("No supplier-level indicator is currently triggered.")
    with st.expander("All indicators and why they were or were not triggered"):
        rows = [{"Indicator": S.INDICATORS[c], "Result": v["status"].capitalize(), "Detail": v["detail"]} for c, v in r["indicator_details"].items()]
        show_table(pd.DataFrame(rows), {"Detail": st.column_config.TextColumn("Detail", width="large")}, [], height=300, key="sup_ind_table")
        st.caption(f"Score = {cfg.sup_points_per_indicator} points per triggered indicator (max 100). Initial demonstration values; they require real-world validation.")

    rel = for_supplier(ctx["groups"], sid)
    if len(rel):
        section_title("Possible connections to other suppliers", "Indicators that require human verification")
        show_table(rel[["group_id", "type", "strength", "supplier_names"]].assign(supplier_names=rel["supplier_names"].map(", ".join)),
                   {"supplier_names": st.column_config.TextColumn("Suppliers sharing it", width="large")}, ["strength"],
                   height=min(80 + 36 * len(rel), 260), key="sup_rel_table")

    section_title("Recent invoices")
    inv = S.supplier_invoices(frames, sid)
    show_table(inv, {"invoice_date": st.column_config.DateColumn("Invoice Date", format="YYYY-MM-DD"),
                     "amount": st.column_config.NumberColumn("Amount", format=f"{CURRENCY}%.2f")}, [], height=min(80 + 36 * len(inv), 360),
               key="sup_inv_table", empty_message="No invoices.")
    prods = S.supplier_products(frames, sid)
    with st.expander("Products purchased"):
        show_table(prods, {"avg_unit_price": st.column_config.NumberColumn("Avg Unit Price", format=f"{CURRENCY}%.2f"),
                           "last_purchase": st.column_config.DateColumn("Last PO", format="YYYY-MM-DD")}, [], height=min(80 + 36 * len(prods), 300),
                   key="sup_prod_table", empty_message="No products.")
    with st.container(border=True):
        st.markdown("**Transaction value by month**")
        st.plotly_chart(supplier_monthly_chart(S.monthly_activity(frames, [sid])), width="stretch", key="sup_monthly",
                        config={"displayModeBar": False})
    alerts = get_alert_frame()
    alerts = alerts[alerts["supplier_id"] == sid]
    if len(alerts):
        with st.expander(f"{len(alerts)} alert(s) for this supplier"):
            show_table(alerts[["alert_id", "invoice_number", "alert_type", "risk_category", "status"]],
                       {}, ["risk_category", "status"], height=min(80 + 36 * len(alerts), 320), key="sup_alert_table")

    section_title("Open in other pages")
    b1, b2, b3 = st.columns(3)
    b1.button("🧾 Invoice History", key="sup_go_inv", width="stretch", on_click=goto, args=("invoice_history",),
              kwargs={"ih_sup": r["supplier_name"]})
    if len(prods):
        top = prods["product"].iloc[0]
        b2.button(f"📦 Product History: {top[:22]}", key="sup_go_prod", width="stretch", on_click=goto, args=("product_history",),
                  kwargs={"ph_q": top})
    if len(alerts):
        b3.button("🚨 Fraud Alerts", key="sup_go_alerts", width="stretch", on_click=goto, args=("fraud_alerts",),
                  kwargs={"fa_supplier": [r["supplier_name"]]})
