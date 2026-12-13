"""Advanced supplier analysis (Phase 7): metrics, risk indicators, comparison. Stored database records only.

Indicators are derived from (a) the Phase 5/6 detection results already stored (alerts, transaction risk) and (b) two simple
checks on the supplier's own transaction history. They are SIGNALS FOR HUMAN REVIEW. Nothing here states or implies that a
supplier is involved in fraud. Every threshold is an initial demonstration value (see fraud/config.py) that needs real-world
validation. Alert-based indicators are reported as "not evaluated" until detection has been run and saved.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import streamlit as st

from config.settings import CURRENCY
from database.db import get_connection
from fraud.config import DetectionConfig
from fraud.data import norm_text_key
from fraud.scoring import category
from services import data_provider as dp

INACTIVE_STATUSES = ("False Positive", "Closed")       # reviewed as not a concern / closed automatically: not "active"
PENDING_STATUSES = ("Open", "Under Review")
PAYMENT_RULES = {"PAYMENT_TIMING", "ROUND_PAYMENTS", "REPEATED_AMOUNT", "OVERPAYMENT"}
INDICATORS = {
    "VALUE_INCREASE": "Unusual increase in transaction values",
    "REPEATED_DUPLICATES": "Repeated duplicate invoices",
    "PRICE_CHANGES": "Unusual product price changes",
    "FREQUENT_HIGH_RISK": "Frequent high-risk transactions",
    "MULTI_SUSPICIOUS": "Multiple invoices with suspicious patterns",
    "PAYMENT_BEHAVIOUR": "Unusual payment behaviour",
    "ACTIVITY_CHANGE": "Sudden change in purchasing activity",
}
ALERT_BASED = {"REPEATED_DUPLICATES", "PRICE_CHANGES", "FREQUENT_HIGH_RISK", "MULTI_SUSPICIOUS", "PAYMENT_BEHAVIOUR"}
CATEGORY_ORDER = ["High", "Medium", "Low", "Unscored"]
DISCLAIMER = "Indicators are signals for human review. They are not evidence that a supplier is involved in fraud."


def money(v) -> str:
    return "–" if pd.isna(v) else f"{CURRENCY}{v:,.2f}"


# ------------------------------------------------------------------ privacy helpers
def mask_email(v) -> str:
    if not isinstance(v, str) or "@" not in v:
        return ""
    local, _, dom = v.partition("@")
    return f"{local[:1]}•••@{dom}"


def mask_phone(v) -> str:
    d = "".join(ch for ch in str(v or "") if ch.isdigit())
    return "" if len(d) < 4 else "•" * max(len(d) - 4, 0) + d[-4:]


def mask_tail(v, keep: int = 4) -> str:
    s = str(v or "")
    return "" if not s else "•" * max(len(s) - keep, 0) + s[-keep:]


def can_view_sensitive(user: dict | None) -> bool:
    """Full contact details, address and reveal of shared identifiers: administrators and reviewers only."""
    from fraud.review import can_review
    return can_review(user)


# ------------------------------------------------------------------ loading
def load_frames(conn=None) -> dict:
    def q(c):
        f = {
            "suppliers": pd.read_sql_query("SELECT * FROM suppliers", c),
            "invoices": pd.read_sql_query(
                """SELECT i.invoice_id, i.invoice_number, i.supplier_id, i.po_id, i.invoice_date, i.amount, p.product,
                          p.product_id, p.category, p.quantity, p.unit_price, p.department, p.approval_date
                   FROM invoices i JOIN purchase_orders p ON p.po_id = i.po_id""", c),
            "payments": pd.read_sql_query(
                """SELECT y.payment_id, y.invoice_id, i.supplier_id, y.payment_date, y.amount, y.payment_status, i.invoice_date
                   FROM payments y JOIN invoices i ON i.invoice_id = y.invoice_id""", c),
            "txns": pd.read_sql_query(
                "SELECT transaction_id, supplier_id, invoice_id, po_id, txn_date, amount, risk_score, risk_category FROM transactions", c),
            "alerts": pd.read_sql_query(
                """SELECT a.alert_id, a.transaction_id, t.supplier_id, t.txn_date, a.rule_code, a.alert_type, a.source, a.severity,
                          a.status, a.created_at FROM fraud_alerts a JOIN transactions t ON t.transaction_id = a.transaction_id""", c),
            "po_direct": pd.read_sql_query(
                """SELECT supplier_id, po_id, product, product_id, category, quantity, unit_price, department, approval_date
                   FROM purchase_orders WHERE supplier_id IS NOT NULL AND supplier_id <> ''""", c),
            "detected": c.execute("SELECT COUNT(*) FROM transaction_risk").fetchone()[0] > 0,
        }
        return f

    if conn is None:
        with get_connection() as c:
            f = q(c)
    else:
        f = q(conn)
    f["po_direct"]["approval_date"] = pd.to_datetime(f["po_direct"]["approval_date"])
    f["invoices"]["invoice_date"] = pd.to_datetime(f["invoices"]["invoice_date"])
    f["invoices"]["approval_date"] = pd.to_datetime(f["invoices"]["approval_date"])
    f["payments"]["payment_date"] = pd.to_datetime(f["payments"]["payment_date"])
    f["payments"]["invoice_date"] = pd.to_datetime(f["payments"]["invoice_date"])
    f["payments"]["completed"] = f["payments"]["payment_status"].astype(str).str.casefold().eq("completed")
    f["txns"]["txn_date"] = pd.to_datetime(f["txns"]["txn_date"])
    f["txns"]["risk_category"] = f["txns"]["risk_category"].fillna("Unscored")
    f["alerts"]["txn_date"] = pd.to_datetime(f["alerts"]["txn_date"])
    return f


@st.cache_data(show_spinner=False)
def _frames(_v: tuple) -> dict:
    return load_frames()


def get_frames() -> dict:
    return _frames(dp._version())


# ------------------------------------------------------------------ indicator checks (pure)
def _value_increase(t: pd.DataFrame, cfg: DetectionConfig) -> tuple[str, str]:
    if len(t) < cfg.sup_min_history + 2:
        return "insufficient data", f"needs at least {cfg.sup_min_history + 2} transactions ({len(t)} available)"
    t = t.sort_values(["txn_date", "transaction_id"])
    recent, med = t.tail(2)["amount"].mean(), t.iloc[:-2]["amount"].median()
    if med <= 0:
        return "insufficient data", "earlier transactions have no value"
    pct = (recent / med - 1) * 100
    txt = (f"average of the latest 2 transactions is {money(recent)}, {pct:+.0f}% versus the median {money(med)} "
           f"of the {len(t) - 2} earlier ones (threshold +{cfg.sup_value_increase_pct:g}%)")
    return ("yes" if pct >= cfg.sup_value_increase_pct else "no"), txt


def _activity_change(t: pd.DataFrame, cfg: DetectionConfig) -> tuple[str, str]:
    m = t.assign(m=t["txn_date"].dt.to_period("M")).groupby("m")["amount"].sum().sort_index()
    if len(m) < 4:
        return "insufficient data", f"needs 4 months with activity ({len(m)} available)"
    last, base = float(m.iloc[-1]), float(m.iloc[:-1].mean())
    if base <= 0:
        return "insufficient data", "earlier months have no value"
    ratio = last / base
    txt = f"latest active month ({m.index[-1]}) is {money(last)}, {ratio:.1f}x the average {money(base)} of {len(m) - 1} earlier active months"
    hit = ratio >= cfg.sup_activity_ratio or ratio <= 1 / cfg.sup_activity_ratio
    return ("yes" if hit else "no"), txt


def evaluate_supplier(t: pd.DataFrame, al: pd.DataFrame, cfg: DetectionConfig, detected: bool) -> dict[str, dict]:
    """Return {indicator_code: {"status": yes|no|not evaluated|insufficient data, "detail": text}} for one supplier."""
    out = {c: {"status": "no", "detail": ""} for c in INDICATORS}
    out["VALUE_INCREASE"]["status"], out["VALUE_INCREASE"]["detail"] = _value_increase(t, cfg)
    out["ACTIVITY_CHANGE"]["status"], out["ACTIVITY_CHANGE"]["detail"] = _activity_change(t, cfg)
    if not detected:
        for c in ALERT_BASED:
            out[c] = {"status": "not evaluated", "detail": "run and save detection (Fraud Alerts → Detection Engine) to evaluate"}
        return out
    act = al[~al["status"].isin(INACTIVE_STATUSES)]
    n_dup = act.loc[act["rule_code"] == "DUPLICATE_INVOICE", "transaction_id"].nunique()
    out["REPEATED_DUPLICATES"] = {"status": "yes" if n_dup >= cfg.sup_repeat_alerts else "no",
                                  "detail": f"{n_dup} invoice(s) with active duplicate-invoice alerts (threshold {cfg.sup_repeat_alerts})"}
    n_price = act.loc[act["rule_code"] == "HIGH_PRICE", "transaction_id"].nunique()
    out["PRICE_CHANGES"] = {"status": "yes" if n_price >= 1 else "no", "detail": f"{n_price} invoice(s) with active high-price alerts"}
    n_high = int((t["risk_category"] == "High").sum())
    share = n_high / len(t) if len(t) else 0.0
    out["FREQUENT_HIGH_RISK"] = {"status": "yes" if n_high >= cfg.sup_high_risk_min and share >= cfg.sup_high_risk_share else "no",
                                 "detail": f"{n_high} of {len(t)} transactions are High risk ({share:.0%}); thresholds {cfg.sup_high_risk_min} and {cfg.sup_high_risk_share:.0%}"}
    n_any = act["transaction_id"].nunique()
    out["MULTI_SUSPICIOUS"] = {"status": "yes" if n_any >= cfg.sup_suspicious_invoices else "no",
                               "detail": f"{n_any} invoice(s) with active alerts (threshold {cfg.sup_suspicious_invoices})"}
    n_pay = act.loc[act["rule_code"].isin(PAYMENT_RULES), "transaction_id"].nunique()
    out["PAYMENT_BEHAVIOUR"] = {"status": "yes" if n_pay >= 1 else "no", "detail": f"{n_pay} invoice(s) with active payment-related alerts"}
    return out


# ------------------------------------------------------------------ the supplier table
TABLE_COLUMNS = ["supplier_id", "supplier_name", "contact_person", "contact_email", "contact_phone", "purchase_orders",
                 "purchase_value", "invoices", "invoice_value", "payments_total", "payments_count", "payments_pending",
                 "avg_days_to_pay", "transactions", "avg_txn_value", "latest_txn_date", "alerts_total", "alerts_active",
                 "alerts_pending", "high_risk_txns", "avg_risk", "indicator_count", "indicators", "supplier_score",
                 "risk_category", "indicator_details"]


def _between(df: pd.DataFrame, col: str, start, end) -> pd.DataFrame:
    return df if start is None else df[(df[col] >= start) & (df[col] <= end)]


def _po_links(frames: dict, inv: pd.DataFrame, start=None, end=None) -> pd.DataFrame:
    """One row per (supplier, purchase order): orders reached through that supplier's invoices plus orders assigned to the
    supplier directly (optional supplier_id on the PO). A PO is never counted twice for the same supplier."""
    cols = ["supplier_id", "po_id", "product", "product_id", "category", "quantity", "unit_price", "approval_date"]
    direct = _between(frames["po_direct"], "approval_date", start, end)[cols]
    return pd.concat([inv[cols], direct]).drop_duplicates(["supplier_id", "po_id"]).reset_index(drop=True)


def build_supplier_table(frames: dict, cfg: DetectionConfig | None = None, start=None, end=None) -> pd.DataFrame:
    """One row per supplier. With a date window, metrics cover only that window and suppliers without activity are dropped."""
    cfg = cfg or DetectionConfig()
    inv, pay = _between(frames["invoices"], "invoice_date", start, end), _between(frames["payments"], "payment_date", start, end)
    tx, al = _between(frames["txns"], "txn_date", start, end), _between(frames["alerts"], "txn_date", start, end)
    sup = frames["suppliers"][["supplier_id", "supplier_name", "contact_person", "contact_email", "contact_phone"]].copy()

    po = _po_links(frames, inv, start, end).assign(po_value=lambda d: d["quantity"] * d["unit_price"])
    parts = [
        po.groupby("supplier_id").agg(purchase_orders=("po_id", "count"), purchase_value=("po_value", "sum")),
        inv.groupby("supplier_id").agg(invoices=("invoice_id", "count"), invoice_value=("amount", "sum")),
        pay[pay["completed"]].groupby("supplier_id").agg(payments_total=("amount", "sum"), payments_count=("payment_id", "count")),
        pay[~pay["completed"]].groupby("supplier_id").agg(payments_pending=("amount", "sum")),
        pay[pay["completed"]].assign(d=lambda d: (d["payment_date"] - d["invoice_date"]).dt.days).groupby("supplier_id").agg(avg_days_to_pay=("d", "mean")),
        tx.groupby("supplier_id").agg(transactions=("transaction_id", "count"), avg_txn_value=("amount", "mean"),
                                      latest_txn_date=("txn_date", "max"), avg_risk=("risk_score", "mean")),
        tx[tx["risk_category"] == "High"].groupby("supplier_id").agg(high_risk_txns=("transaction_id", "count")),
        al.groupby("supplier_id").agg(alerts_total=("alert_id", "nunique")),
        al[~al["status"].isin(INACTIVE_STATUSES)].groupby("supplier_id").agg(alerts_active=("alert_id", "nunique")),
        al[al["status"].isin(PENDING_STATUSES)].groupby("supplier_id").agg(alerts_pending=("alert_id", "nunique")),
    ]
    t = sup
    for p in parts:
        t = t.merge(p, left_on="supplier_id", right_index=True, how="left")
    for c in ("purchase_orders", "purchase_value", "invoices", "invoice_value", "payments_total", "payments_count", "payments_pending",
              "transactions", "high_risk_txns", "alerts_total", "alerts_active", "alerts_pending"):
        t[c] = t[c].fillna(0)
    for c in ("purchase_orders", "invoices", "payments_count", "transactions", "high_risk_txns", "alerts_total", "alerts_active", "alerts_pending"):
        t[c] = t[c].astype(int)
    if start is not None:
        t = t[(t["transactions"] > 0) | (t["invoices"] > 0)]

    detected = bool(frames["detected"])
    tx_by, al_by = dict(tuple(tx.groupby("supplier_id"))), dict(tuple(al.groupby("supplier_id")))
    empty_tx, empty_al = tx.iloc[0:0], al.iloc[0:0]
    details, counts, hits, scores, cats = [], [], [], [], []
    for r in t.itertuples():
        d = evaluate_supplier(tx_by.get(r.supplier_id, empty_tx), al_by.get(r.supplier_id, empty_al), cfg, detected)
        yes = [INDICATORS[c] for c, v in d.items() if v["status"] == "yes"]
        score = float(min(100, len(yes) * cfg.sup_points_per_indicator))
        details.append(d); counts.append(len(yes)); hits.append("; ".join(yes)); scores.append(score)
        cats.append(category(score, cfg) if detected and r.transactions > 0 else "Unscored")
    t = t.assign(indicator_details=details, indicator_count=counts, indicators=hits, supplier_score=scores, risk_category=cats)
    return t[TABLE_COLUMNS].sort_values(["supplier_score", "alerts_active", "invoice_value"], ascending=False).reset_index(drop=True)


def get_supplier_table(cfg: DetectionConfig, start=None, end=None) -> pd.DataFrame:
    return build_supplier_table(get_frames(), cfg, start, end)


def filter_table(t: pd.DataFrame, query: str = "", categories: list[str] | None = None) -> pd.DataFrame:
    """Search by supplier name or ID (case-insensitive substring) and filter by supplier risk category."""
    if query:
        q = query.casefold()
        t = t[t["supplier_name"].str.casefold().str.contains(q, regex=False) | t["supplier_id"].str.casefold().str.contains(q, regex=False)]
    if categories is not None:
        t = t[t["risk_category"].isin(categories)]
    return t


# ------------------------------------------------------------------ dashboard numbers
def dashboard_numbers(t: pd.DataFrame) -> dict:
    ev = t["indicator_details"]
    return {
        "suppliers": int(len(t)),
        "total_value": float(t["invoice_value"].sum()),
        "high_risk_suppliers": int((t["risk_category"] == "High").sum()),
        "repeated_alert_suppliers": int(sum(d["MULTI_SUSPICIOUS"]["status"] == "yes" for d in ev)),
        "with_indicators": int((t["indicator_count"] > 0).sum()),
    }


def recent_activity(frames: dict, n: int = 10) -> pd.DataFrame:
    tx = frames["txns"].merge(frames["suppliers"][["supplier_id", "supplier_name"]], on="supplier_id")
    return tx.sort_values(["txn_date", "transaction_id"], ascending=False).head(n)[
        ["txn_date", "supplier_name", "transaction_id", "amount", "risk_score", "risk_category"]].reset_index(drop=True)


# ------------------------------------------------------------------ comparison
def compare_matrix(t: pd.DataFrame, ids: list[str]) -> pd.DataFrame:
    """Attribute rows x supplier columns, formatted for display. Only the chosen suppliers."""
    sel = t[t["supplier_id"].isin(ids)].set_index("supplier_id").loc[[i for i in ids if i in set(t["supplier_id"])]]
    avg_order = sel["purchase_value"] / sel["purchase_orders"].replace(0, np.nan)
    rows = {
        "Supplier ID": sel.index.to_series(),
        "Total purchase value (PO value)": sel["purchase_value"].map(money),
        "Purchase orders": sel["purchase_orders"].astype(str),
        "Average order value": avg_order.map(money),
        "Total invoiced": sel["invoice_value"].map(money),
        "Transactions": sel["transactions"].astype(str),
        "Average transaction value": sel["avg_txn_value"].map(money),
        "Payments completed (count)": sel["payments_count"].astype(str),
        "Payments completed (value)": sel["payments_total"].map(money),
        "Payments pending / other (value)": sel["payments_pending"].map(money),
        "Average days invoice → payment": sel["avg_days_to_pay"].map(lambda v: "–" if pd.isna(v) else f"{v:.1f}"),
        "Alerts (all)": sel["alerts_total"].astype(str),
        "Active alerts": sel["alerts_active"].astype(str),
        "High-risk transactions": sel["high_risk_txns"].astype(str),
        "Risk indicators matched": sel["indicator_count"].astype(str),
        "Supplier indicator score": sel["supplier_score"].map(lambda v: f"{v:.0f} / 100"),
        "Risk category": sel["risk_category"],
        "Indicators": sel["indicators"].replace("", "none"),
    }
    m = pd.DataFrame(rows).T
    m.columns = sel["supplier_name"].tolist()
    return m


def compare_numeric(t: pd.DataFrame, ids: list[str]) -> pd.DataFrame:
    sel = t[t["supplier_id"].isin(ids)].copy()
    sel["avg_order_value"] = sel["purchase_value"] / sel["purchase_orders"].replace(0, np.nan)
    return sel.set_index("supplier_name")[["purchase_value", "purchase_orders", "avg_order_value", "invoice_value", "payments_total",
                                           "payments_pending", "avg_days_to_pay", "alerts_total", "alerts_active", "high_risk_txns",
                                           "indicator_count"]]


def shared_product_prices(frames: dict, ids: list[str]) -> pd.DataFrame:
    """Products bought from at least two of the chosen suppliers, with the average PO unit price per supplier.
    A product is identified by product_id when stored, otherwise by its normalised name."""
    inv = _po_links(frames, frames["invoices"], None, None)
    inv = inv[inv["supplier_id"].isin(ids)].copy()
    if inv.empty:
        return pd.DataFrame(columns=["product_key", "product", "supplier_id", "supplier_name", "avg_unit_price", "purchases", "vs_lowest_pct"])
    pid = inv["product_id"].fillna("").astype(str).str.strip()
    inv["product_key"] = np.where(pid != "", pid, "name:" + norm_text_key(inv["product"]))
    g = inv.groupby(["product_key", "supplier_id"]).agg(product=("product", "first"), avg_unit_price=("unit_price", "mean"),
                                                         purchases=("po_id", "count")).reset_index()
    g = g[g.groupby("product_key")["supplier_id"].transform("nunique") >= 2]
    g = g.merge(frames["suppliers"][["supplier_id", "supplier_name"]], on="supplier_id")
    low = g.groupby("product_key")["avg_unit_price"].transform("min")
    g["vs_lowest_pct"] = (g["avg_unit_price"] / low - 1) * 100
    return g.sort_values(["product", "avg_unit_price"]).reset_index(drop=True)[
        ["product_key", "product", "supplier_id", "supplier_name", "avg_unit_price", "purchases", "vs_lowest_pct"]]


def monthly_activity(frames: dict, ids: list[str]) -> pd.DataFrame:
    tx = frames["txns"][frames["txns"]["supplier_id"].isin(ids)].merge(frames["suppliers"][["supplier_id", "supplier_name"]], on="supplier_id")
    if tx.empty:
        return pd.DataFrame(columns=["supplier_name", "month", "value", "transactions"])
    tx["month"] = tx["txn_date"].dt.to_period("M").dt.to_timestamp()
    return tx.groupby(["supplier_name", "month"]).agg(value=("amount", "sum"), transactions=("transaction_id", "count")).reset_index()


# ------------------------------------------------------------------ supplier detail
def supplier_invoices(frames: dict, supplier_id: str, n: int = 15) -> pd.DataFrame:
    i = frames["invoices"]
    return i[i["supplier_id"] == supplier_id].sort_values("invoice_date", ascending=False).head(n)[
        ["invoice_id", "invoice_number", "po_id", "invoice_date", "amount", "product"]].reset_index(drop=True)


def supplier_products(frames: dict, supplier_id: str) -> pd.DataFrame:
    i = frames["invoices"]
    g = _po_links(frames, i).query("supplier_id == @supplier_id").groupby("product").agg(
        purchases=("po_id", "count"), avg_unit_price=("unit_price", "mean"), last_purchase=("approval_date", "max")).reset_index()
    return g.sort_values("purchases", ascending=False).reset_index(drop=True)


def log_sensitive_access(username: str, action: str, details: str) -> None:
    """Record that full supplier identifiers or contact data were revealed (audit trail)."""
    with get_connection() as conn:
        conn.execute("INSERT INTO audit_log (username, action, entity_type, entity_id, details) VALUES (?,?,?,?,?)",
                     (username, action, "supplier", "*", details))


def unattributed_po_count(conn=None) -> int:
    """Purchase orders with neither an invoice nor a supplier_id of their own: they cannot be assigned to any supplier."""
    from database.db import get_connection as _gc
    with (conn or _gc()) as c:
        return int(c.execute("SELECT COUNT(*) FROM purchase_orders WHERE po_id NOT IN (SELECT po_id FROM invoices) "
                         "AND (supplier_id IS NULL OR supplier_id = '')").fetchone()[0])
