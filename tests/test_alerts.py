"""Phase 6 tests: risk scoring, new rules, alert creation, review workflow, history, filters, dashboard, migration."""
import dataclasses
import json
import re
import sqlite3

import pandas as pd
import pytest
import streamlit as st

from database.db import MIGRATIONS, get_connection, init_db
from fraud import DetectionConfig, run_detection, save_results
from fraud.data import Bundle, load_bundle
from fraud.review import ReviewError, add_note, can_review, change_status, history
from fraud.rules import rule_overpayment, rule_po_mismatch, rule_repeated_amount, run_rules
from fraud.scoring import category, score_transactions
from services.alerts import get_alert_frame, recent_suspicious, summary, transaction_risk
from tests.test_data_import import db, go, login, md  # noqa: F401
from tests.test_fraud import CFG, fdb  # noqa: F401
from tests.test_history import loaded  # noqa: F401

ADMIN = {"username": "admin", "role": "admin"}
VIEWER = {"username": "visitor", "role": "viewer"}


def kpis(at):
    return re.findall(r'pg-kpi-value">([^<]+)<', md(at))


@pytest.fixture
def saved(fdb, tmp_path):
    st.cache_data.clear()
    res = run_detection(CFG, model_dir=tmp_path)
    save_results(res, "admin")
    st.cache_data.clear()
    return res


def first_alert(where="1=1"):
    with get_connection() as c:
        return c.execute(f"SELECT alert_id FROM fraud_alerts WHERE {where} ORDER BY alert_id LIMIT 1").fetchone()[0]


# ------------------------------------------------------------------ risk score and categories
def f_row(tid, code, sev, ev=None):
    return {"transaction_id": tid, "rule_code": code, "severity": sev, "evidence": json.dumps(ev or {})}


def test_category_thresholds_are_0_39_40_69_70_100():
    c = DetectionConfig()
    assert [category(x, c) for x in (0, 39, 39.9, 40, 69, 69.9, 70, 100)] == ["Low", "Low", "Low", "Medium", "Medium", "Medium", "High", "High"]
    assert (c.score_medium_at, c.score_high_at) == (40, 70)


def test_score_uses_highest_severity_per_rule_adds_rules_caps_at_100_and_is_deterministic():
    f = pd.DataFrame([f_row("T1", "HIGH_PRICE", "Medium"), f_row("T1", "HIGH_PRICE", "High"), f_row("T1", "OVERPAYMENT", "Medium"),
                      f_row("T2", "A", "High"), f_row("T2", "B", "High"), f_row("T2", "C", "High")])
    a = score_transactions(f, ["T1", "T2", "T3"], DetectionConfig())
    b = score_transactions(f, ["T1", "T2", "T3"], DetectionConfig())
    pd.testing.assert_frame_equal(a, b)                                       # no randomness
    assert list(a["risk_score"]) == [60.0, 100.0, 0.0] and list(a["risk_category"]) == ["Medium", "High", "Low"]
    assert [p["points"] for p in json.loads(a.loc["T1", "breakdown"])] == [40, 20]


def test_ml_flag_adds_separate_configurable_points_and_is_labelled_unconfirmed():
    f = pd.DataFrame([f_row("T1", "OVERPAYMENT", "High", {"excess": 5, "excess_pct": 12.0})])
    s = score_transactions(f, ["T1"], DetectionConfig(), {"T1": {"rank": 1, "of": 40}})
    assert s.loc["T1", "risk_score"] == 50
    b = json.loads(s.loc["T1", "breakdown"])
    assert b[-1]["rule_code"] == "ML_ANOMALY" and "unconfirmed" in b[-1]["indicator"]
    off = score_transactions(f, ["T1"], dataclasses.replace(DetectionConfig(), score_points_ml=0), {"T1": {"rank": 1, "of": 40}})
    assert off.loc["T1", "risk_score"] == 40


def test_custom_weights_and_thresholds_change_results():
    f = pd.DataFrame([f_row("T1", "X", "High")])
    c = dataclasses.replace(DetectionConfig(), score_points_high=75)
    assert score_transactions(f, ["T1"], c).loc["T1", "risk_category"] == "High"
    assert score_transactions(f, ["T1"], DetectionConfig()).loc["T1", "risk_category"] == "Medium"


def test_explanation_only_mentions_matched_indicators_and_never_claims_fraud():
    f = pd.DataFrame([f_row("T1", "HIGH_PRICE", "High", {"pct_above": 60, "unit_price": 105, "baseline_median": 62})])
    e = score_transactions(f, ["T1", "T2"], DetectionConfig())
    t1, t2 = e.loc["T1", "explanation"], e.loc["T2", "explanation"]
    assert "60.0% above the median" in t1 and "invoice number" not in t1 and "not confirmed fraud" in t1
    assert t1.startswith("Medium-risk") and "No suspicious indicators" in t2
    assert not re.search(r"is fraud|fraudulent|proves|committed", t1 + t2, re.I)


# ------------------------------------------------------------------ new indicators
def test_overpayment_and_po_mismatch_fire_on_history_examples(loaded):
    f = run_rules(load_bundle(), CFG)
    assert "EX-INV-107" in set(f[f.rule_code == "OVERPAYMENT"]["invoice_id"])
    po = f[f.rule_code == "PO_MISMATCH"]
    assert "EX-INV-114" in set(po["invoice_id"]) and po["evidence"].str.contains("invoice_before_po").any()
    assert not f["description"].str.contains("is fraud|fraudulent", case=False).any()


def test_repeated_amount_needs_the_configured_count():
    def pays(n):
        return pd.DataFrame({"payment_id": [f"P{i}" for i in range(n)], "invoice_id": [f"I{i}" for i in range(n)], "amount": 500.0,
                             "supplier_id": "S", "supplier_name": "S", "completed": True, "transaction_id": [f"T{i}" for i in range(n)]})
    e = pd.DataFrame()
    assert len(rule_repeated_amount(Bundle(e, e, e, pays(2)), DetectionConfig())) == 0
    assert len(rule_repeated_amount(Bundle(e, e, e, pays(3)), DetectionConfig())) == 3
    assert len(rule_repeated_amount(Bundle(e, e, e, pays(3)), DetectionConfig(repeated_min_count=4))) == 0


# ------------------------------------------------------------------ alert creation and duplicate prevention
def test_saved_alerts_have_stored_scores_breakdown_and_explanations(saved):
    with get_connection() as c:
        n_alerts = c.execute("SELECT COUNT(*) FROM fraud_alerts").fetchone()[0]
        txns = {r[0] for r in c.execute("SELECT DISTINCT transaction_id FROM fraud_alerts")}
        assert n_alerts == len(saved.rule_findings) + int(saved.ml.scores["flagged"].sum())
        assert c.execute("SELECT COUNT(*) FROM transaction_risk").fetchone()[0] == saved.n_transactions
        mismatches = c.execute("SELECT COUNT(*) FROM transaction_risk r JOIN transactions t USING(transaction_id) "
                               "WHERE r.risk_score != t.risk_score OR r.risk_category != t.risk_category").fetchone()[0]
        assert mismatches == 0
    for tid in txns:
        tr = transaction_risk(tid)
        assert tr and tr["risk_score"] > 0 and tr["breakdown"] and "not confirmed fraud" in tr["explanation"]


def test_resaving_creates_no_duplicates_and_keeps_review_status(saved, tmp_path):
    aid = first_alert()
    change_status(aid, "Under Review", "", ADMIN)
    n = get_alert_frame().shape[0]
    s = save_results(run_detection(CFG, model_dir=tmp_path), "admin")
    st.cache_data.clear()
    assert s["new_rule_alerts"] == 0 and s["new_ml_alerts"] == 0 and get_alert_frame().shape[0] == n
    assert get_alert_frame().set_index("alert_id").loc[aid, "status"] == "Under Review"
    assert get_alert_frame()["alert_id"].is_unique


# ------------------------------------------------------------------ review workflow and history
def test_status_changes_record_reviewer_timestamp_history_and_audit(saved):
    aid = first_alert()
    change_status(aid, "Under Review", "checking supplier file", ADMIN)
    change_status(aid, "Resolved", "invoice confirmed legitimate", {"username": "rev1", "role": "reviewer"})
    with get_connection() as c:
        r = c.execute("SELECT status, reviewed_by, reviewed_at, resolved_at FROM fraud_alerts WHERE alert_id=?", (aid,)).fetchone()
        assert tuple(r)[:2] == ("Resolved", "rev1") and r[2] and r[3]
        assert c.execute("SELECT COUNT(*) FROM audit_log WHERE action='REVIEW_ALERT' AND entity_id=?", (aid,)).fetchone()[0] == 2
    h = history(aid)
    assert list(h["new_status"]) == ["Resolved", "Under Review"] and list(h["reviewer"]) == ["rev1", "admin"]
    assert list(h["old_status"]) == ["Under Review", "Open"] and h["reviewed_at"].notna().all()
    change_status(aid, "Open", "reopened for audit", ADMIN)                        # reopen clears the resolved time
    with get_connection() as c:
        assert c.execute("SELECT resolved_at FROM fraud_alerts WHERE alert_id=?", (aid,)).fetchone()[0] is None


def test_false_positive_and_notes(saved):
    aid = first_alert()
    add_note(aid, "called the supplier", ADMIN)
    change_status(aid, "False Positive", "price rise was a contract change", ADMIN)
    h = history(aid)
    assert list(h["action"]) == ["STATUS_CHANGE", "NOTE"] and h.iloc[1]["notes"] == "called the supplier"


def test_review_rules_are_enforced(saved):
    aid = first_alert()
    with pytest.raises(ReviewError):
        change_status(aid, "Resolved", "  ", ADMIN)                               # note required
    with pytest.raises(ReviewError):
        change_status(aid, "False Positive", "", ADMIN)
    with pytest.raises(ReviewError):
        change_status(aid, "Open", "", ADMIN)                                      # already Open
    with pytest.raises(ReviewError):
        change_status(aid, "Closed", "x", ADMIN)                                   # Closed is system-only
    with pytest.raises(ReviewError):
        change_status("NOPE", "Under Review", "", ADMIN)
    with pytest.raises(ReviewError):
        change_status(aid, "Under Review", "", VIEWER)                             # not authorised
    with pytest.raises(ReviewError):
        add_note(aid, "x", None)
    assert can_review(ADMIN) and can_review({"username": "r", "role": "Reviewer"}) and not can_review(VIEWER) and not can_review(None)
    assert history(aid).empty


def test_alerts_and_audit_records_cannot_be_deleted_or_history_edited(saved):
    aid = first_alert()
    change_status(aid, "Under Review", "", ADMIN)
    with get_connection() as c:
        for sql in ("DELETE FROM fraud_alerts", f"DELETE FROM fraud_alerts WHERE alert_id='{aid}'", "DELETE FROM alert_review_history",
                    "UPDATE alert_review_history SET notes='tampered'", "DELETE FROM audit_log"):
            with pytest.raises(sqlite3.IntegrityError):
                c.execute(sql)
    assert len(history(aid)) == 1


# ------------------------------------------------------------------ migration safety
def test_migration_7_preserves_alerts_and_maps_old_statuses(tmp_path, monkeypatch):
    path = tmp_path / "v6.db"
    monkeypatch.setenv("PROCUREGUARD_DB_PATH", str(path))
    conn = sqlite3.connect(path)
    for v, m in MIGRATIONS[:6]:
        (m(conn) if callable(m) else conn.executescript(m))
    conn.execute("PRAGMA user_version=6")
    conn.execute("INSERT INTO suppliers(supplier_id, supplier_name) VALUES('S1','Keep Me')")
    conn.execute("INSERT INTO purchase_orders(po_id, product, quantity, unit_price, department, approval_date) VALUES('P1','Pen',1,1,'Ops','2026-01-01')")
    conn.execute("INSERT INTO invoices(invoice_id, invoice_number, supplier_id, invoice_date, amount, po_id) VALUES('I1','N1','S1','2026-01-02',5,'P1')")
    conn.execute("INSERT INTO transactions(transaction_id, invoice_id, po_id, supplier_id, txn_date, amount) VALUES('T1','I1','P1','S1','2026-01-02',5)")
    for i, stt in enumerate(["Open", "Investigating", "Resolved", "Dismissed"]):
        conn.execute("INSERT INTO fraud_alerts(alert_id, transaction_id, alert_type, severity, status, description) VALUES(?,?,?,?,?,?)",
                     (f"A{i}", "T1", "Duplicate Invoice", "High", stt, f"kept {i}"))
    conn.commit(); conn.close()
    init_db()
    with get_connection() as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == 8
        rows = dict(c.execute("SELECT alert_id, status FROM fraud_alerts").fetchall())
        assert rows == {"A0": "Open", "A1": "Under Review", "A2": "Resolved", "A3": "Closed"}
        assert c.execute("SELECT description FROM fraud_alerts WHERE alert_id='A1'").fetchone()[0] == "kept 1"
        assert c.execute("SELECT supplier_name FROM suppliers").fetchone()[0] == "Keep Me"
        MIGRATIONS[6][1](c)                                                         # rerunnable
        assert c.execute("SELECT COUNT(*) FROM fraud_alerts").fetchone()[0] == 4
        names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
        assert {"trg_no_delete_alerts", "trg_no_delete_audit_log", "trg_no_update_review_history"} <= names


# ------------------------------------------------------------------ page: filters, search, evidence, review
def test_alert_page_filters_and_search(saved):
    df = get_alert_frame()
    assert df["risk_category"].isin(["High", "Medium", "Low"]).all()
    at = go(login(), "Fraud Alerts")
    assert not at.exception and kpis(at)[0] == f"{len(df):,}"
    for cat in ("High", "Medium", "Low"):
        at.multiselect(key="fa_sev").set_value([cat]).run()
        want = int((df["risk_category"] == cat).sum())
        assert not at.exception and (kpis(at)[0] == f"{want:,}" if want else any("No alerts match" in i.value for i in at.info))
    at.multiselect(key="fa_sev").set_value(["High", "Medium", "Low", "Unscored"]).run()
    sup = df["supplier_name"].iloc[0]
    at.multiselect(key="fa_supplier").set_value([sup]).run()
    assert kpis(at)[0] == f"{int((df.supplier_name == sup).sum()):,}"
    at.multiselect(key="fa_supplier").set_value([]).run()
    at.multiselect(key="fa_status").set_value(["Resolved"]).run()
    assert any("No alerts match" in i.value for i in at.info)
    at.multiselect(key="fa_status").set_value(["Open", "Under Review", "Resolved", "False Positive", "Closed"]).run()
    at.text_input(key="fa_search").set_value(df["alert_id"].iloc[0]).run()
    assert kpis(at)[0] == "1" and not at.exception
    assert any("demonstration thresholds" in c.value for c in at.caption)


def test_review_through_the_page_updates_status_history_and_dashboard(saved):
    df = get_alert_frame()
    aid = df["alert_id"].iloc[0]
    at = go(login(), "Fraud Alerts")
    at.selectbox(key="fa_detail").set_value(aid).run()
    assert not at.exception and "Why was this alert generated?" in md(at) and "not confirmed fraud" in md(at).lower()
    at.button(key="ra_resolved").click().run()                                       # no note -> refused
    assert any("note is required" in e.value for e in at.error) and history(aid).empty
    at.text_area(key="ra_notes_0").set_value("verified against contract").run()
    at.button(key="ra_resolved").click().run()
    assert not at.exception and any("marked Resolved" in s.value for s in at.success)
    with get_connection() as c:
        assert c.execute("SELECT status, reviewed_by FROM fraud_alerts WHERE alert_id=?", (aid,)).fetchone()[:] == ("Resolved", "admin")
    assert history(aid).iloc[0]["notes"] == "verified against contract"


def test_viewer_role_sees_alert_but_cannot_review(saved):
    login()                                                                          # first login creates the admin row
    with get_connection() as c:
        c.execute("UPDATE users SET role='viewer'")
    at = go(login(), "Fraud Alerts")
    at.selectbox(key="fa_detail").set_value(get_alert_frame()["alert_id"].iloc[0]).run()
    assert not at.exception and any("Only an administrator or reviewer" in i.value for i in at.info)
    assert not [b for b in at.button if b.key in ("ra_resolved", "ra_under_review")]


# ------------------------------------------------------------------ dashboard integration, no double counting
def test_summary_counts_each_alert_once():
    df = pd.DataFrame({"alert_id": ["A", "A", "B", "C"], "transaction_id": ["T1", "T1", "T1", "T2"],
                       "risk_category": ["High", "High", "High", "Low"], "status": ["Open", "Open", "Under Review", "Resolved"]})
    s = summary(df)
    assert s == {"total": 3, "High": 2, "Medium": 0, "Low": 1, "Unscored": 0, "pending": 2, "suspicious_transactions": 2}


def test_dashboard_shows_alert_counts_matching_the_database(saved):
    df = get_alert_frame()
    s = summary(df)
    assert s["High"] + s["Medium"] + s["Low"] + s["Unscored"] == s["total"] == len(df)
    at = go(login(), "Overview")
    assert not at.exception and "Fraud alert management" in md(at) and "Recently detected suspicious transactions" in md(at)
    assert {f"{s['total']:,}", f"{s['High']:,}", f"{s['pending']:,}"} <= set(kpis(at))
    rs = recent_suspicious(df, 50)
    assert rs["transaction_id"].is_unique and len(rs) == s["suspicious_transactions"]
    aid = df["alert_id"].iloc[0]
    change_status(aid, "Resolved", "checked", ADMIN)
    st.cache_data.clear()
    at = go(login(), "Overview")
    assert f"{s['pending'] - 1:,}" in kpis(at)


def test_dashboard_in_demo_mode_still_works(db):
    at = go(login(), "Overview")
    assert not at.exception and "Fraud alert management" in md(at) and "DEMO DATA" in md(at)
