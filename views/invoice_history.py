"""Invoice History (protected). Reads ONLY records stored in the database."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from auth import require_login
from components.charts import invoice_amounts_chart
from components.filters import date_range_filter, filter_by_date
from components.header import db_banner, page_header, section_title
from components.kpi import detail_card, kpi_row
from components.tables import COLUMN_CONFIG, show_table
from config.settings import COLORS, CURRENCY, RISK_COLORS
from services.export import to_csv_bytes
from services.history import (
    duplicate_groups,
    compare_invoices,
    get_invoice_payments,
    get_invoices,
    get_supplier,
    invoice_observations,
    normalise_number,
)

STATUSES = ["Paid", "Partially Paid", "Overpaid", "Pending", "Unpaid"]
LIST_COLUMNS = ["invoice_id", "invoice_number", "supplier_name", "po_id", "invoice_date", "amount",
                "payment_status", "paid_amount", "balance", "duplicate"]
CONFIG = {**COLUMN_CONFIG,
          "invoice_number": st.column_config.TextColumn("Invoice Number"),
          "supplier_name": st.column_config.TextColumn("Supplier"),
          "amount": st.column_config.NumberColumn("Invoice Amount", format=f"{CURRENCY}%.2f")}


def money(v: float) -> str:
    return f"{CURRENCY}{v:,.2f}"


def _label(r) -> str:
    return f"{r.invoice_id} · {r.invoice_number} · {r.supplier_name} · {money(r.amount)}"


@require_login
def render_invoice_history() -> None:
    page_header("Invoice History", "Search, review and compare supplier invoices")
    inv = get_invoices()
    if inv.empty:
        st.info("No invoices are stored in the database yet. Import Suppliers, Purchase Orders and Invoices "
                "on the **Data Upload** page, then come back.")
        return
    db_banner()

    # ------------------------------------------------------------------ filters
    c1, c2, c3 = st.columns(3)
    with c1:
        num_q = st.text_input("Invoice number", placeholder="Search by invoice number…", key="ih_num").strip()
    with c2:
        sup_q = st.text_input("Supplier name", placeholder="Search by supplier name…", key="ih_sup").strip()
    with c3:
        start, end = date_range_filter(inv, key="ih", label="Invoice date")
    c4, c5 = st.columns([2, 1])
    with c4:
        statuses = st.multiselect("Payment status", STATUSES, default=STATUSES, key="ih_status")
    with c5:
        st.write("")
        st.write("")
        dup_only = st.checkbox("Only invoices with duplicate numbers", key="ih_dup_only")

    view = filter_by_date(inv, start, end)
    view = view[view["payment_status"].isin(statuses)]
    if num_q:
        key = normalise_number(pd.Series([num_q])).iloc[0]
        m = view["invoice_number"].str.casefold().str.contains(num_q.casefold(), regex=False)
        if key:
            m |= view["number_key"].str.contains(key, regex=False)
        view = view[m]
    if sup_q:
        view = view[view["supplier_name"].str.casefold().str.contains(sup_q.casefold(), regex=False)]
    if dup_only:
        view = view[view["duplicate"] != ""]

    kpi_row([
        {"label": "Invoices shown", "value": f"{len(view):,}", "subtext": f"of {len(inv):,} in the database",
         "accent": COLORS["navy"]},
        {"label": "Total amount", "value": money(view["amount"].sum()), "accent": COLORS["blue"]},
        {"label": "Outstanding balance", "value": money(view.loc[view["balance"] > 0, "balance"].sum()),
         "subtext": "unpaid part of the invoices shown", "accent": RISK_COLORS["Medium"]},
        {"label": "Duplicate numbers", "value": f"{(view['duplicate'] != '').sum():,}",
         "subtext": "invoices sharing a number", "accent": RISK_COLORS["High"]},
    ])
    st.write("")

    t_list, t_detail, t_cmp, t_dup = st.tabs(["📋  Invoices", "🔍  Invoice Details",
                                              "⚖️  Compare Supplier Invoices", "♻️  Duplicate Numbers"])
    with t_list:
        _list_tab(view)
    with t_detail:
        _detail_tab(view, inv)
    with t_cmp:
        _compare_tab(inv)
    with t_dup:
        _duplicates_tab(inv)


# ---------------------------------------------------------------------------- tabs
def _list_tab(view: pd.DataFrame) -> None:
    st.caption(f"{len(view):,} invoice(s), newest first. Use the Invoice Details tab to open one.")
    show_table(view[LIST_COLUMNS], CONFIG, ["payment_status", "duplicate"], height=480, key="ih_table",
               empty_message="No invoices match the current filters.")
    if not view.empty:
        st.download_button("⬇️  Download these invoices (CSV)", to_csv_bytes(view[LIST_COLUMNS]),
                           "invoices.csv", "text/csv", key="ih_dl")


def _detail_tab(view: pd.DataFrame, inv: pd.DataFrame) -> None:
    if view.empty:
        st.info("No invoices match the current filters.")
        return
    labels = {r.invoice_id: _label(r) for r in view.itertuples()}
    sel = st.selectbox("Choose an invoice", list(labels), format_func=labels.get, key="ih_detail_sel")
    r = inv[inv["invoice_id"] == sel].iloc[0]

    kpi_row([
        {"label": "Invoice amount", "value": money(r["amount"]), "accent": COLORS["navy"]},
        {"label": "Paid", "value": money(r["paid_amount"]),
         "subtext": f"{int(r['payment_count'])} payment record(s)", "accent": RISK_COLORS["Low"]},
        {"label": "Balance", "value": money(r["balance"]), "accent": RISK_COLORS["Medium"]},
        {"label": "Payment status", "value": r["payment_status"],
         "subtext": f"pending {money(r['pending_amount'])}" if r["pending_amount"] else "", "accent": COLORS["blue"]},
    ])
    st.write("")

    left, right = st.columns(2)
    with left:
        detail_card("Invoice", {
            "Invoice ID": r["invoice_id"], "Invoice number": r["invoice_number"],
            "Invoice date": f"{r['invoice_date']:%d %b %Y}", "Amount": money(r["amount"]),
            "Supplier": f"{r['supplier_name']} ({r['supplier_id']})", "PO ID": r["po_id"],
            "Duplicate number": r["duplicate"] or "No",
        })
    with right:
        detail_card("Purchase order", {
            "PO ID": r["po_id"], "Product": r["product"], "Product ID": r["product_id"],
            "Quantity": f"{r['po_quantity']:g}", "Unit price": money(r["po_unit_price"]),
            "PO value": money(r["po_value"]), "Approved": f"{r['po_approval_date']:%d %b %Y}",
            "Department": r["department"],
            "Invoice vs PO value": f"{r['vs_po_pct']:+.1f}%",
            "Days from PO approval to invoice": f"{int(r['days_after_po'])}",
        })

    section_title("Observations", "Factual checks on this invoice, not a fraud score")
    obs = invoice_observations(r, inv)
    if not obs:
        st.success("Nothing unusual found: unique number, dated after its PO, amount matches the PO value, "
                   "and no overpayment.")
    for level, text in obs:
        (st.warning if level == "warning" else st.info)(text)

    section_title("Payments")
    pay = get_invoice_payments(sel)
    show_table(pay, {"payment_id": st.column_config.TextColumn("Payment ID"),
                     "payment_date": st.column_config.DateColumn("Payment Date", format="YYYY-MM-DD"),
                     "amount": st.column_config.NumberColumn("Amount", format=f"{CURRENCY}%.2f"),
                     "payment_status": st.column_config.TextColumn("Status")},
               ["payment_status"], height=min(80 + 36 * len(pay), 300), key="ih_pay_table",
               empty_message="No payments recorded for this invoice.")

    sup = get_supplier(r["supplier_id"])
    with st.expander("Supplier details", expanded=False):
        detail_card("Supplier", {
            "Supplier ID": sup.get("supplier_id"), "Name": sup.get("supplier_name"),
            "Registration": sup.get("registration_number"), "Address": sup.get("address"),
            "Bank": sup.get("bank_name"), "Account (masked)": sup.get("bank_account_number"),
            "Contact": sup.get("contact_person"), "E-mail": sup.get("contact_email"),
            "Phone": sup.get("contact_phone"),
        })


def _compare_tab(inv: pd.DataFrame) -> None:
    counts = inv.groupby(["supplier_id", "supplier_name"]).size().reset_index(name="n")
    counts = counts.sort_values(["n", "supplier_name"], ascending=[False, True])
    labels = {r.supplier_id: f"{r.supplier_name} ({r.supplier_id}) · {r.n} invoice(s)" for r in counts.itertuples()}
    sid = st.selectbox("Supplier", list(labels), format_func=labels.get, key="ih_cmp_sup")
    sup_inv = inv[inv["supplier_id"] == sid].sort_values("invoice_date", ascending=False)

    kpi_row([
        {"label": "Invoices", "value": f"{len(sup_inv):,}", "accent": COLORS["navy"]},
        {"label": "Total", "value": money(sup_inv["amount"].sum()), "accent": COLORS["blue"]},
        {"label": "Average", "value": money(sup_inv["amount"].mean()), "accent": COLORS["blue"]},
        {"label": "Range", "value": f"{money(sup_inv['amount'].min())} – {money(sup_inv['amount'].max())}",
         "accent": COLORS["blue"]},
    ])
    st.write("")
    if len(sup_inv) < 2:
        st.info("This supplier has only one invoice, so there is nothing to compare yet.")
        return

    opts = {r.invoice_id: f"{r.invoice_number} · {r.invoice_date:%d %b %Y} · {money(r.amount)}"
            for r in sup_inv.itertuples()}
    picked = st.multiselect("Invoices to compare (2 or more)", list(opts), format_func=opts.get,
                            default=list(opts)[:3], key=f"ih_cmp_inv_{sid}")
    with st.container(border=True):
        st.markdown("**All invoices from this supplier** (selected ones highlighted)")
        st.plotly_chart(invoice_amounts_chart(sup_inv, picked), width="stretch", key="ih_cmp_chart",
                        config={"displayModeBar": False})
    if len(picked) < 2:
        st.info("Select at least two invoices to compare them side by side.")
        return
    section_title("Side-by-side comparison", "Percentages compare with this supplier's average invoice")
    table = compare_invoices(sup_inv, picked)
    st.dataframe(table, width="stretch", height=min(60 + 36 * len(table), 520), key="ih_cmp_table")


def _duplicates_tab(inv: pd.DataFrame) -> None:
    groups = duplicate_groups(inv)
    st.caption("Invoice numbers are compared ignoring case, spaces and punctuation, so EX-0101 and ex0101 count as the "
               "same number. **Same supplier** = possible duplicate billing. **Different suppliers** = one number used by "
               "several suppliers, which can be legitimate but is worth a look.")
    if groups.empty:
        st.success(f"No duplicate invoice numbers found in {len(inv):,} invoice(s).")
        return
    kpi_row([
        {"label": "Duplicate groups", "value": f"{len(groups):,}", "accent": COLORS["navy"]},
        {"label": "Same supplier", "value": f"{(groups['Type'] == 'Same supplier').sum():,}",
         "accent": RISK_COLORS["High"]},
        {"label": "Different suppliers", "value": f"{(groups['Type'] == 'Different suppliers').sum():,}",
         "accent": RISK_COLORS["Medium"]},
        {"label": "Invoices involved", "value": f"{groups['Invoices'].sum():,}", "accent": COLORS["blue"]},
    ])
    st.write("")
    show_table(groups.drop(columns="number_key"),
               {"Total amount": st.column_config.NumberColumn("Total amount", format=f"{CURRENCY}%.2f"),
                "First date": st.column_config.DateColumn("First date", format="YYYY-MM-DD"),
                "Last date": st.column_config.DateColumn("Last date", format="YYYY-MM-DD")},
               ["Type"], height=min(80 + 36 * len(groups), 320), key="ih_dup_table")

    labels = {r.number_key: f"{r._3} · {r.Type} · {r.Invoices} invoices" for r in groups.itertuples()}
    key = st.selectbox("Show the invoices in a group", list(labels), format_func=labels.get, key="ih_dup_sel")
    members = inv[inv["number_key"] == key]
    show_table(members[LIST_COLUMNS], CONFIG, ["payment_status", "duplicate"],
               height=min(80 + 36 * len(members), 320), key="ih_dup_members")
