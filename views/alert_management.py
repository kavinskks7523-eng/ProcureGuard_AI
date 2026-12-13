"""Alert list, filters, evidence and review workflow (Phase 6). Used by the Fraud Alerts page."""
from __future__ import annotations

import json

import pandas as pd
import streamlit as st

from components.filters import apply_search, date_range_filter, filter_by_date, search_box
from components.header import section_title
from components.kpi import kpi_row
from components.tables import show_table
from config.settings import COLORS, CURRENCY, RISK_COLORS, RISK_ORDER_ALL
from fraud.review import REVIEW_ACTIONS, STATUSES, ReviewError, add_note, can_review, change_status, history
from fraud.settings_store import load_config
from services.alerts import alert_row, get_alert_frame, summary, transaction_risk
from services.data_provider import has_real_data, is_demo
from services.export import to_csv_bytes

LIST_COLS = ["alert_id", "invoice_number", "transaction_id", "supplier_name", "amount", "risk_score", "risk_category",
             "indicators", "date", "status"]
CONFIG = {
    "alert_id": st.column_config.TextColumn("Alert ID", width="small"),
    "invoice_number": st.column_config.TextColumn("Invoice"),
    "transaction_id": st.column_config.TextColumn("Transaction"),
    "supplier_name": st.column_config.TextColumn("Supplier"),
    "amount": st.column_config.NumberColumn("Amount", format=f"{CURRENCY}%.2f"),
    "risk_score": st.column_config.ProgressColumn("Risk Score", min_value=0, max_value=100, format="%.0f", width="small"),
    "risk_category": st.column_config.TextColumn("Risk Category", width="small"),
    "indicators": st.column_config.TextColumn("Detected Indicators", width="large"),
    "date": st.column_config.DateColumn("Created", format="YYYY-MM-DD"),
    "status": st.column_config.TextColumn("Review Status", width="small"),
}
BUTTONS = {"Under Review": "ra_under_review", "Resolved": "ra_resolved", "False Positive": "ra_false_positive", "Open": "ra_reopen"}
BUTTON_LABEL = {"Under Review": "Mark Under Review", "Resolved": "Mark Resolved", "False Positive": "Mark False Positive", "Open": "Reopen"}


def risk_legend() -> None:
    c = load_config()
    st.caption(f"Risk score 0–100 from rule results (not random). Categories: Low 0–{c.score_medium_at - 1}, Medium "
               f"{c.score_medium_at}–{c.score_high_at - 1}, High {c.score_high_at}–100. **Initial demonstration thresholds; they require "
               "real-world validation.** Indicators are suspicious signs for review, **not confirmed fraud**.")


def render_alert_management(user: dict | None) -> None:
    df = get_alert_frame()
    risk_legend()
    if df.empty:
        st.info("No alerts yet. Open the **Detection Engine** tab, run detection and save the findings as alerts."
                if has_real_data() else "No alerts to show.")
        return

    c1, c2, c3 = st.columns(3)
    with c1:
        start, end = date_range_filter(df, key="fa", label="Alert created")
    with c2:
        risk = st.multiselect("Risk category", RISK_ORDER_ALL, default=RISK_ORDER_ALL, key="fa_sev")
    with c3:
        stat = st.multiselect("Review status", STATUSES, default=STATUSES, key="fa_status")
    sup = st.multiselect("Supplier", sorted(df["supplier_name"].unique()), key="fa_supplier", placeholder="All suppliers")
    q = search_box("fa", "Search by alert ID, invoice, transaction, supplier, indicator…")

    view = filter_by_date(df, start, end)
    view = view[view["risk_category"].isin(risk) & view["status"].isin(stat)]
    if sup:
        view = view[view["supplier_name"].isin(sup)]
    view = apply_search(view, q, ["alert_id", "transaction_id", "invoice_number", "supplier_name", "indicators", "alert_type"])
    view = view.sort_values(["risk_score", "created_at"], ascending=[False, False], na_position="last").reset_index(drop=True)

    s = summary(view)
    kpi_row([
        {"label": "Alerts shown", "value": f"{s['total']:,}", "subtext": f"{s['suspicious_transactions']:,} transactions", "accent": COLORS["navy"]},
        {"label": "High risk", "value": f"{s['High']:,}", "accent": RISK_COLORS["High"]},
        {"label": "Medium risk", "value": f"{s['Medium']:,}", "accent": RISK_COLORS["Medium"]},
        {"label": "Pending review", "value": f"{s['pending']:,}", "subtext": "Open or Under Review", "accent": COLORS["blue"]},
    ])
    st.write("")
    show_table(view[LIST_COLS], CONFIG, ["risk_category", "status"], height=420, key="fa_table",
               empty_message="No alerts match the current filters.")
    if view.empty:
        return
    st.download_button("⬇️  Download these alerts (CSV)", to_csv_bytes(view[LIST_COLS]), "alerts.csv", "text/csv", key="fa_dl")

    section_title("Alert details and review")
    labels = {r.alert_id: f"{r.alert_id} · {r.alert_type} · {r.supplier_name} · {r.risk_category}" for r in view.itertuples()}
    sel = st.selectbox("Open an alert", list(labels), format_func=labels.get, key="fa_detail")
    if is_demo():
        st.info("These are demonstration alerts: evidence and review are available for alerts stored in the database.")
        return
    _detail(df, sel, user)


def _detail(df: pd.DataFrame, alert_id: str, user: dict | None) -> None:
    a = alert_row(alert_id)
    row = df[df["alert_id"] == alert_id].iloc[0]
    if a is None:
        return
    flash = st.session_state.pop("ra_flash", None)
    if flash:
        st.success(flash)
    tr = transaction_risk(row["transaction_id"])

    kpi_row([
        {"label": "Risk score", "value": f"{row['risk_score']:.0f} / 100" if pd.notna(row["risk_score"]) else "Unscored",
         "subtext": f"{row['risk_category']} risk", "accent": RISK_COLORS.get(row["risk_category"], COLORS["navy"])},
        {"label": "Review status", "value": row["status"], "subtext": f"by {row['reviewed_by']}" if row["reviewed_by"] else "not reviewed yet",
         "accent": COLORS["blue"]},
        {"label": "Amount", "value": f"{CURRENCY}{row['amount']:,.2f}", "subtext": f"{row['supplier_name']}", "accent": COLORS["navy"]},
    ])
    st.write("")
    section_title("Why was this alert generated?", "Built only from stored evidence")
    st.write(tr["explanation"] if tr else row["alert_type"] + ": " + (a["description"] or ""))
    st.markdown(f"**This alert ({row['alert_type']}):** {a['description']}")
    st.caption("Indicator, not a conclusion: a suspicious indicator means the data matched a check, not that fraud occurred.")
    if tr:
        with st.expander("How the risk score was calculated"):
            b = pd.DataFrame(tr["breakdown"])
            b.loc[len(b)] = {"rule_code": "", "indicator": "Total (capped at 100)", "severity": "", "points": min(100, int(b["points"].sum()))}
            show_table(b[["indicator", "severity", "points"]], {"indicator": st.column_config.TextColumn("Indicator"),
                       "severity": st.column_config.TextColumn("Severity"), "points": st.column_config.NumberColumn("Points")},
                       ["severity"], height=min(80 + 36 * len(b), 360), key="ra_breakdown")
            st.caption(f"Scored {tr['scored_at']} with the weights in use at that time (initial demonstration values).")
    with st.expander("Supporting evidence (raw)"):
        st.json(json.loads(a["evidence"]) if a["evidence"] else {"note": "no structured evidence stored"})
    others = df[(df["transaction_id"] == row["transaction_id"]) & (df["alert_id"] != alert_id)]
    if len(others):
        with st.expander(f"{len(others)} other alert(s) on the same transaction"):
            show_table(others[["alert_id", "alert_type", "status"]], {}, ["status"], height=min(80 + 36 * len(others), 260), key="ra_others")

    section_title("Review")
    if not can_review(user):
        st.info("Only an administrator or reviewer can change an alert's status.")
    else:
        n = st.session_state.get("ra_n", 0)
        note = st.text_area("Review note (required for Resolved and False Positive)", key=f"ra_notes_{n}", height=90)
        cols = st.columns(len(REVIEW_ACTIONS) + 1)
        for col, action in zip(cols, REVIEW_ACTIONS):
            with col:
                if st.button(BUTTON_LABEL[action], key=BUTTONS[action], disabled=(row["status"] == action), width="stretch"):
                    _apply(lambda: change_status(alert_id, action, note, user), f"Alert {alert_id} marked {action}.")
        with cols[-1]:
            if st.button("Save note only", key="ra_note", width="stretch"):
                _apply(lambda: add_note(alert_id, note, user), "Note saved.")
    section_title("Review history", "Append-only: entries cannot be edited or deleted")
    h = history(alert_id)
    show_table(h, {"reviewed_at": st.column_config.TextColumn("When (UTC)"), "action": st.column_config.TextColumn("Action"), "reviewer": st.column_config.TextColumn("Reviewer"), "old_status": st.column_config.TextColumn("From"),
                   "new_status": st.column_config.TextColumn("To"), "notes": st.column_config.TextColumn("Note", width="large"),
                   "reviewer_role": st.column_config.TextColumn("Role")}, ["new_status"],
               height=min(80 + 36 * max(len(h), 1), 320), key="ra_history", empty_message="No review actions recorded yet.")


def _apply(fn, ok_message: str) -> None:
    try:
        fn()
    except ReviewError as exc:
        st.error(str(exc))
        return
    st.cache_data.clear()
    st.session_state["ra_flash"] = ok_message
    st.session_state["ra_n"] = st.session_state.get("ra_n", 0) + 1
    st.rerun()
