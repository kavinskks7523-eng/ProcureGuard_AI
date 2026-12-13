"""Unified alert table for the Fraud Alerts page and the dashboard.

Database mode: one row per stored alert (alert_id is unique, so nothing is counted twice) joined to its transaction's
risk score and category. Demo mode: the Phase 2 demonstration alerts mapped to the same columns.
"""
from __future__ import annotations

import json

import pandas as pd
import streamlit as st

from database.db import get_connection
from fraud.explain import alert_reason
from services import data_provider as dp

ALERT_FRAME_COLUMNS = ["alert_id", "date", "txn_date", "created_at", "transaction_id", "invoice_number", "supplier_id", "supplier_name",
                       "amount", "risk_score", "risk_category", "alert_type", "source", "severity", "indicators", "reason",
                       "status", "reviewed_by", "reviewed_at"]
DEMO_STATUS = {"Investigating": "Under Review", "Dismissed": "False Positive"}


@st.cache_data(show_spinner=False)
def _db_frame(_v: tuple) -> pd.DataFrame:
    with get_connection() as conn:
        df = pd.read_sql_query(
            """
            SELECT a.alert_id, a.created_at, t.txn_date, a.transaction_id, i.invoice_number, t.supplier_id, s.supplier_name, t.amount,
                   COALESCE(r.risk_score, t.risk_score) AS risk_score,
                   COALESCE(r.risk_category, t.risk_category) AS risk_category,
                   a.alert_type, a.source, a.severity, a.rule_code, a.evidence, a.status, a.reviewed_by, a.reviewed_at,
                   (SELECT group_concat(DISTINCT x.alert_type) FROM fraud_alerts x WHERE x.transaction_id = a.transaction_id) AS indicators
            FROM fraud_alerts a
            JOIN transactions t ON t.transaction_id = a.transaction_id
            JOIN suppliers s ON s.supplier_id = t.supplier_id
            JOIN invoices i ON i.invoice_id = t.invoice_id
            LEFT JOIN transaction_risk r ON r.transaction_id = a.transaction_id
            ORDER BY a.created_at DESC, a.alert_id
            """, conn)
    df["date"] = pd.to_datetime(df["created_at"]).dt.normalize()
    df["txn_date"] = pd.to_datetime(df["txn_date"])
    df["risk_category"] = df["risk_category"].fillna("Unscored")
    df["indicators"] = df["indicators"].fillna("").str.replace(",", ", ")
    df["reason"] = [alert_reason(c, e) for c, e in zip(df["rule_code"], df["evidence"])]
    return df[ALERT_FRAME_COLUMNS].drop_duplicates("alert_id").reset_index(drop=True)


def _demo_frame() -> pd.DataFrame:
    a = dp.get_alerts().copy()
    a["created_at"] = a["date"].astype(str)
    a["txn_date"] = a["date"]
    a["supplier_id"] = ""
    a["risk_category"] = a["severity"]
    a["source"] = "demo"
    a["indicators"] = a["alert_type"]
    a["reason"] = ""
    a["status"] = a["status"].replace(DEMO_STATUS)
    a["reviewed_by"] = None
    a["reviewed_at"] = None
    return a[ALERT_FRAME_COLUMNS].reset_index(drop=True)


def get_alert_frame() -> pd.DataFrame:
    return _demo_frame() if dp.is_demo() else _db_frame(dp._version())


def summary(df: pd.DataFrame) -> dict:
    """Counts with every alert counted once (by its unique alert_id) in exactly one risk category."""
    u = df.drop_duplicates("alert_id")
    cats = u["risk_category"].value_counts()
    return {"total": int(len(u)), "High": int(cats.get("High", 0)), "Medium": int(cats.get("Medium", 0)),
            "Low": int(cats.get("Low", 0)), "Unscored": int(cats.get("Unscored", 0)),
            "pending": int(u["status"].isin(["Open", "Under Review"]).sum()),
            "suspicious_transactions": int(u["transaction_id"].nunique())}


def recent_suspicious(df: pd.DataFrame, n: int = 8) -> pd.DataFrame:
    """One row per transaction (not per alert) with its latest alert date, so a transaction is never listed twice."""
    if df.empty:
        return df
    g = (df.sort_values("created_at", ascending=False)
         .groupby("transaction_id", as_index=False, sort=False)
         .agg(date=("date", "max"), invoice_number=("invoice_number", "first"), supplier_name=("supplier_name", "first"),
              amount=("amount", "first"), risk_score=("risk_score", "first"), risk_category=("risk_category", "first"),
              alerts=("alert_id", "nunique"), indicators=("indicators", "first")))
    return g.sort_values(["date", "risk_score"], ascending=[False, False]).head(n).reset_index(drop=True)


def transaction_risk(transaction_id: str) -> dict | None:
    with get_connection() as conn:
        r = conn.execute("SELECT risk_score, risk_category, breakdown, explanation, scored_at FROM transaction_risk WHERE transaction_id=?",
                         (transaction_id,)).fetchone()
    if r is None:
        return None
    return {"risk_score": r[0], "risk_category": r[1], "breakdown": json.loads(r[2]), "explanation": r[3], "scored_at": r[4]}


def alert_row(alert_id: str) -> dict | None:
    with get_connection() as conn:
        conn.row_factory = __import__("sqlite3").Row
        r = conn.execute("SELECT * FROM fraud_alerts WHERE alert_id=?", (alert_id,)).fetchone()
    return dict(r) if r else None
