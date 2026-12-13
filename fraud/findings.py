"""Shared output format for rule findings."""
from __future__ import annotations

import hashlib
import json

import pandas as pd

FINDING_COLUMNS = ["rule_code", "alert_type", "severity", "transaction_id", "invoice_id", "supplier_id",
                   "supplier_name", "title", "description", "evidence", "fingerprint"]

RULE_TITLES = {
    "DUPLICATE_INVOICE": "Duplicate Invoice",
    "HIGH_PRICE": "Unusually High Product Price",
    "SPLIT_PURCHASE": "Possible Split Purchase",
    "SHARED_DETAILS": "Shared Supplier Details",
    "ROUND_PAYMENTS": "Repeated Round-Amount Payments",
    "PAYMENT_TIMING": "Unusual Payment Timing",
    "TX_FREQUENCY": "Unusual Transaction Frequency",
    "OVERPAYMENT": "Overpayment",
    "PO_MISMATCH": "Purchase Order Mismatch",
    "REPEATED_AMOUNT": "Repeated Payment Amount",
}
ML_CODE = "ML_ANOMALY"
ML_TITLE = "ML Anomaly (Isolation Forest)"


def short_hash(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:12]


def make_finding(rule_code: str, severity: str, txn, invoice_id, supplier_id, supplier_name,
                 description: str, evidence: dict, key: str) -> dict:
    return {
        "rule_code": rule_code, "alert_type": RULE_TITLES[rule_code], "severity": severity,
        "transaction_id": txn, "invoice_id": invoice_id, "supplier_id": supplier_id,
        "supplier_name": supplier_name, "title": RULE_TITLES[rule_code], "description": description,
        "evidence": json.dumps(evidence, default=str, sort_keys=True), "fingerprint": f"{rule_code}|{key}",
    }


def to_frame(rows: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=FINDING_COLUMNS)
    return df.drop_duplicates("fingerprint").reset_index(drop=True)
