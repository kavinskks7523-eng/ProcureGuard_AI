"""Reusable table renderers."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from config.settings import CURRENCY

_TINT = {
    "High": "background-color:#FDE8E8;color:#9B1C1C;font-weight:600",
    "Medium": "background-color:#FFF4DC;color:#8A5A00;font-weight:600",
    "Low": "background-color:#E3F6EC;color:#1B6B47;font-weight:600",
    "Flagged": "background-color:#FDE8E8;color:#9B1C1C",
    "Rejected": "background-color:#FDE8E8;color:#9B1C1C",
    "Under Review": "background-color:#FFF4DC;color:#8A5A00",
    "Investigating": "background-color:#FFF4DC;color:#8A5A00",
    "Open": "background-color:#E8F0FE;color:#1F4FA8",
    "Approved": "background-color:#E3F6EC;color:#1B6B47",
    "Paid": "background-color:#E3F6EC;color:#1B6B47",
    "Partially Paid": "background-color:#FFF4DC;color:#8A5A00",
    "Unpaid": "background-color:#E8F0FE;color:#1F4FA8",
    "Unscored": "background-color:#EEF1F6;color:#5B6B82;font-weight:600",
    "Overpaid": "background-color:#FDE8E8;color:#9B1C1C;font-weight:600",
    "Pending": "background-color:#FFF4DC;color:#8A5A00",
    "Same supplier": "background-color:#FDE8E8;color:#9B1C1C;font-weight:600",
    "Different suppliers": "background-color:#FFF4DC;color:#8A5A00;font-weight:600",
    "Unusual": "background-color:#FDE8E8;color:#9B1C1C;font-weight:600",
    "Notable": "background-color:#FFF4DC;color:#8A5A00;font-weight:600",
    "Normal": "background-color:#E3F6EC;color:#1B6B47",
    "First purchase": "background-color:#EEF1F6;color:#5B6B82",
    "Unusual ↑": "background-color:#FDE8E8;color:#9B1C1C;font-weight:600",
    "Unusual ↓": "background-color:#FDE8E8;color:#9B1C1C;font-weight:600",
    "Notable ↑": "background-color:#FFF4DC;color:#8A5A00;font-weight:600",
    "Notable ↓": "background-color:#FFF4DC;color:#8A5A00;font-weight:600",
    "Resolved": "background-color:#E3F6EC;color:#1B6B47",
    "False Positive": "background-color:#EEF1F6;color:#5B6B82",
    "Closed": "background-color:#EEF1F6;color:#5B6B82",
}

COLUMN_CONFIG = {
    "transaction_id": st.column_config.TextColumn("Transaction ID", width="small"),
    "alert_id": st.column_config.TextColumn("Alert ID", width="small"),
    "date": st.column_config.DateColumn("Date", format="YYYY-MM-DD"),
    "supplier_name": st.column_config.TextColumn("Supplier Name"),
    "invoice_number": st.column_config.TextColumn("Invoice Number"),
    "product": st.column_config.TextColumn("Product"),
    "category": st.column_config.TextColumn("Category"),
    "department": st.column_config.TextColumn("Department"),
    "quantity": st.column_config.NumberColumn("Qty", format="%g"),
    "unit_price": st.column_config.NumberColumn("Unit Price", format=f"{CURRENCY}%.2f", width="small"),
    "amount": st.column_config.NumberColumn("Amount", format=f"{CURRENCY}%.2f", width="small"),
    "risk_score": st.column_config.ProgressColumn("Risk Score", min_value=0, max_value=100, format="%.0f", width="small"),
    "risk_category": st.column_config.TextColumn("Risk Category", width="small"),
    "severity": st.column_config.TextColumn("Severity"),
    "alert_type": st.column_config.TextColumn("Alert Type"),
    "status": st.column_config.TextColumn("Status", width="small"),
    "po_id": st.column_config.TextColumn("PO ID", width="small"),
    "invoice_id": st.column_config.TextColumn("Invoice ID", width="small"),
    "invoice_date": st.column_config.DateColumn("Invoice Date", format="YYYY-MM-DD"),
    "payment_status": st.column_config.TextColumn("Payment Status", width="small"),
    "paid_amount": st.column_config.NumberColumn("Paid", format=f"{CURRENCY}%.2f"),
    "balance": st.column_config.NumberColumn("Balance", format=f"{CURRENCY}%.2f"),
    "duplicate": st.column_config.TextColumn("Duplicate Number"),
}


def _tint(v):
    return _TINT.get(v, "")


def data_table(df: pd.DataFrame, columns: list[str], height: int = 420, key: str | None = None) -> None:
    """Render a styled, sortable table with the shared column formatting."""
    if df.empty:
        st.info("No records match the current filters.")
        return
    view = df[columns].reset_index(drop=True)
    tint_cols = [c for c in ("risk_category", "severity", "status", "payment_status", "duplicate") if c in columns]
    styled = view.style.map(_tint, subset=tint_cols) if tint_cols else view.style
    st.dataframe(
        styled, hide_index=True, width="stretch", height=height, key=key,
        column_config={c: COLUMN_CONFIG[c] for c in columns if c in COLUMN_CONFIG},
    )


TRANSACTION_COLUMNS = ["transaction_id", "supplier_name", "invoice_number", "amount",
                       "risk_score", "risk_category", "status"]
ALERT_COLUMNS = ["alert_id", "date", "transaction_id", "supplier_name", "amount",
                 "severity", "alert_type", "status"]


def show_table(df: pd.DataFrame, column_config: dict | None = None, tint_cols: list[str] | None = None,
               height: int = 360, key: str | None = None, empty_message: str = "No records.") -> None:
    """General styled table (any columns). tint_cols get the status colouring."""
    if df.empty:
        st.info(empty_message)
        return
    view = df.reset_index(drop=True)
    tint = [c for c in (tint_cols or []) if c in view.columns]
    styled = view.style.map(_tint, subset=tint) if tint else view.style
    st.dataframe(styled, hide_index=True, width="stretch", height=height, key=key, column_config=column_config or {})
