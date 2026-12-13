"""Transparent, deterministic RISK SCORE per transaction (0-100) with a full breakdown and explanation.

Formula: for every rule that matched the transaction take the highest severity of that rule and add its configured points
(initial demonstration values: High 40, Medium 20, Low 8). If the Isolation Forest flagged the transaction, add the configured
ML points (initial value 10) as a separate, clearly marked line. The sum is capped at 100.
Category (initial demonstration thresholds, require real-world validation): 0-39 Low, 40-69 Medium, 70-100 High.
No randomness: the same findings and settings always give the same score. It is NOT a probability of fraud.
"""
from __future__ import annotations

import json

import pandas as pd

from fraud.config import DetectionConfig
from fraud.explain import compose, reason
from fraud.findings import ML_CODE, ML_TITLE, RULE_TITLES


def category(score: float, cfg: DetectionConfig) -> str:
    return "High" if score >= cfg.score_high_at else "Medium" if score >= cfg.score_medium_at else "Low"


def score_transactions(rule_findings: pd.DataFrame, transaction_ids, cfg: DetectionConfig | None = None,
                       ml_flagged: dict | None = None) -> pd.DataFrame:
    """Return risk_score, risk_category, breakdown (JSON) and explanation for every id in ``transaction_ids``.

    ``ml_flagged`` maps transaction_id -> evidence dict (rank, of) for transactions flagged by the ML model."""
    cfg = cfg or DetectionConfig()
    points = {"High": cfg.score_points_high, "Medium": cfg.score_points_medium, "Low": cfg.score_points_low}
    ml_flagged = ml_flagged or {}
    by_txn: dict[str, dict[str, tuple]] = {}
    for f in rule_findings.itertuples():
        cur = by_txn.setdefault(f.transaction_id, {})
        old = cur.get(f.rule_code)
        if old is None or points[f.severity] > points[old[0]]:
            try:
                ev = json.loads(f.evidence)
            except ValueError:
                ev = {}
            cur[f.rule_code] = (f.severity, ev)
    rows = []
    for tid in transaction_ids:
        parts, reasons, total = [], [], 0
        for code, (sev, ev) in by_txn.get(tid, {}).items():
            parts.append({"rule_code": code, "indicator": RULE_TITLES.get(code, code), "severity": sev, "points": points[sev]})
            reasons.append(reason(code, ev))
            total += points[sev]
        if tid in ml_flagged and cfg.score_points_ml:
            parts.append({"rule_code": ML_CODE, "indicator": ML_TITLE + " (unconfirmed)", "severity": "Low", "points": cfg.score_points_ml})
            total += cfg.score_points_ml
        if tid in ml_flagged:
            reasons.append(reason(ML_CODE, ml_flagged[tid]))
        score = float(min(total, 100))
        cat = category(score, cfg)
        rows.append((tid, score, cat, json.dumps(parts), compose(score, cat, reasons)))
    return pd.DataFrame(rows, columns=["transaction_id", "risk_score", "risk_category", "breakdown", "explanation"]).set_index("transaction_id")
