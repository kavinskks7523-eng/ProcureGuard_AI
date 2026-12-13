"""Alert review workflow: status changes, notes, history. No function here deletes anything.

Every status change or note appends a row to alert_review_history (append-only, enforced by database triggers) and an
audit_log entry. Only roles in AUTHORISED_ROLES may review.
"""
from __future__ import annotations

import pandas as pd

from database.db import get_connection

STATUSES = ["Open", "Under Review", "Resolved", "False Positive", "Closed"]
PENDING = ("Open", "Under Review")
REVIEW_ACTIONS = ["Under Review", "Resolved", "False Positive", "Open"]      # Open = reopen
NOTE_REQUIRED = ("Resolved", "False Positive")
CLOSING = ("Resolved", "False Positive", "Closed")
AUTHORISED_ROLES = ("admin", "reviewer")
STATUS_NOTE = {"Closed": "closed automatically: no longer produced by the latest detection run"}


class ReviewError(ValueError):
    """A review action was refused (not authorised, invalid transition, missing note, unknown alert)."""


def can_review(user: dict | None) -> bool:
    return bool(user) and str(user.get("role", "")).lower() in AUTHORISED_ROLES


def _need_user(user: dict | None) -> tuple[str, str]:
    if not can_review(user):
        raise ReviewError("You are not authorised to review alerts.")
    return user["username"], str(user["role"]).lower()


def _clean(notes: str | None) -> str:
    return (notes or "").strip()


def change_status(alert_id: str, new_status: str, notes: str, user: dict | None) -> dict:
    who, role = _need_user(user)
    notes = _clean(notes)
    if new_status not in REVIEW_ACTIONS:
        raise ReviewError(f"'{new_status}' is not a status a reviewer can set.")
    if new_status in NOTE_REQUIRED and len(notes) < 3:
        raise ReviewError(f"A review note is required to mark an alert as {new_status}.")
    with get_connection() as conn:
        row = conn.execute("SELECT status FROM fraud_alerts WHERE alert_id=?", (alert_id,)).fetchone()
        if row is None:
            raise ReviewError("Alert not found.")
        old = row[0]
        if old == new_status:
            raise ReviewError(f"The alert is already {new_status}.")
        closing = new_status in CLOSING
        conn.execute("UPDATE fraud_alerts SET status=?, reviewed_by=?, reviewed_at=CURRENT_TIMESTAMP, "
                     "resolved_at=CASE WHEN ? THEN CURRENT_TIMESTAMP ELSE NULL END WHERE alert_id=?",
                     (new_status, who, int(closing), alert_id))
        conn.execute("INSERT INTO alert_review_history (alert_id, action, old_status, new_status, notes, reviewer, reviewer_role) "
                     "VALUES (?,?,?,?,?,?,?)", (alert_id, "STATUS_CHANGE", old, new_status, notes or None, who, role))
        conn.execute("INSERT INTO audit_log (username, action, entity_type, entity_id, old_value, new_value, details) "
                     "VALUES (?,?,?,?,?,?,?)", (who, "REVIEW_ALERT", "fraud_alert", alert_id, old, new_status, notes or None))
    return {"alert_id": alert_id, "old_status": old, "new_status": new_status}


def add_note(alert_id: str, notes: str, user: dict | None) -> None:
    who, role = _need_user(user)
    notes = _clean(notes)
    if len(notes) < 3:
        raise ReviewError("The note is empty.")
    with get_connection() as conn:
        row = conn.execute("SELECT status FROM fraud_alerts WHERE alert_id=?", (alert_id,)).fetchone()
        if row is None:
            raise ReviewError("Alert not found.")
        conn.execute("INSERT INTO alert_review_history (alert_id, action, old_status, new_status, notes, reviewer, reviewer_role) "
                     "VALUES (?,?,?,?,?,?,?)", (alert_id, "NOTE", row[0], row[0], notes, who, role))
        conn.execute("INSERT INTO audit_log (username, action, entity_type, entity_id, details) VALUES (?,?,?,?,?)",
                     (who, "ALERT_NOTE", "fraud_alert", alert_id, notes))


def history(alert_id: str) -> pd.DataFrame:
    with get_connection() as conn:
        return pd.read_sql_query(
            "SELECT reviewed_at, action, old_status, new_status, notes, reviewer, reviewer_role FROM alert_review_history "
            "WHERE alert_id=? ORDER BY history_id DESC", conn, params=(alert_id,))
