"""Detection Engine panel (Phase 5), shown as a tab on the Fraud Alerts page. Database records only."""
from __future__ import annotations

import streamlit as st

from components.charts import anomaly_score_chart, rule_counts_chart
from components.header import section_title
from components.kpi import kpi_row
from components.tables import show_table
from config.settings import COLORS, RISK_COLORS
from fraud import run_detection, save_results
from fraud.config import ACCURACY_TEXT, DEMO_LABEL
from fraud.features import FEATURE_DOC
from fraud.persist import dismiss_stale, last_run, stale_alerts
from fraud.settings_store import load_config
from fraud.rules import RULES
from services.data_provider import has_real_data

RULE_HELP = {
    "DUPLICATE_INVOICE": "Same invoice number (ignoring case/punctuation), or same supplier + amount within a few days.",
    "HIGH_PRICE": "PO unit price well above the median of earlier purchases of the same product.",
    "SPLIT_PURCHASE": "Several invoices each below the approval limit that together reach it (same supplier + department).",
    "SHARED_DETAILS": "Different suppliers with the same bank account, contact e-mail or phone.",
    "ROUND_PAYMENTS": "A supplier mostly paid in round amounts (multiples of the round base).",
    "PAYMENT_TIMING": "Paid before the invoice date, on a weekend, or with an unusual delay.",
    "TX_FREQUENCY": "Many invoices from one supplier within a short window.",
    "OVERPAYMENT": "Completed payments exceed the invoice amount (beyond a small tolerance).",
    "PO_MISMATCH": "Invoices total more than the purchase order value, or an invoice is dated before its PO was approved.",
    "REPEATED_AMOUNT": "The identical payment amount paid several times to one supplier.",
}
ML_EXPLAINER = """
**Inputs:** one row per transaction with 15 numeric features (amount, price vs product history, days PO→invoice,
days to payment, supplier activity, …). **Missing values** (e.g. unpaid invoices have no payment delay) are filled with the
median, and `has_payment` records that the value was missing.
**Model:** Isolation Forest, unsupervised: it scores how easy each transaction is to isolate from the others.
**Output:** an *anomaly score* (higher = more unusual) and a rank; the top share you choose is flagged for review.
**Not:** a fraud probability. There are no labelled fraud cases, so **no accuracy is reported or claimed**.
A flagged transaction may be perfectly legitimate. The model is saved in `models/` and reloaded while compatible.
"""


def render_detection_engine(username: str) -> None:
    if not has_real_data():
        st.info("The detection engine needs imported records. Upload Suppliers, Purchase Orders, Invoices and "
                "Payments on the **Data Upload** page first.")
        return
    st.caption("Runs only on records stored in the database. Findings are **indicators for human review, not proof of fraud**.")
    with st.expander("Rule-based detection (10 rules)"):
        for k in RULES:
            st.markdown(f"- **{k.replace('_', ' ').title()}**: {RULE_HELP[k]}")
    with st.expander("Machine-learning anomaly detection: inputs, outputs, limits"):
        st.markdown(ML_EXPLAINER)
        st.dataframe([{"feature": k, "meaning": v} for k, v in FEATURE_DOC.items()], hide_index=True, width="stretch")

    cfg = load_config()
    st.info(f"{DEMO_LABEL}: thresholds, the ₹{cfg.approval_limit:,.0f} approval limit (placeholder) and risk-score weights come from "
            "the **Detection Settings** tab.")
    retrain = st.checkbox("Force retraining the saved model", key="de_retrain")

    if st.button("▶ Run detection", type="primary", key="de_run"):
        with st.spinner("Analysing…"):
            st.session_state["de_result"] = run_detection(cfg, force_retrain=retrain)
            st.session_state.pop("de_saved", None)
    res = st.session_state.get("de_result")
    if res is None:
        lr = last_run()
        if lr:
            st.caption(f"Last saved run: #{lr['run_id']} on {lr['run_at']} by {lr['run_by']}.")
        return

    rf, ml = res.rule_findings, res.ml
    kpi_row([
        {"label": "Transactions analysed", "value": f"{res.n_transactions:,}", "accent": COLORS["navy"]},
        {"label": "Rule findings", "value": f"{len(rf):,}", "subtext": f"{(rf['severity'] == 'High').sum()} high", "accent": RISK_COLORS["High"]},
        {"label": "ML flagged", "value": f"{int(ml.scores['flagged'].sum()) if ml.ran else 0:,}", "subtext": "for review only", "accent": RISK_COLORS["Medium"]},
        {"label": "Model", "value": "Ran" if ml.ran else "Skipped", "subtext": ml.status[:48], "accent": COLORS["blue"]},
    ])
    st.write("")
    t_rules, t_ml = st.tabs(["📏  Rule-based findings", "🤖  ML anomalies (Isolation Forest)"])
    with t_rules:
        st.plotly_chart(rule_counts_chart(rf), width="stretch", key="de_rule_chart", config={"displayModeBar": False})
        pick = st.multiselect("Rule", sorted(rf["alert_type"].unique()), default=sorted(rf["alert_type"].unique()), key="de_rule_pick")
        show_table(rf[rf["alert_type"].isin(pick)][["severity", "alert_type", "invoice_id", "supplier_name", "description"]],
                   {"alert_type": st.column_config.TextColumn("Rule"), "supplier_name": st.column_config.TextColumn("Supplier"),
                    "invoice_id": st.column_config.TextColumn("Invoice"), "description": st.column_config.TextColumn("What matched", width="large")},
                   ["severity"], height=420, key="de_rule_table", empty_message="No rule findings.")
    with t_ml:
        if not ml.ran:
            st.info(f"Machine learning skipped: {ml.status}. The rule-based checks above still ran on all {res.n_transactions} transactions.")
        else:
            m = ml.meta
            st.caption(f"{ml.status.capitalize()}. Trained on {m['n_samples']} transactions at {m['trained_at']} (scikit-learn {m['sklearn_version']}). "
                       f"Model accuracy: {ACCURACY_TEXT}")
            ctx = res.ml_with_context()
            st.plotly_chart(anomaly_score_chart(ctx), width="stretch", key="de_ml_chart", config={"displayModeBar": False})
            show_table(ctx[ctx["flagged"]][["score_rank", "invoice_id", "supplier_name", "amount", "anomaly_score", "rule_findings", "top_factors"]],
                       {"score_rank": st.column_config.NumberColumn("Rank"), "supplier_name": st.column_config.TextColumn("Supplier"),
                        "anomaly_score": st.column_config.NumberColumn("Anomaly score", format="%.3f"),
                        "rule_findings": st.column_config.NumberColumn("Rule findings (same txn)"),
                        "top_factors": st.column_config.TextColumn("Most unusual inputs", width="large")},
                       [], height=320, key="de_ml_table")

    if len(res.unattached):
        with st.expander(f"⚠ {len(res.unattached)} finding(s) could not become alerts (supplier has no invoices yet)"):
            show_table(res.unattached[["severity", "alert_type", "supplier_name", "description"]], {}, ["severity"], height=200, key="de_unattached")
    stale = stale_alerts(res)
    if len(stale):
        with st.expander(f"🕓 {len(stale)} open automatic alert(s) are no longer produced by this run"):
            st.caption("Data or settings changed. They are kept until you decide; dismissing only changes their status and is logged.")
            show_table(stale[["alert_id", "severity", "alert_type", "description"]], {}, ["severity"], height=220, key="de_stale")
            if st.button("Dismiss these stale alerts", key="de_dismiss"):
                n = dismiss_stale(res, username)
                st.cache_data.clear()
                st.success(f"{n} stale alert(s) dismissed (kept in the database, logged in the audit history).")

    section_title("Save", "Adds new alerts and updates each transaction's rule-based risk score. Existing alerts and their status are never changed.")
    if st.button("💾 Save findings as alerts", key="de_save"):
        st.session_state["de_saved"] = save_results(res, username)
        st.cache_data.clear()
    s = st.session_state.get("de_saved")
    if s:
        st.success(f"Run #{s['run_id']} saved: {s['new_rule_alerts']} new rule alerts, {s['new_ml_alerts']} new ML alerts "
                   f"({s['existing_rule_alerts'] + s['existing_ml_alerts']} already existed). Risk scores updated for {s['scored']} transactions.")
