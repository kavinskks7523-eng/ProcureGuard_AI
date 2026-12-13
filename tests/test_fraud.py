"""Phase 5 tests: rules, Isolation Forest, persistence, integration. Uses the FICTIONAL fraud_*_example.csv files."""
import json

import pandas as pd
import pytest

from database.db import get_connection
from fraud import DetectionConfig, run_detection, save_results
from fraud import engine as fengine
from fraud import ml as fml
from fraud.data import load_bundle
from fraud.features import FEATURES, build_features
from fraud.rules import RULES, run_rules
from tests.test_data_import import EXAMPLES, db, do_import, go, login, md  # noqa: F401

CFG = DetectionConfig()      # approval_limit 10,000: the three 4,300 invoices total 12,900


@pytest.fixture
def fdb(db):
    for k in ["suppliers", "purchase_orders", "invoices", "payments"]:
        do_import(k, (EXAMPLES / f"fraud_{k}_example.csv").read_bytes(), f"fraud_{k}.csv")
    return db


def codes(df, code):
    return df[df["rule_code"] == code]


# ------------------------------------------------------------------ rules (separate from ML)
def test_each_of_the_seven_rules_fires_on_the_planted_cases(fdb):
    f = run_rules(load_bundle(), CFG)
    assert {"DUPLICATE_INVOICE", "HIGH_PRICE", "SPLIT_PURCHASE", "SHARED_DETAILS", "ROUND_PAYMENTS", "PAYMENT_TIMING", "TX_FREQUENCY"} <= set(f["rule_code"]) <= set(RULES)
    dup = codes(f, "DUPLICATE_INVOICE")
    assert {"num"} <= {x.split("|")[1] for x in dup["fingerprint"]} and "High" not in set(dup["severity"][dup["description"].str.contains("different suppliers")])
    assert (codes(f, "HIGH_PRICE")["description"].str.contains("Toner")).all()
    assert len(codes(f, "SPLIT_PURCHASE")) == 3
    sh = codes(f, "SHARED_DETAILS")
    assert set(sh["supplier_id"]) == {"EX-FS-05", "EX-FS-06", "EX-FS-07", "EX-FS-08"}
    assert set(sh["severity"][sh["description"].str.contains("bank account")]) == {"High"}
    assert set(codes(f, "ROUND_PAYMENTS")["supplier_id"]) == {"EX-FS-04"}
    t = codes(f, "PAYMENT_TIMING")
    assert t["evidence"].str.contains("paid_before_invoice").any() and t["evidence"].str.contains("weekend").any() \
        and t["evidence"].str.contains("lag_outlier").any()
    assert set(codes(f, "TX_FREQUENCY")["supplier_id"]) == {"EX-FS-03"}


def test_split_rule_respects_the_approval_limit(fdb):
    b = load_bundle()
    assert len(codes(run_rules(b, DetectionConfig(approval_limit=13_000)), "SPLIT_PURCHASE")) == 0   # total now under limit
    assert len(codes(run_rules(b, DetectionConfig(approval_limit=4_000)), "SPLIT_PURCHASE")) == 0    # each invoice is over it


def test_high_price_threshold_is_configurable(fdb):
    b = load_bundle()
    assert len(codes(run_rules(b, DetectionConfig(price_threshold_pct=90)), "HIGH_PRICE")) == 0


def test_findings_never_claim_fraud_and_attach_to_stored_transactions(fdb):
    f = run_rules(load_bundle(), CFG)
    assert not f["description"].str.contains("is fraud|fraudulent|proves|proof of", case=False).any()
    with get_connection() as c:
        stored = {r[0] for r in c.execute("SELECT transaction_id FROM transactions")}
    assert set(f["transaction_id"]) <= stored and f["fingerprint"].is_unique


def test_rules_on_empty_database_return_nothing(db):
    assert run_rules(load_bundle(), CFG).empty


# ------------------------------------------------------------------ machine learning (separate)
def test_ml_skips_when_too_little_data(db, tmp_path):
    do_import("suppliers"); do_import("purchase_orders"); do_import("invoices")      # 10 transactions only
    r = run_detection(CFG, model_dir=tmp_path / "m")
    assert not r.ml.ran and r.ml.status.startswith("skipped") and not (tmp_path / "m" / fml.MODEL_FILE).exists()


def test_features_keep_missing_values_visible_then_model_imputes(fdb):
    X = build_features(load_bundle())
    assert list(X.columns) == FEATURES and len(X) == 51
    assert X["days_to_payment"].isna().sum() == 1 and X["has_payment"].sum() == 50      # the one unpaid invoice
    assert X["price_ratio"].isna().sum() == 7            # products bought once have no price baseline
    assert not X.isin([float("inf"), float("-inf")]).any().any()


def test_ml_trains_saves_reloads_and_ranks_the_planted_outlier_first(fdb, tmp_path):
    r1 = run_detection(CFG, model_dir=tmp_path)
    assert r1.ml.ran and r1.ml.status.startswith("trained")
    assert (tmp_path / fml.MODEL_FILE).exists() and (tmp_path / fml.META_FILE).exists()
    r2 = run_detection(CFG, model_dir=tmp_path)
    assert r2.ml.status == "loaded saved model"
    pd.testing.assert_series_equal(r1.ml.scores["anomaly_score"].sort_index(), r2.ml.scores["anomaly_score"].sort_index())
    s = r1.ml.scores
    assert s.index[0] == "TXN-EX-FINV-051" or s.iloc[0].name.endswith("051")        # the very large unpaid purchase
    assert s["flagged"].sum() == 3 and s["score_rank"].is_unique                    # ceil(5 % of 51)
    assert s.loc[s["flagged"], "top_factors"].str.len().gt(0).all()
    assert "accuracy" not in json.dumps(r1.ml.meta).lower()


def test_ml_retrains_on_tampered_or_mismatched_model(fdb, tmp_path):
    run_detection(CFG, model_dir=tmp_path)
    (tmp_path / fml.MODEL_FILE).write_bytes(b"tampered")
    r = run_detection(CFG, model_dir=tmp_path)
    assert r.ml.status.startswith("retrained") and "checksum" in r.ml.status
    meta = json.loads((tmp_path / fml.META_FILE).read_text()); meta["sklearn_version"] = "0.0"
    (tmp_path / fml.META_FILE).write_text(json.dumps(meta))
    assert "scikit-learn" in run_detection(CFG, model_dir=tmp_path).ml.status
    assert run_detection(CFG, model_dir=tmp_path, force_retrain=True).ml.status.startswith("retrained")


def test_ml_and_rules_are_independent_modules():
    import inspect
    assert "fraud.rules" not in inspect.getsource(fml) and "sklearn" not in inspect.getsource(__import__("fraud.rules", fromlist=["x"]))


# ------------------------------------------------------------------ persistence
def test_save_is_idempotent_and_never_alters_reviewed_alerts(fdb, tmp_path):
    res = run_detection(CFG, model_dir=tmp_path)
    s1 = save_results(res, "admin")
    assert s1["new_rule_alerts"] == len(res.rule_findings) and s1["new_ml_alerts"] == int(res.ml.scores["flagged"].sum())
    with get_connection() as c:
        c.execute("UPDATE fraud_alerts SET status='False Positive', reviewed_by='analyst' WHERE rowid=(SELECT MIN(rowid) FROM fraud_alerts)")
        n = c.execute("SELECT COUNT(*) FROM fraud_alerts").fetchone()[0]
    s2 = save_results(run_detection(CFG, model_dir=tmp_path), "admin")
    assert s2["new_rule_alerts"] == 0 and s2["new_ml_alerts"] == 0
    with get_connection() as c:
        assert c.execute("SELECT COUNT(*) FROM fraud_alerts").fetchone()[0] == n
        assert tuple(c.execute("SELECT status, reviewed_by FROM fraud_alerts WHERE status='False Positive'").fetchone()) == ("False Positive", "analyst")
        assert c.execute("SELECT COUNT(*) FROM detection_runs").fetchone()[0] == 2
        ml_alert = c.execute("SELECT severity, description FROM fraud_alerts WHERE source='ml' LIMIT 1").fetchone()
        assert ml_alert[0] == "Low" and "NOT evidence of fraud" in ml_alert[1]
        assert c.execute("SELECT COUNT(*) FROM audit_log WHERE action='RUN_DETECTION'").fetchone()[0] == 2
        assert c.execute("SELECT COUNT(*) FROM transactions WHERE risk_score IS NULL").fetchone()[0] == 0


# ------------------------------------------------------------------ integration
def test_fraud_alerts_page_engine_tab_runs_and_saves(fdb, tmp_path, monkeypatch):
    monkeypatch.setattr(fengine, "MODEL_DIR", tmp_path)
    at = go(login(), "Fraud Alerts")
    assert not at.exception and len(at.tabs) >= 2
    assert any("No alerts yet" in i.value for i in at.info)                                  # real data, nothing saved yet
    at.button(key="de_run").click().run()
    assert not at.exception and "Rule findings" in md(at)
    at.button(key="de_save").click().run()
    assert not at.exception and any("saved" in s.value for s in at.success)
    at = go(login(), "Fraud Alerts")
    assert at.selectbox(key="fa_detail") and at.multiselect(key="fa_sev") and not at.exception


def test_engine_tab_guides_user_when_database_is_empty(db):
    at = go(login(), "Fraud Alerts")
    assert not at.exception and any("imported records" in i.value or "Upload" in i.value for i in at.info)


# ------------------------------------------------------------------ Phase 5.1: scoring, stale alerts, unattached, memory
from fraud.data import Bundle
from fraud.persist import dismiss_stale, stale_alerts
from fraud.settings_store import is_customised, load_config, reset_config, save_config
from fraud.config import ACCURACY_TEXT, ML_MIN_TRANSACTIONS
from fraud.scoring import score_transactions


def test_round_rule_needs_count_and_share_not_just_any_round_payment():
    def pays(supplier, amounts):
        return pd.DataFrame({"payment_id": [f"{supplier}{i}" for i in range(len(amounts))], "invoice_id": [f"I{supplier}{i}" for i in range(len(amounts))],
                             "amount": amounts, "supplier_id": supplier, "supplier_name": supplier, "completed": True,
                             "transaction_id": [f"T{supplier}{i}" for i in range(len(amounts))]})
    e = pd.DataFrame()
    p = pd.concat([pays("A", [1000, 2000, 3000, 41.5, 77.3]),          # 3 of 5 round (60 %)  -> flagged at default
                   pays("B", [1000, 5000]),                           # only 2 round         -> never flagged
                   pays("C", [1000, 2000, 3000, 10.1, 11.2, 12.3, 13.4, 14.5, 15.6, 16.7])])   # 3 of 10 (30 %) -> not flagged
    b = Bundle(e, e, e, p)
    from fraud.rules import rule_round_payments
    got = {x["supplier_id"] for x in rule_round_payments(b, CFG)}
    assert got == {"A"}
    assert {x["supplier_id"] for x in rule_round_payments(b, DetectionConfig(round_min_share=0.25))} == {"A", "C"}


def test_risk_score_formula_and_categories():
    f = pd.DataFrame({"transaction_id": ["T1", "T1", "T2", "T3", "T3", "T3"],
                      "rule_code": ["DUPLICATE_INVOICE", "DUPLICATE_INVOICE", "HIGH_PRICE", "A", "B", "C"],
                      "severity": ["Medium", "High", "Low", "High", "High", "Medium"], "evidence": ["{}"] * 6})
    s = score_transactions(f, ["T1", "T2", "T3", "T4"])
    assert s.loc["T1", "risk_score"] == 40            # same rule twice counts once, at its highest severity
    assert s.loc["T2", "risk_score"] == 8 and s.loc["T3", "risk_score"] == 100 and s.loc["T4", "risk_score"] == 0
    assert list(s["risk_category"]) == ["Medium", "Low", "High", "Low"]


def test_saving_scores_every_transaction_and_dashboard_shows_it(fdb, tmp_path):
    from services.data_provider import get_transactions
    st_cache_clear()
    assert (get_transactions()["risk_category"] == "Unscored").all()
    save_results(run_detection(CFG, model_dir=tmp_path), "admin")
    st_cache_clear()
    t = get_transactions()
    assert (t["risk_category"] != "Unscored").all() and set(t["risk_category"]) >= {"High", "Low"}
    assert t["risk_score"].between(0, 100).all()


def st_cache_clear():
    import streamlit as st
    st.cache_data.clear()


def test_unattached_findings_are_reported_not_dropped(fdb, tmp_path):
    with get_connection() as c:   # a supplier with no invoices that shares a bank account with an existing one
        c.execute("INSERT INTO suppliers (supplier_id, supplier_name, bank_account_number) "
                  "SELECT 'EX-FS-99', 'No Invoice Supplier', bank_account_number FROM suppliers WHERE supplier_id='EX-FS-07'")
    r = run_detection(CFG, model_dir=tmp_path)
    assert (r.unattached["supplier_id"] == "EX-FS-99").any() and r.rule_findings["transaction_id"].notna().all()
    assert "EX-FS-99" not in set(r.rule_findings["supplier_id"])


def test_stale_alerts_listed_and_dismissed_only_on_request(fdb, tmp_path):
    save_results(run_detection(CFG, model_dir=tmp_path), "admin")
    relaxed = run_detection(DetectionConfig(price_threshold_pct=90), model_dir=tmp_path)       # HIGH_PRICE no longer produced
    stale = stale_alerts(relaxed)
    assert list(stale["alert_type"]) == ["Unusually High Product Price"]
    with get_connection() as c:
        assert c.execute("SELECT status FROM fraud_alerts WHERE alert_id=?", (stale.loc[0, "alert_id"],)).fetchone()[0] == "Open"
    assert dismiss_stale(relaxed, "admin") == 1
    with get_connection() as c:
        row = c.execute("SELECT status, reviewed_by FROM fraud_alerts WHERE alert_id=?", (stale.loc[0, "alert_id"],)).fetchone()
        assert tuple(row) == ("Closed", "system: no longer detected")
        assert c.execute("SELECT COUNT(*) FROM audit_log WHERE action='CLOSE_STALE_ALERT'").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM fraud_alerts WHERE status='Open'").fetchone()[0] > 0   # others untouched
    assert dismiss_stale(relaxed, "admin") == 0


# ------------------------------------------------------------------ Phase 5.2: editable demonstration settings
import dataclasses


def test_defaults_are_the_labelled_demonstration_values(db):
    from config.settings import CURRENCY
    c = load_config()
    assert c.approval_limit == 10_000 and CURRENCY == "₹" and not is_customised()
    assert (c.score_points_high, c.score_points_medium, c.score_points_low, c.score_high_at, c.score_medium_at) == (40, 20, 8, 70, 40)


def test_settings_save_reload_reset_and_audit(db):
    save_config(dataclasses.replace(DetectionConfig(), approval_limit=50_000.0, score_points_high=50), "admin")
    c = load_config()
    assert c.approval_limit == 50_000.0 and c.score_points_high == 50 and is_customised()
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action='UPDATE_SETTINGS'").fetchone()[0] == 1
    reset_config("admin")
    assert load_config().approval_limit == 10_000 and not is_customised()


def test_invalid_settings_are_rejected_and_ml_minimum_cannot_be_lowered(db):
    for bad in (dict(ml_min_samples=ML_MIN_TRANSACTIONS - 1), dict(approval_limit=0), dict(score_points_low=30),
                dict(score_medium_at=70), dict(ml_flag_fraction=0.9)):
        with pytest.raises(ValueError):
            save_config(dataclasses.replace(DetectionConfig(), **bad), "admin")
    assert not is_customised()
    assert DetectionConfig(ml_min_samples=100).validate().ml_min_samples == 100        # may be raised


def test_custom_weights_change_scores(fdb, tmp_path):
    f = run_detection(CFG, model_dir=tmp_path).rule_findings
    ids = ["TXN-EX-FINV-032"]
    base = score_transactions(f, ids, CFG)["risk_score"].iloc[0]
    heavy = score_transactions(f, ids, dataclasses.replace(CFG, score_points_high=60, score_points_medium=30, score_points_low=10))["risk_score"].iloc[0]
    assert base > 0 and heavy > base


def test_rules_keep_running_when_model_cannot_train(fdb, tmp_path):
    r = run_detection(dataclasses.replace(CFG, ml_min_samples=1000), model_dir=tmp_path)      # 51 < 1000 -> ML skipped
    assert not r.ml.ran and r.ml.status.startswith("skipped") and len(r.rule_findings) > 20
    assert not (tmp_path / fml.MODEL_FILE).exists()


def test_saved_settings_drive_the_page_and_accuracy_is_not_measurable(fdb, tmp_path, monkeypatch):
    monkeypatch.setattr(fengine, "MODEL_DIR", tmp_path)
    save_config(dataclasses.replace(DetectionConfig(), approval_limit=13_000.0), "admin")
    at = go(login(), "Fraud Alerts")
    assert not at.exception and len(at.tabs) >= 3
    assert any(ACCURACY_TEXT in i.value for i in at.info) and any("demonstration" in w.value.lower() for w in at.warning)
    at.button(key="de_run").click().run()
    assert not at.exception and at.session_state["de_result"].config.approval_limit == 13_000.0
    assert len(codes(at.session_state["de_result"].rule_findings, "SPLIT_PURCHASE")) == 0     # 3 x 4,300 = 12,900 < 13,000
    assert any(ACCURACY_TEXT in m.value for m in at.caption)


def test_settings_form_saves_through_the_ui(fdb):
    at = go(login(), "Fraud Alerts")
    at.number_input(key="ds_approval_limit").set_value(20_000.0)
    next(b for b in at.button if "Save settings" in (b.label or "")).click().run()
    assert not at.exception and any("Settings saved" in x.value for x in at.success)
    assert load_config().approval_limit == 20_000.0
    # invalid combination is refused with a message and nothing is stored
    at.number_input(key="ds_score_medium_at").set_value(99)
    next(b for b in at.button if "Save settings" in (b.label or "")).click().run()
    assert any("Not saved" in e.value for e in at.error) and load_config().score_medium_at == 40
