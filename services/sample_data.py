"""Deterministic MOCK data for the Phase 2 dashboard.

Everything here is randomly generated demonstration data. Risk scores are
random draws (biased per supplier) - NOT the output of a fraud algorithm.
Phase 3+ should replace these loaders with real SQLite queries while keeping
the same DataFrame columns, so the UI does not need to change.

Schemas
-------
transactions: transaction_id, date, supplier_id, supplier_name, invoice_number,
              product, category, quantity, unit_price, amount, department,
              risk_score (0-100), risk_category (High/Medium/Low), status
alerts:       alert_id, date, transaction_id, supplier_name, invoice_number,
              amount, severity, alert_type, status
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd
import streamlit as st

from config.settings import RISK_HIGH_MIN, RISK_MEDIUM_MIN

SEED = 20260101
N_TRANSACTIONS = 650
HISTORY_DAYS = 365

SUPPLIERS = [
    "Apex Industrial Supplies", "BlueRiver Logistics", "Cobalt Office Solutions",
    "Delta Components Ltd", "Evergreen Packaging Co", "Fulcrum Engineering",
    "Granite Building Materials", "Horizon IT Services", "Ironwood Tools & Hardware",
    "Juniper Stationery", "Keystone Electricals", "Lumen Lighting Systems",
    "Meridian Safety Gear", "Northstar Chemicals", "Orion Cleaning Services",
    "Pinnacle Furniture", "Quantum Networks", "Redwood Paper Mills",
]

# product -> (category, typical unit price)
PRODUCTS = {
    "A4 Copier Paper (500 sheets)": ("Office Supplies", 6.5),
    "Ballpoint Pens (box of 50)": ("Office Supplies", 14.0),
    "Laser Printer Toner": ("Office Supplies", 95.0),
    "Ergonomic Office Chair": ("Furniture", 180.0),
    "Standing Desk": ("Furniture", 420.0),
    "Laptop 14-inch": ("IT Equipment", 950.0),
    "Network Switch 24-port": ("IT Equipment", 340.0),
    "Cat6 Cable (305 m)": ("IT Equipment", 120.0),
    "LED Panel Light": ("Electrical", 38.0),
    "Industrial Cable Drum": ("Electrical", 260.0),
    "Safety Helmet": ("Safety Gear", 22.0),
    "Protective Gloves (pack of 12)": ("Safety Gear", 30.0),
    "Cleaning Solvent (20 L)": ("Chemicals", 75.0),
    "Cement Bags (50 kg)": ("Construction", 9.0),
    "Steel Rods (bundle)": ("Construction", 540.0),
    "Cardboard Boxes (pack of 100)": ("Packaging", 48.0),
    "Hand Tool Set": ("Tools", 110.0),
}
DEPARTMENTS = ["Operations", "Finance", "IT", "Facilities", "HR", "Engineering"]
ALERT_TYPES = [
    "Possible duplicate invoice", "Amount above supplier average",
    "Unusual order frequency", "Round-number invoice",
    "Weekend submission", "New supplier, high value",
]


def risk_category(score: float) -> str:
    if score >= RISK_HIGH_MIN:
        return "High"
    if score >= RISK_MEDIUM_MIN:
        return "Medium"
    return "Low"


@st.cache_data(show_spinner=False)
def load_transactions() -> pd.DataFrame:
    rng = np.random.default_rng(SEED)
    today = date.today()
    sup_bias = rng.uniform(0.6, 1.6, len(SUPPLIERS))   # some suppliers look riskier
    sup_weight = rng.dirichlet(np.ones(len(SUPPLIERS)) * 2)
    prods = list(PRODUCTS)

    rows = []
    for i in range(N_TRANSACTIONS):
        s = rng.choice(len(SUPPLIERS), p=sup_weight)
        p = prods[rng.integers(len(prods))]
        cat, price = PRODUCTS[p]
        qty = int(rng.integers(1, 60))
        unit = round(price * rng.uniform(0.85, 1.25), 2)
        d = today - timedelta(days=int(rng.integers(0, HISTORY_DAYS)))
        score = float(np.clip(rng.beta(2, 5) * 100 * sup_bias[s], 1, 99))
        rows.append(
            {
                "date": pd.Timestamp(d),
                "supplier_id": f"SUP-{s + 1:03d}",
                "supplier_name": SUPPLIERS[s],
                "invoice_number": f"INV-{d.year}-{int(rng.integers(10000, 99999))}",
                "product": p,
                "category": cat,
                "quantity": qty,
                "unit_price": unit,
                "amount": round(qty * unit, 2),
                "department": DEPARTMENTS[rng.integers(len(DEPARTMENTS))],
                "risk_score": round(score, 1),
            }
        )
    df = pd.DataFrame(rows).sort_values("date", ascending=False).reset_index(drop=True)
    df["risk_category"] = df["risk_score"].map(risk_category)

    def status(cat: str) -> str:
        r = rng.random()
        if cat == "High":
            return "Flagged" if r < 0.5 else "Under Review" if r < 0.85 else "Rejected"
        if cat == "Medium":
            return "Under Review" if r < 0.45 else "Approved" if r < 0.95 else "Flagged"
        return "Approved" if r < 0.93 else "Pending"

    df["status"] = df["risk_category"].map(status)
    df.insert(0, "transaction_id", [f"TXN-{100000 + i}" for i in range(len(df) - 1, -1, -1)])
    return df


@st.cache_data(show_spinner=False)
def load_alerts() -> pd.DataFrame:
    rng = np.random.default_rng(SEED + 1)
    tx = load_transactions()
    pool = tx[(tx["risk_category"] == "High") | ((tx["risk_category"] == "Medium") & (tx["risk_score"] >= 55))]
    out = pool.copy()
    out["severity"] = np.where(out["risk_category"] == "High", "High", "Medium")
    out["alert_type"] = rng.choice(ALERT_TYPES, len(out))
    out["alert_status"] = rng.choice(["Open", "Investigating", "Resolved"], len(out), p=[0.5, 0.3, 0.2])
    out = out.rename(columns={"alert_status": "alert_status"})
    out = out[["date", "transaction_id", "supplier_name", "invoice_number", "amount",
               "risk_score", "severity", "alert_type", "alert_status"]]
    out = out.sort_values("date", ascending=False).reset_index(drop=True)
    out.insert(0, "alert_id", [f"ALT-{5000 + i}" for i in range(len(out) - 1, -1, -1)])
    return out.rename(columns={"alert_status": "status"})
