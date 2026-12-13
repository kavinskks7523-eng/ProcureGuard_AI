"""Invoice and product history, built ONLY from records stored in the database.

Layout: SQL readers (cached, refreshed automatically when the data changes) feed
pure pandas functions (`enrich_invoices`, `duplicate_groups`, `analyze_prices`, ...)
that contain all the logic and can be unit-tested without a database.
"""
from __future__ import annotations


import numpy as np
import pandas as pd
import streamlit as st

from config.settings import INVOICE_PO_DIFF_PCT, PRICE_UNUSUAL_PCT
from database.db import get_connection, init_db
from services.repository import mask_account

# =========================================================================== versioning
def db_version() -> tuple:
    """Cheap fingerprint: row counts + latest audit-log id (every import/update/undo writes one)."""
    try:
        init_db()
        with get_connection() as c:
            counts = tuple(c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                           for t in ("suppliers", "purchase_orders", "invoices", "payments"))
            return counts + (c.execute("SELECT COALESCE(MAX(log_id), 0) FROM audit_log").fetchone()[0],)
    except Exception:
        return (0, 0, 0, 0, 0)


# =========================================================================== INVOICES
_INVOICE_SQL = """
SELECT i.invoice_id, i.invoice_number, i.supplier_id, s.supplier_name, i.po_id, i.invoice_date, i.amount,
       p.product, p.product_id, p.quantity AS po_quantity, p.unit_price AS po_unit_price,
       p.approval_date AS po_approval_date, p.department,
       COALESCE(pm.paid, 0) AS paid_amount, COALESCE(pm.pending, 0) AS pending_amount,
       COALESCE(pm.n, 0) AS payment_count, pm.last_payment
FROM invoices i
JOIN suppliers s       ON s.supplier_id = i.supplier_id
JOIN purchase_orders p ON p.po_id = i.po_id
LEFT JOIN (SELECT invoice_id,
                  SUM(CASE WHEN payment_status = 'Completed' THEN amount ELSE 0 END) AS paid,
                  SUM(CASE WHEN payment_status = 'Pending'   THEN amount ELSE 0 END) AS pending,
                  COUNT(*) AS n,
                  MAX(CASE WHEN payment_status = 'Completed' THEN payment_date END) AS last_payment
           FROM payments GROUP BY invoice_id) pm ON pm.invoice_id = i.invoice_id
"""

INVOICE_COLUMNS = ["invoice_id", "invoice_number", "supplier_id", "supplier_name", "po_id", "invoice_date", "date",
                   "amount", "product", "product_id", "po_quantity", "po_unit_price", "po_approval_date",
                   "department", "paid_amount", "pending_amount", "payment_count", "last_payment", "po_value",
                   "vs_po_pct", "days_after_po", "balance", "payment_status", "number_key", "duplicate"]


def normalise_number(series: pd.Series) -> pd.Series:
    """'EX-2026-0101' and 'ex2026 0101' share a key, so formatting tricks don't hide duplicates."""
    return series.astype(str).str.casefold().str.replace(r"[^0-9a-z]", "", regex=True)


def enrich_invoices(df: pd.DataFrame) -> pd.DataFrame:
    """Add derived columns: PO value, payment status, duplicate-number flag, etc."""
    df = df.copy()
    for c in ("invoice_date", "po_approval_date", "last_payment"):
        df[c] = pd.to_datetime(df[c])
    df["date"] = df["invoice_date"]
    df["po_value"] = df["po_quantity"] * df["po_unit_price"]
    df["vs_po_pct"] = ((df["amount"] / df["po_value"] - 1) * 100).round(2)
    df["days_after_po"] = (df["invoice_date"] - df["po_approval_date"]).dt.days
    df["balance"] = (df["amount"] - df["paid_amount"]).round(2)

    paid, amt, pend = df["paid_amount"], df["amount"], df["pending_amount"]
    df["payment_status"] = np.select(
        [paid > amt + 0.005, (paid > 0) & (paid >= amt - 0.005), paid > 0, pend > 0],
        ["Overpaid", "Paid", "Partially Paid", "Pending"], default="Unpaid")

    df["number_key"] = normalise_number(df["invoice_number"])
    size = df.groupby("number_key")["invoice_id"].transform("count")
    n_sup = df.groupby("number_key")["supplier_id"].transform("nunique")
    same_sup = df.groupby(["number_key", "supplier_id"])["invoice_id"].transform("count") > 1
    df["duplicate"] = np.where(same_sup, "Same supplier", np.where((size > 1) & (n_sup > 1), "Different suppliers", ""))
    return df.sort_values(["invoice_date", "invoice_id"], ascending=False).reset_index(drop=True)[INVOICE_COLUMNS]


def duplicate_groups(inv: pd.DataFrame) -> pd.DataFrame:
    """One row per group of invoices that share an invoice number (ignoring case/punctuation)."""
    dup = inv[inv["duplicate"] != ""]
    if dup.empty:
        return pd.DataFrame(columns=["number_key", "Type", "Invoice numbers", "Invoices", "Suppliers",
                                     "Invoice IDs", "Total amount", "First date", "Last date"])
    rows = []
    for key, g in dup.groupby("number_key"):
        rows.append({
            "number_key": key,
            "Type": "Same supplier" if (g["duplicate"] == "Same supplier").any() else "Different suppliers",
            "Invoice numbers": ", ".join(sorted(g["invoice_number"].unique())),
            "Invoices": len(g),
            "Suppliers": ", ".join(sorted(g["supplier_name"].unique())),
            "Invoice IDs": ", ".join(sorted(g["invoice_id"])),
            "Total amount": float(g["amount"].sum()),
            "First date": g["invoice_date"].min(),
            "Last date": g["invoice_date"].max(),
        })
    out = pd.DataFrame(rows)
    out["_o"] = (out["Type"] != "Same supplier").astype(int)
    return out.sort_values(["_o", "Invoices"], ascending=[True, False]).drop(columns="_o").reset_index(drop=True)


def related_by_number(inv: pd.DataFrame, invoice_id: str) -> pd.DataFrame:
    """Other invoices sharing this invoice's number key."""
    key = inv.loc[inv["invoice_id"] == invoice_id, "number_key"]
    if key.empty:
        return inv.iloc[0:0]
    return inv[(inv["number_key"] == key.iloc[0]) & (inv["invoice_id"] != invoice_id)]


def invoice_observations(row: pd.Series, inv: pd.DataFrame, diff_pct: float = INVOICE_PO_DIFF_PCT) -> list[tuple[str, str]]:
    """Factual observations about one invoice: [(level, text)]. These are NOT fraud scores."""
    out: list[tuple[str, str]] = []
    others = related_by_number(inv, row["invoice_id"])
    if not others.empty:
        same = others[others["supplier_id"] == row["supplier_id"]]
        if not same.empty:
            out.append(("warning", f"Same supplier has another invoice with this number: {', '.join(same['invoice_id'])}."))
        diff = others[others["supplier_id"] != row["supplier_id"]]
        if not diff.empty:
            out.append(("info", "Other suppliers use this invoice number: "
                                + ", ".join(f"{r.supplier_name} ({r.invoice_id})" for r in diff.itertuples()) + "."))
    if pd.notna(row["days_after_po"]) and row["days_after_po"] < 0:
        out.append(("warning", f"Invoice is dated {abs(int(row['days_after_po']))} day(s) before its purchase order was approved."))
    if pd.notna(row["vs_po_pct"]) and abs(row["vs_po_pct"]) >= diff_pct:
        out.append(("warning", f"Invoice amount is {abs(row['vs_po_pct']):.1f}% "
                               f"{'above' if row['vs_po_pct'] > 0 else 'below'} the purchase order value."))
    if row["payment_status"] == "Overpaid":
        out.append(("warning", f"Completed payments exceed the invoice amount by {abs(row['balance']):,.2f}."))
    return out


def compare_invoices(sup_inv: pd.DataFrame, invoice_ids: list[str]) -> pd.DataFrame:
    """Side-by-side table (attributes as rows, invoices as columns) for invoices of ONE supplier."""
    avg = sup_inv["amount"].mean()
    sel = sup_inv[sup_inv["invoice_id"].isin(invoice_ids)].sort_values("invoice_date")
    rows = {
        "Invoice number": lambda r: r.invoice_number,
        "Invoice date": lambda r: f"{r.invoice_date:%Y-%m-%d}",
        "Amount": lambda r: f"{r.amount:,.2f}",
        "vs supplier average": lambda r: f"{(r.amount / avg - 1) * 100:+.1f}%",
        "PO ID": lambda r: r.po_id,
        "Product": lambda r: r.product,
        "PO value": lambda r: f"{r.po_value:,.2f}",
        "Invoice vs PO value": lambda r: f"{r.vs_po_pct:+.1f}%",
        "Days after PO approval": lambda r: f"{int(r.days_after_po)}",
        "Payment status": lambda r: r.payment_status,
        "Paid": lambda r: f"{r.paid_amount:,.2f}",
        "Balance": lambda r: f"{r.balance:,.2f}",
        "Duplicate number": lambda r: r.duplicate or "–",
    }
    table = {r.invoice_id: [fn(r) for fn in rows.values()] for r in sel.itertuples()}
    return pd.DataFrame(table, index=list(rows))


@st.cache_data(show_spinner=False)
def _invoices(_v: tuple) -> pd.DataFrame:
    with get_connection() as conn:
        raw = pd.read_sql_query(_INVOICE_SQL, conn)
    return enrich_invoices(raw)


def get_invoices() -> pd.DataFrame:
    return _invoices(db_version())


def get_invoice_payments(invoice_id: str) -> pd.DataFrame:
    init_db()
    with get_connection() as conn:
        df = pd.read_sql_query(
            "SELECT payment_id, payment_date, amount, payment_status FROM payments "
            "WHERE invoice_id = ? ORDER BY payment_date, payment_id", conn, params=(invoice_id,))
    df["payment_date"] = pd.to_datetime(df["payment_date"])
    return df


def get_supplier(supplier_id: str) -> dict:
    init_db()
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM suppliers WHERE supplier_id = ?", (supplier_id,)).fetchone()
    if row is None:
        return {}
    d = dict(row)
    d["bank_account_number"] = mask_account(d.get("bank_account_number"))
    return d


# =========================================================================== PRODUCTS
_PURCHASE_SQL = """
SELECT p.po_id, p.product, p.product_id, p.category, p.quantity, p.unit_price, p.department, p.approval_date,
       i.invoice_id, i.invoice_number, i.supplier_id, s.supplier_name
FROM purchase_orders p
LEFT JOIN invoices  i ON i.po_id = p.po_id
LEFT JOIN suppliers s ON s.supplier_id = i.supplier_id
"""


def _name_key(s: pd.Series) -> pd.Series:
    return s.astype(str).str.casefold().str.replace(r"\s+", " ", regex=True).str.strip()


def build_purchases(raw: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """raw = one row per (purchase order, invoice). Returns (purchases per PO, supplier links per PO)."""
    links = (raw[raw["supplier_id"].notna()]
             .groupby(["po_id", "supplier_id", "supplier_name"], as_index=False)
             .agg(invoice_numbers=("invoice_number", lambda s: ", ".join(sorted(set(s)))),
                  invoices=("invoice_id", "nunique")))
    po = raw.drop_duplicates("po_id")[["po_id", "product", "product_id", "category", "quantity",
                                        "unit_price", "department", "approval_date"]].copy()
    names = links.groupby("po_id")["supplier_name"].agg(lambda s: ", ".join(sorted(set(s))))
    po["suppliers"] = po["po_id"].map(names).fillna("— (not invoiced yet)")
    po["supplier_count"] = po["po_id"].map(links.groupby("po_id")["supplier_id"].nunique()).fillna(0).astype(int)
    po["approval_date"] = pd.to_datetime(po["approval_date"])
    pid = po["product_id"].fillna("").astype(str).str.strip()
    po["product_id"] = pid.where(pid != "", None)
    po["product_key"] = np.where(pid != "", pid, "name:" + _name_key(po["product"]))
    po["total_value"] = (po["quantity"] * po["unit_price"]).round(2)
    return po.reset_index(drop=True), links


def analyze_prices(purchases: pd.DataFrame, unusual_pct: float = PRICE_UNUSUAL_PCT) -> pd.DataFrame:
    """Compare every purchase price with the previous purchase and with the median of ALL earlier
    purchases of the same product. level: First purchase / Normal / Notable (>= half the threshold) / Unusual."""
    df = purchases.sort_values(["product_key", "approval_date", "po_id"]).copy()
    g = df.groupby("product_key", sort=False)["unit_price"]
    df["purchase_no"] = g.cumcount() + 1
    df["prev_price"] = g.shift(1)
    df["baseline"] = g.transform(lambda s: s.shift(1).expanding().median())
    df["vs_previous_pct"] = (df["unit_price"] / df["prev_price"] - 1) * 100
    df["vs_history_pct"] = (df["unit_price"] / df["baseline"] - 1) * 100
    a, b = df["vs_previous_pct"], df["vs_history_pct"]
    df["change_pct"] = np.where(a.abs().fillna(0) >= b.abs().fillna(0), a, b)     # the larger of the two
    trig = df["change_pct"].abs()
    df["level"] = np.select([df["prev_price"].isna(), trig >= unusual_pct, trig >= unusual_pct / 2],
                            ["First purchase", "Unusual", "Notable"], default="Normal")
    arrow = np.where(df["change_pct"] > 0, "↑", "↓")
    df["flag"] = np.where(df["level"].isin(["Unusual", "Notable"]), df["level"] + " " + arrow, df["level"])
    return df.reset_index(drop=True)


_LEVEL_ORDER = {"Unusual": 0, "Notable": 1, "Normal": 2, "First purchase": 3}


def product_summary(analyzed: pd.DataFrame, links: pd.DataFrame) -> pd.DataFrame:
    """One row per product with its latest price compared to history."""
    sup = (analyzed[["po_id", "product_key"]].merge(links[["po_id", "supplier_id"]], on="po_id")
           .groupby("product_key")["supplier_id"].nunique())
    rows = []
    for key, g in analyzed.groupby("product_key", sort=False):
        last = g.iloc[-1]
        rows.append({
            "product_key": key,
            "product_id": next((x for x in g["product_id"][::-1] if x), None),
            "product": last["product"], "category": last["category"],
            "purchases": len(g), "suppliers": int(sup.get(key, 0)),
            "first_purchase": g["approval_date"].min(), "last_purchase": g["approval_date"].max(),
            "latest_price": last["unit_price"], "historical_median": last["baseline"],
            "min_price": g["unit_price"].min(), "max_price": g["unit_price"].max(),
            "latest_change_pct": last["change_pct"], "latest_vs_median_pct": last["vs_history_pct"],
            "level": last["level"], "flag": last["flag"],
            "unusual_changes": int((g["level"] == "Unusual").sum()),
            "latest_po": last["po_id"],
        })
    out = pd.DataFrame(rows)
    out["_o"] = out["level"].map(_LEVEL_ORDER)
    return out.sort_values(["_o", "last_purchase"], ascending=[True, False]).drop(columns="_o").reset_index(drop=True)


def search_product_keys(purchases: pd.DataFrame, query: str) -> set[str]:
    """Keys of products whose name (any spelling used) or product ID contains the query."""
    q = (query or "").strip().casefold()
    if not q:
        return set(purchases["product_key"])
    m = (purchases["product"].str.casefold().str.contains(q, regex=False, na=False)
         | purchases["product_id"].fillna("").str.casefold().str.contains(q, regex=False, na=False))
    return set(purchases.loc[m, "product_key"])


def supplier_price_summary(analyzed_one: pd.DataFrame, links: pd.DataFrame) -> pd.DataFrame:
    """Per-supplier price statistics for ONE product (suppliers are known from invoices)."""
    j = analyzed_one.merge(links[["po_id", "supplier_id", "supplier_name"]], on="po_id")
    if j.empty:
        return pd.DataFrame(columns=["supplier_name", "purchases", "first_purchase", "last_purchase",
                                     "avg_price", "min_price", "max_price", "last_price", "total_quantity"])
    j = j.sort_values(["approval_date", "po_id"])
    return (j.groupby(["supplier_id", "supplier_name"], as_index=False)
            .agg(purchases=("po_id", "nunique"), first_purchase=("approval_date", "min"),
                 last_purchase=("approval_date", "max"), avg_price=("unit_price", "mean"),
                 min_price=("unit_price", "min"), max_price=("unit_price", "max"),
                 last_price=("unit_price", "last"), total_quantity=("quantity", "sum"))
            .sort_values("last_purchase", ascending=False).drop(columns="supplier_id").reset_index(drop=True))


@st.cache_data(show_spinner=False)
def _purchases(_v: tuple) -> tuple[pd.DataFrame, pd.DataFrame]:
    with get_connection() as conn:
        raw = pd.read_sql_query(_PURCHASE_SQL, conn)
    if raw.empty:
        empty = pd.DataFrame(columns=["po_id", "supplier_id", "supplier_name", "invoice_numbers", "invoices"])
        return raw, empty
    return build_purchases(raw)


def get_purchases() -> tuple[pd.DataFrame, pd.DataFrame]:
    return _purchases(db_version())
