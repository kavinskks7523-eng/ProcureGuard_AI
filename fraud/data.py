"""Load validated records from the database into plain DataFrames (no Streamlit dependency).

Only data that already passed Phase 3 validation is used. Nothing is invented or filled in here: missing
values stay missing, and each rule / feature decides explicitly how to treat them.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass

import numpy as np
import pandas as pd

from database.db import get_connection


def norm_text_key(s: pd.Series) -> pd.Series:
    """casefold + alphanumerics only: 'EX-2026-0101' and 'ex2026 0101' share a key."""
    return s.fillna("").astype(str).str.casefold().str.replace(r"[^0-9a-z]", "", regex=True)


def norm_phone(s: pd.Series) -> pd.Series:
    d = s.fillna("").astype(str).str.replace(r"\D", "", regex=True)
    return d.where(d.str.len() >= 6, "")          # too short to be an identifying number


def norm_email(s: pd.Series) -> pd.Series:
    e = s.fillna("").astype(str).str.strip().str.casefold()
    return e.where(e.str.contains("@"), "")


@dataclass
class Bundle:
    suppliers: pd.DataFrame
    pos: pd.DataFrame            # purchase orders + product_key
    invoices: pd.DataFrame       # invoice + supplier name + PO columns + transaction_id + number_key
    payments: pd.DataFrame       # payments joined to invoice/supplier/transaction

    @property
    def n_transactions(self) -> int:
        return int(self.invoices["transaction_id"].notna().sum())


def _dates(df: pd.DataFrame, cols: list[str]) -> None:
    for c in cols:
        df[c] = pd.to_datetime(df[c], errors="coerce")


def load_bundle(conn: sqlite3.Connection | None = None) -> Bundle:
    def read(c):
        suppliers = pd.read_sql_query("SELECT * FROM suppliers", c)
        pos = pd.read_sql_query("SELECT * FROM purchase_orders", c)
        inv = pd.read_sql_query(
            """SELECT i.invoice_id, i.invoice_number, i.supplier_id, s.supplier_name, i.invoice_date, i.amount,
                      i.po_id, p.product, p.product_id, p.category, p.quantity, p.unit_price, p.department,
                      p.approval_date, t.transaction_id
               FROM invoices i
               JOIN suppliers s ON s.supplier_id = i.supplier_id
               JOIN purchase_orders p ON p.po_id = i.po_id
               LEFT JOIN transactions t ON t.invoice_id = i.invoice_id""", c)
        pay = pd.read_sql_query(
            """SELECT y.payment_id, y.invoice_id, y.payment_date, y.amount, y.payment_status,
                      i.supplier_id, s.supplier_name, i.invoice_date, i.amount AS invoice_amount, t.transaction_id
               FROM payments y
               JOIN invoices i ON i.invoice_id = y.invoice_id
               JOIN suppliers s ON s.supplier_id = i.supplier_id
               LEFT JOIN transactions t ON t.invoice_id = i.invoice_id""", c)
        return suppliers, pos, inv, pay

    if conn is None:
        with get_connection() as c:
            suppliers, pos, inv, pay = read(c)
    else:
        suppliers, pos, inv, pay = read(conn)

    _dates(pos, ["approval_date"]); _dates(inv, ["invoice_date", "approval_date"]); _dates(pay, ["payment_date", "invoice_date"])
    for df in (pos, inv):
        pid = df["product_id"].fillna("").astype(str).str.strip()
        df["product_key"] = np.where(pid != "", pid, "name:" + norm_text_key(df["product"]))
    inv["number_key"] = norm_text_key(inv["invoice_number"])
    pay["completed"] = pay["payment_status"].astype(str).str.casefold().eq("completed")
    return Bundle(suppliers, pos, inv, pay)
