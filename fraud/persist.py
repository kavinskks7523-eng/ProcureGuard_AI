"""Save detection results into the existing fraud_alerts table (Phase 3 schema + Phase 5 columns).

Safety rules
  * Only INSERTs. Existing alerts (and any status an analyst set on them) are never changed or deleted.
  * Each finding has a stable fingerprint, so re-running detection cannot create duplicate alerts.
  * ML anomalies are saved as 'Low' severity alerts with wording that says they are not proof of anything.
"""
from __future__ import annotations

import json
import sqlite3

import pandas as pd

from database.db import get_connection
from fraud.engine import DetectionResult
from fraud.findings import ML_CODE, ML_TITLE, short_hash
from fraud.scoring import score_transactions

ML_NOTE = ("Statistical outlier compared with other transactions (Isolation Forest). This is NOT evidence of fraud; "
           "it only nominates the transaction for review.")


def alert_id(fingerprint: str) -> str:
    return "FA-" + short_hash(fingerprint).upper()


def _ml_flagged(res: DetectionResult) -> dict:
    """transaction_id -> evidence for transactions flagged by the ML model (used for the separate ML score line)."""
    if not res.ml.ran:
        return {}
    n = len(res.ml.scores)
    f = res.ml.scores[res.ml.scores["flagged"]]
    return {tid: {"rank": int(r.score_rank), "of": n} for tid, r in f.iterrows()}


def _ml_rows(res: DetectionResult) -> list[tuple]:
    ctx = res.ml_with_context()
    rows = []
    if ctx.empty:
        return rows
    for r in ctx[ctx["flagged"]].itertuples():
        fp = f"{ML_CODE}|{r.transaction_id}"
        desc = (f"{ML_NOTE} Anomaly score {r.anomaly_score:.3f}, rank {r.score_rank} of {len(ctx)}. "
                f"Most unusual inputs: {r.top_factors or 'n/a'}.")
        ev = {"anomaly_score": round(float(r.anomaly_score), 4), "rank": int(r.score_rank), "of": int(len(ctx)),
              "top_factors": r.top_factors, "rule_findings_on_same_transaction": int(r.rule_findings)}
        rows.append((alert_id(fp), r.transaction_id, ML_TITLE, "Low", desc, "ml", ML_CODE, json.dumps(ev), fp))
    return rows


def save_results(res: DetectionResult, username: str) -> dict:
    rows = []
    for f in res.rule_findings.itertuples():
        rows.append((alert_id(f.fingerprint), f.transaction_id, f.alert_type, f.severity, f.description,
                     "rule", f.rule_code, f.evidence, f.fingerprint))
    ml_rows = _ml_rows(res)
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO detection_runs (run_by, config_json, n_transactions, n_rule_findings, n_ml_flagged, new_alerts, "
            "model_status, model_trained_at, model_n_samples) VALUES (?,?,?,?,?,?,?,?,?)",
            (username, json.dumps(res.config.to_dict()), res.n_transactions, len(res.rule_findings), len(ml_rows), 0,
             res.ml.status, res.ml.meta.get("trained_at"), res.ml.meta.get("n_samples")))
        run_id = cur.lastrowid
        new_rule = new_ml = 0
        for src, batch in (("rule", rows), ("ml", ml_rows)):
            for aid, txn, typ, sev, desc, source, code, ev, fp in batch:
                c = conn.execute(
                    "INSERT OR IGNORE INTO fraud_alerts (alert_id, transaction_id, alert_type, severity, description, "
                    "source, rule_code, evidence, fingerprint, run_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (aid, txn, typ, sev, desc, source, code, ev, fp, run_id))
                if src == "rule":
                    new_rule += c.rowcount
                else:
                    new_ml += c.rowcount
        if res.ml.ran:
            conn.executemany(
                "INSERT OR REPLACE INTO ml_anomaly_scores (run_id, transaction_id, anomaly_score, score_rank, flagged, top_factors) "
                "VALUES (?,?,?,?,?,?)",
                [(run_id, tid, float(r.anomaly_score), int(r.score_rank), int(r.flagged), r.top_factors)
                 for tid, r in res.ml.scores.iterrows()])
        scores = score_transactions(res.rule_findings, res.features.index, res.config, _ml_flagged(res))
        conn.executemany("INSERT OR REPLACE INTO transaction_risk (transaction_id, run_id, risk_score, risk_category, breakdown, explanation) "
                         "VALUES (?,?,?,?,?,?)",
                         [(tid, run_id, float(r.risk_score), r.risk_category, r.breakdown, r.explanation) for tid, r in scores.iterrows()])
        conn.executemany("UPDATE transactions SET risk_score=?, risk_category=?, scored_at=CURRENT_TIMESTAMP WHERE transaction_id=?",
                         [(float(r.risk_score), r.risk_category, tid) for tid, r in scores.iterrows()])
        conn.execute("UPDATE detection_runs SET new_alerts=? WHERE run_id=?", (new_rule + new_ml, run_id))
        conn.execute(
            "INSERT INTO audit_log (username, action, entity_type, entity_id, details) VALUES (?,?,?,?,?)",
            (username, "RUN_DETECTION", "detection_run", str(run_id),
             f"rule findings {len(rows)} ({new_rule} new), ML flagged {len(ml_rows)} ({new_ml} new)"))
    return {"run_id": run_id, "scored": len(scores), "new_rule_alerts": new_rule, "new_ml_alerts": new_ml,
            "existing_rule_alerts": len(rows) - new_rule, "existing_ml_alerts": len(ml_rows) - new_ml}


def last_run() -> dict | None:
    with get_connection() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute("SELECT * FROM detection_runs ORDER BY run_id DESC LIMIT 1").fetchone()
    return dict(r) if r else None


def alert_detail(alert_id_: str) -> dict | None:
    with get_connection() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute("SELECT alert_id, alert_type, severity, description, source, rule_code, evidence, status, "
                         "created_at FROM fraud_alerts WHERE alert_id=?", (alert_id_,)).fetchone()
    return dict(r) if r else None


def _current_fingerprints(res: DetectionResult) -> set[str]:
    return set(res.rule_findings["fingerprint"]) | {r[8] for r in _ml_rows(res)}


def stale_alerts(res: DetectionResult) -> pd.DataFrame:
    """Open automatic alerts that the CURRENT run no longer produces (data changed, or a threshold was relaxed)."""
    with get_connection() as conn:
        df = pd.read_sql_query("SELECT alert_id, alert_type, severity, source, description, fingerprint, created_at FROM fraud_alerts "
                               "WHERE fingerprint IS NOT NULL AND status='Open'", conn)
    return df[~df["fingerprint"].isin(_current_fingerprints(res))].drop(columns="fingerprint").reset_index(drop=True)


def dismiss_stale(res: DetectionResult, username: str) -> int:
    """Only on explicit request: close stale OPEN automatic alerts (status Closed, with review history; never deleted)."""
    ids = stale_alerts(res)["alert_id"].tolist()
    note = "No longer produced by the latest detection run (data or settings changed)."
    with get_connection() as conn:
        for aid in ids:
            c = conn.execute("UPDATE fraud_alerts SET status='Closed', resolved_at=CURRENT_TIMESTAMP, reviewed_at=CURRENT_TIMESTAMP, "
                             "reviewed_by='system: no longer detected' WHERE alert_id=? AND status='Open'", (aid,))
            if c.rowcount:
                conn.execute("INSERT INTO alert_review_history (alert_id, action, old_status, new_status, notes, reviewer, reviewer_role) "
                             "VALUES (?,?,?,?,?,?,?)", (aid, "STATUS_CHANGE", "Open", "Closed", note, username, "system"))
                conn.execute("INSERT INTO audit_log (username, action, entity_type, entity_id, old_value, new_value, details) "
                             "VALUES (?,?,?,?,?,?,?)", (username, "CLOSE_STALE_ALERT", "fraud_alert", aid, "Open", "Closed", note))
    return len(ids)
