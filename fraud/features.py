"""Feature preparation for the Isolation Forest (one row per transaction / invoice).

Inputs : validated records from the database (invoices, purchase orders, payments).
Output : a numeric DataFrame indexed by transaction_id with the columns in FEATURES.
Missing values are LEFT AS NaN here (e.g. unpaid invoices have no payment lag, single-purchase products
have no price baseline). The model pipeline imputes them with the training median; ``has_payment`` records
whether the value was real, so imputation cannot hide the difference.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from fraud.data import Bundle

FEATURE_DOC = {
    "log_amount": "log(1 + invoice amount): size of the invoice",
    "quantity": "quantity on the purchase order",
    "unit_price": "unit price on the purchase order",
    "price_ratio": "unit price / median unit price of the same product (missing when the product has one purchase)",
    "amount_vs_category": "invoice amount / median invoice amount of its category",
    "invoice_vs_po_pct": "invoice amount vs purchase-order value, in %",
    "days_po_to_invoice": "days from PO approval to invoice date",
    "days_to_payment": "days from invoice date to first completed payment (missing when unpaid)",
    "has_payment": "1 if a completed payment exists, else 0",
    "paid_ratio": "completed payments / invoice amount",
    "supplier_invoice_count": "number of invoices from the same supplier",
    "supplier_spend_share": "supplier's share of total invoiced amount",
    "supplier_invoices_14d": "invoices from the same supplier within +/- 7 days",
    "invoice_weekday": "weekday of the invoice date (0 = Monday)",
    "is_round_amount": "1 if the invoice amount is a multiple of 100",
}
FEATURES = list(FEATURE_DOC)


def build_features(b: Bundle) -> pd.DataFrame:
    inv = b.invoices[b.invoices["transaction_id"].notna()].copy()
    if inv.empty:
        return pd.DataFrame(columns=FEATURES)
    inv["po_value"] = inv["quantity"] * inv["unit_price"]

    # product price baseline (NaN when the product was bought only once)
    po = b.pos
    med = po.groupby("product_key")["unit_price"].median()
    n = po.groupby("product_key")["po_id"].count()
    base = inv["product_key"].map(med).where(inv["product_key"].map(n) >= 2)
    price_ratio = inv["unit_price"] / base

    cat_med = inv.groupby("category")["amount"].transform("median")
    done = b.payments[b.payments["completed"]]
    paid = done.groupby("invoice_id")["amount"].sum()
    first_pay = done.groupby("invoice_id")["payment_date"].min()
    inv["paid"] = inv["invoice_id"].map(paid.to_dict()).fillna(0.0)
    lag = (pd.to_datetime(inv["invoice_id"].map(first_pay.to_dict())) - inv["invoice_date"]).dt.days

    sup_n = inv.groupby("supplier_id")["invoice_id"].transform("count")
    sup_amt = inv.groupby("supplier_id")["amount"].transform("sum")
    near = np.zeros(len(inv))
    day = (inv["invoice_date"] - inv["invoice_date"].min()).dt.days.to_numpy(dtype=float)
    for _, idx in inv.groupby("supplier_id").groups.items():
        pos = inv.index.get_indexer(idx)
        dd = day[pos]
        near[pos] = (np.abs(dd[:, None] - dd[None, :]) <= 7).sum(axis=1)

    X = pd.DataFrame({
        "log_amount": np.log1p(inv["amount"]),
        "quantity": inv["quantity"],
        "unit_price": inv["unit_price"],
        "price_ratio": price_ratio,
        "amount_vs_category": inv["amount"] / cat_med,
        "invoice_vs_po_pct": (inv["amount"] / inv["po_value"] - 1) * 100,
        "days_po_to_invoice": (inv["invoice_date"] - inv["approval_date"]).dt.days,
        "days_to_payment": lag,
        "has_payment": lag.notna().astype(int),
        "paid_ratio": inv["paid"] / inv["amount"],
        "supplier_invoice_count": sup_n,
        "supplier_spend_share": sup_amt / inv["amount"].sum(),
        "supplier_invoices_14d": near,
        "invoice_weekday": inv["invoice_date"].dt.dayofweek,
        "is_round_amount": ((inv["amount"] % 100).abs() < 0.005).astype(int),
    })
    X.index = inv["transaction_id"].to_numpy()
    X.index.name = "transaction_id"
    return X.replace([np.inf, -np.inf], np.nan)[FEATURES]
