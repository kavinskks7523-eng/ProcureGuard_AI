"""Single entry point the dashboard uses to get data.

Real imported records are used as soon as the database holds at least one
transaction; otherwise the Phase 2 demonstration data is shown. Returned
DataFrames always have the same columns as the Phase 2 mock data, so no page
needed a different shape.
"""
from __future__ import annotations

import sqlite3

import pandas as pd
import streamlit as st

from database.db import get_connection, init_db
from services import sample_data

TX_COLUMNS = ["transaction_id", "date", "supplier_id", "supplier_name", "invoice_number", "product",
              "category", "quantity", "unit_price", "amount", "department", "risk_score",
              "risk_category", "status"]
ALERT_COLUMNS = ["alert_id", "date", "transaction_id", "supplier_name", "invoice_number", "amount",
                 "risk_score", "severity", "alert_type", "status"]


def _version() -> tuple[int, int, int]:
    """Cheap fingerprint of the DB so cached frames refresh after imports/alert changes."""
    try:
        init_db()
        with get_connection() as conn:
            t = conn.execute("SELECT COUNT(*), COALESCE(MAX(rowid), 0) + CAST(COALESCE(SUM(risk_score), 0) * 100 AS INTEGER) FROM transactions").fetchone()
            a = conn.execute("SELECT COUNT(*) + (SELECT COUNT(*) FROM alert_review_history) * 1000003 FROM fraud_alerts").fetchone()
            b = conn.execute("SELECT COALESCE(MAX(import_id), 0) FROM import_batches").fetchone()
        return (t[0], t[1] + b[0], a[0])
    except sqlite3.Error:
        return (0, 0, 0)


def has_real_data() -> bool:
    return _version()[0] > 0


def is_demo() -> bool:
    """True when demo data is shown: no imported transactions yet, or the user switched to demo."""
    return _version()[0] == 0 or bool(st.session_state.get("use_demo"))


@st.cache_data(show_spinner=False)
def _db_transactions(_v: tuple) -> pd.DataFrame:
    with get_connection() as conn:
        df = pd.read_sql_query(
            """
            SELECT t.transaction_id, t.txn_date AS date, t.supplier_id, s.supplier_name,
                   i.invoice_number, t.product, t.category, t.quantity, t.unit_price, t.amount,
                   t.department, t.risk_score, t.risk_category, t.status
            FROM transactions t
            JOIN suppliers s ON s.supplier_id = t.supplier_id
            JOIN invoices  i ON i.invoice_id  = t.invoice_id
            ORDER BY t.txn_date DESC, t.transaction_id DESC
            """, conn)
    df["date"] = pd.to_datetime(df["date"])
    df["risk_category"] = df["risk_category"].fillna("Unscored")
    return df[TX_COLUMNS]


@st.cache_data(show_spinner=False)
def _db_alerts(_v: tuple) -> pd.DataFrame:
    with get_connection() as conn:
        df = pd.read_sql_query(
            """
            SELECT a.alert_id, date(a.created_at) AS date, a.transaction_id, s.supplier_name,
                   i.invoice_number, t.amount, t.risk_score, a.severity, a.alert_type, a.status
            FROM fraud_alerts a
            JOIN transactions t ON t.transaction_id = a.transaction_id
            JOIN suppliers s ON s.supplier_id = t.supplier_id
            JOIN invoices  i ON i.invoice_id = t.invoice_id
            ORDER BY a.created_at DESC
            """, conn)
    df["date"] = pd.to_datetime(df["date"])
    return df[ALERT_COLUMNS]


def get_transactions() -> pd.DataFrame:
    return sample_data.load_transactions() if is_demo() else _db_transactions(_version())


def get_alerts() -> pd.DataFrame:
    return sample_data.load_alerts() if is_demo() else _db_alerts(_version())
