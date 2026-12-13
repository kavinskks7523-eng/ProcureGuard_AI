"""Tests for the Phase 3.1 fixes: overpayment warning, date order, update mode,
undo import, demo/real toggle, migration 3 and login persistence."""
import io
import sqlite3
from datetime import timedelta

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from auth import persistent
from auth.service import seed_admin
from database import db as dbmod
from database.db import MIGRATIONS, get_connection, init_db
from services import repository as R
from services.validation import Lookups, read_upload, validate
from tests.test_data_import import (APP, EMAIL, PW, USER, csv, db, do_import, example_bytes, go, import_all,  # noqa: F401
                                    login, md, upload)

PAY_HEAD = "payment_id,invoice_id,payment_date,amount,payment_status\n"


def pay(text, lk):
    return validate("payments", csv(PAY_HEAD + text), lk)


# ------------------------------------------------------------------ overpayment warning
def test_overpayment_is_a_warning_not_an_error():
    lk = Lookups(invoices={"I1"}, invoice_amounts={"I1": 100.0})
    res = pay("P1,I1,2026-01-01,150,Completed", lk)
    assert res.valid_count == 1 and res.error_count == 0
    assert res.issues.iloc[0]["Severity"] == "Warning" and "more than the invoice amount" in res.issues.iloc[0]["Issue"]


def test_overpayment_counts_file_and_database_totals_and_ignores_unpaid_statuses():
    lk = Lookups(invoices={"I1", "I2"}, invoice_amounts={"I1": 100.0, "I2": 100.0}, paid_totals={"I2": 60.0})
    res = pay("A,I1,2026-01-01,60,Completed\nB,I1,2026-01-02,60,Completed\nC,I2,2026-01-02,50,Completed\n"
              "D,I1,2026-01-03,500,Pending\nE,I2,2026-01-03,500,Failed", lk)
    warned = set(res.issues[res.issues.Severity == "Warning"]["Row"])
    assert warned == {3, 4} and res.valid_count == 5       # 2nd payment on I1, and DB-aware I2


def test_exact_payment_is_not_flagged():
    lk = Lookups(invoices={"I1"}, invoice_amounts={"I1": 100.0})
    assert pay("A,I1,2026-01-01,100,Completed", lk).warning_count == 0


# ------------------------------------------------------------------ date order option
@pytest.mark.parametrize("raw,day_first,expected", [("03/04/2026", True, "2026-04-03"), ("03/04/2026", False, "2026-03-04"),
                                                    ("2026-04-03", False, "2026-04-03")])
def test_slash_date_order_is_selectable(raw, day_first, expected):
    r = validate("purchase_orders", csv(f"po_id,product,quantity,unit_price,department,approval_date\nP,x,1,1,d,{raw}"), day_first=day_first)
    assert r.clean.iloc[0]["approval_date"] == expected


def test_month_first_rejects_day_over_12():
    r = validate("purchase_orders", csv("po_id,product,quantity,unit_price,department,approval_date\nP,x,1,1,d,25/12/2026"), day_first=False)
    assert r.valid_count == 0 and "MM/DD/YYYY" in r.issues.iloc[0]["Issue"]


# ------------------------------------------------------------------ update mode
def upd(key, text, **kw):
    raw, _ = read_upload("u.csv", text.encode())
    return validate(key, raw, R.build_lookups(key, with_rows=True), update_existing=True, **kw)


SUP_HEAD = "supplier_id,supplier_name,registration_number,address,bank_name,bank_account_number,bank_code,contact_person,contact_email,contact_phone\n"


def test_default_mode_still_skips_existing(db):
    do_import("suppliers")
    raw, _ = read_upload("u.csv", (SUP_HEAD + "EX-SUP-001,Renamed Co,,,,,,,,").encode())
    res = validate("suppliers", raw, R.build_lookups("suppliers"))
    assert res.duplicate_count == 1 and res.update_count == 0


def test_update_changes_only_differing_fields_and_blank_never_overwrites(db):
    do_import("suppliers")
    res = upd("suppliers", SUP_HEAD + "EX-SUP-001,Renamed Co,,,,,,,,\n"            # name changes, rest blank
                                     "EX-SUP-002,Example Supplier Two Pvt Ltd,,,,,,,,\n"   # identical + blanks -> nothing
                                     "EX-SUP-003,Example Supplier Three LLC,REG-NEW,,,,,,,")
    ops = {pk: new for pk, new, _ in res.update_ops}
    assert ops == {"EX-SUP-001": {"supplier_name": "Renamed Co"}, "EX-SUP-003": {"registration_number": "REG-NEW"}}
    assert res.duplicate_count == 1 and res.valid_count == 0 and res.can_import
    assert "supplier_name" in res.updates.iloc[0]["Changed fields"]


def test_update_ignores_columns_missing_from_file(db):
    do_import("suppliers")
    res = upd("suppliers", "supplier_id,supplier_name\nEX-SUP-001,Only Name Changed")
    assert res.update_ops[0][1] == {"supplier_name": "Only Name Changed"}


def test_update_applied_audited_masked_and_recorded_in_batch(db):
    do_import("suppliers")
    data = (SUP_HEAD + "EX-SUP-001,Example Supplier One Ltd,,,,NEWBANK9999999999,,,,\n"
            "EX-SUP-099,Brand New Co,R,A,B,NB00000000000099,,C,n@new.example,+1 555 010 0199\n").encode()
    raw, _ = read_upload("u.csv", data)
    res = validate("suppliers", raw, R.build_lookups("suppliers", with_rows=True), update_existing=True)
    out = R.import_dataset("suppliers", res, "u.csv", data, "tester")
    assert out["imported"] == 1 and out["updated"] == 1
    with get_connection() as c:
        assert c.execute("SELECT bank_account_number FROM suppliers WHERE supplier_id='EX-SUP-001'").fetchone()[0] == "NEWBANK9999999999"
        assert c.execute("SELECT supplier_name FROM suppliers WHERE supplier_id='EX-SUP-001'").fetchone()[0] == "Example Supplier One Ltd"
        assert c.execute("SELECT rows_updated FROM import_batches WHERE import_id=?", (out["import_id"],)).fetchone()[0] == 1
    log = R.fetch_table("Audit Log")
    u = log[log.action == "UPDATE"].iloc[0]
    assert u.entity_id == "EX-SUP-001" and "NEWBANK9999999999" not in (u.new_value + u.old_value)   # masked
    assert "9999" in u.new_value


def test_updating_invoice_amount_and_po_refreshes_transactions(db):
    import_all()
    raw_inv = b"invoice_id,invoice_number,supplier_id,invoice_date,amount,po_id\nEX-INV-001,EX-2026-0001,EX-SUP-001,2026-01-25,700,EX-PO-001"
    raw_po = b"po_id,product\nEX-PO-001,Renamed Paper"
    for key, data in (("invoices", raw_inv), ("purchase_orders", raw_po)):
        raw, _ = read_upload("u.csv", data)
        R.import_dataset(key, validate(key, raw, R.build_lookups(key, with_rows=True), update_existing=True), "u.csv", data, "t")
    t = R.fetch_table("Transactions").set_index("invoice_id").loc["EX-INV-001"]
    assert t.amount == 700 and t["product"] == "Renamed Paper"
    assert t.status == "Partially Paid"                     # 650 completed < new amount 700


def test_updating_payment_status_changes_transaction_status(db):
    import_all()
    data = b"payment_id,payment_status\nEX-PAY-006,Completed"          # the failed payment now completed
    raw, _ = read_upload("u.csv", data)
    R.import_dataset("payments", validate("payments", raw, R.build_lookups("payments", with_rows=True), update_existing=True), "u.csv", data, "t")
    assert R.fetch_table("Transactions").set_index("invoice_id").loc["EX-INV-005", "status"] == "Paid"


def test_update_cannot_break_references(db):
    import_all()
    res = upd("invoices", "invoice_id,supplier_id\nEX-INV-001,NO-SUCH-SUPPLIER")
    assert res.update_count == 0 and "Supplier not found" in res.issues.iloc[0]["Issue"]


def test_updating_invoice_to_a_number_another_invoice_has_is_blocked(db):
    import_all()
    res = upd("invoices", "invoice_id,invoice_number\nEX-INV-002,EX-2026-0001")   # belongs to INV-001, same supplier? no (SUP-002)
    assert res.update_count == 1                                                  # different supplier: allowed
    res = upd("invoices", "invoice_id,invoice_number,supplier_id\nEX-INV-007,EX-2026-0001,EX-SUP-001")
    assert res.update_count == 0 and "Possible duplicate invoice" in res.issues.iloc[0]["Issue"]


# ------------------------------------------------------------------ undo import
def batch_id(key):
    return int(R.import_history().query("dataset == @key").iloc[0]["import_id"])


def test_undo_payments_recomputes_status_and_allows_reimport(db):
    import_all()
    out = R.undo_import(batch_id("payments"), "tester")
    assert out["removed"] == 8 and R.table_counts()["Payments"] == 0
    assert (R.fetch_table("Transactions")["status"] == "Unpaid").all()
    do_import("payments")                                       # same file is allowed again after undo
    assert R.table_counts()["Payments"] == 8
    log = R.fetch_table("Audit Log")
    assert "UNDO_IMPORT" in set(log.action)


def test_undo_invoices_removes_their_transactions(db):
    import_all()
    R.undo_import(batch_id("payments"), "t")
    R.undo_import(batch_id("invoices"), "t")
    c = R.table_counts()
    assert c["Invoices"] == 0 and c["Transactions"] == 0 and c["Suppliers"] == 5


def test_undo_is_blocked_while_other_data_depends_on_it(db):
    import_all()
    for key, word in (("suppliers", "invoice"), ("purchase_orders", "invoice"), ("invoices", "payment")):
        b = R.undo_blockers(batch_id(key))
        assert b and word in b[0]
        with pytest.raises(R.ImportFailed):
            R.undo_import(batch_id(key), "t")
    assert R.table_counts()["Suppliers"] == 5


def test_undo_blocked_when_fraud_alert_exists(db):
    import_all()
    R.undo_import(batch_id("payments"), "t")
    with get_connection() as c:
        c.execute("INSERT INTO fraud_alerts (alert_id,transaction_id,alert_type,severity) VALUES ('A','TXN-EX-INV-001','x','High')")
    assert any("fraud alert" in m for m in R.undo_blockers(batch_id("invoices")))


def test_undo_blocked_for_imports_that_updated_records(db):
    do_import("suppliers")
    data = (SUP_HEAD + "EX-SUP-001,Changed,,,,,,,,").encode()
    raw, _ = read_upload("u.csv", data)
    out = R.import_dataset("suppliers", validate("suppliers", raw, R.build_lookups("suppliers", with_rows=True), update_existing=True), "u.csv", data, "t")
    assert any("updated" in m for m in R.undo_blockers(out["import_id"]))


def test_undo_unknown_import(db):
    assert R.undo_blockers(999) == ["Import not found."]


# ------------------------------------------------------------------ demo / real toggle
def test_sidebar_toggle_only_with_real_data_and_switches_banner(db):
    at = login()
    assert not [t for t in at.sidebar.toggle if t.key == "use_demo"] and "DEMO DATA" in md(at)
    import_all()
    st.cache_data.clear()
    at = login()
    assert "LIVE DATA" in md(at)
    at = at.sidebar.toggle(key="use_demo").set_value(True).run()
    assert "DEMO DATA" in md(at) and "650" in md(at)               # demo total
    assert "imported records are untouched" in md(at)
    at = at.sidebar.toggle(key="use_demo").set_value(False).run()
    assert "LIVE DATA" in md(at)


# ------------------------------------------------------------------ migration 3
def test_v2_database_upgrades_keeping_import_history(tmp_path, monkeypatch):
    path = tmp_path / "v2.db"
    monkeypatch.setenv("PROCUREGUARD_DB_PATH", str(path))
    with get_connection() as c:                                  # build a genuine version-2 database
        for ver, sql in MIGRATIONS[:2]:
            c.executescript(sql)
        c.execute("PRAGMA user_version = 2")
        c.execute("INSERT INTO import_batches (dataset,filename,file_hash,uploaded_by,rows_total,rows_imported) "
                  "VALUES ('suppliers','old.csv','h','u',3,3)")
    init_db()
    with get_connection() as c:
        row = c.execute("SELECT filename, rows_updated FROM import_batches").fetchone()
        assert tuple(row) == ("old.csv", 0)
        assert c.execute("PRAGMA user_version").fetchone()[0] == 8


def test_migration_3_is_safe_to_rerun(db):
    with get_connection() as c:
        dbmod._migration_3(c)
        dbmod._migration_3(c)


# ------------------------------------------------------------------ persistent login
def user_id():
    seed_admin()
    with get_connection() as c:
        return c.execute("SELECT id FROM users").fetchone()[0]


def test_token_is_stored_only_as_hash_and_validates(db):
    uid = user_id()
    tok = persistent.create_session(uid)
    with get_connection() as c:
        stored = c.execute("SELECT token_hash FROM login_sessions").fetchone()[0]
    assert tok not in stored and len(stored) == 64
    assert persistent.lookup(tok)["username"] == USER
    persistent.revoke(tok)
    assert persistent.lookup(tok) is None


@pytest.mark.parametrize("bad", [None, "", "short", "x" * 200, "has space and ; semicolons" * 3, "a" * 43])
def test_bad_or_unknown_tokens_rejected(db, bad):
    user_id()
    assert persistent.lookup(bad) is None


def test_expired_token_rejected_and_purged(db):
    uid = user_id()
    tok = persistent.create_session(uid)
    with get_connection() as c:
        c.execute("UPDATE login_sessions SET expires_at = ?", ((persistent._now() - timedelta(minutes=1)).isoformat(),))
    assert persistent.lookup(tok) is None
    persistent.create_session(uid)                                  # housekeeping removes the expired row
    with get_connection() as c:
        assert c.execute("SELECT COUNT(*) FROM login_sessions").fetchone()[0] == 1


def test_deactivated_user_cannot_resume(db):
    uid = user_id()
    tok = persistent.create_session(uid)
    with get_connection() as c:
        c.execute("UPDATE users SET is_active = 0 WHERE id = ?", (uid,))
    assert persistent.lookup(tok) is None


def test_app_restores_session_from_cookie_and_logout_revokes_it(db, monkeypatch):
    tok = persistent.create_session(user_id())
    monkeypatch.setattr(persistent, "cookie_token", lambda: tok)
    st.cache_resource.clear()
    at = AppTest.from_file(APP, default_timeout=60).run()           # "browser refresh": no login performed
    assert not at.exception and at.session_state["auth_user"]["username"] == USER
    assert "<h1>Overview</h1>" in md(at)
    at.sidebar.button(key="logout_btn").click().run()
    assert "auth_user" not in at.session_state and persistent.lookup(tok) is None
    at = AppTest.from_file(APP, default_timeout=60).run()           # stale cookie still sent -> must NOT log in
    assert "auth_user" not in at.session_state and len(at.text_input) == 2


def test_login_creates_a_session_row(db):
    login()
    with get_connection() as c:
        assert c.execute("SELECT COUNT(*) FROM login_sessions").fetchone()[0] == 1


def test_invalid_cookie_shows_login_page(db, monkeypatch):
    user_id()
    monkeypatch.setattr(persistent, "cookie_token", lambda: "A" * 43)
    st.cache_resource.clear()
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception and "auth_user" not in at.session_state


# ------------------------------------------------------------------ UI: update mode + undo
def test_ui_update_mode_previews_and_applies_changes(db):
    do_import("suppliers")
    data = (SUP_HEAD + "EX-SUP-001,Renamed Via UI,,,,,,,,").encode()
    at = go(login(), "Data Upload")
    at = at.radio(key="up_mode").set_value("update").run()
    at = upload(at, "suppliers", "u.csv", data)
    assert not at.exception and "Will update" in md(at)
    btn = at.button(key="up_import_btn")
    assert "update 1" in btn.label and not btn.disabled
    at = btn.click().run()
    assert any("updated 1" in s.value for s in at.success)
    with get_connection() as c:
        assert c.execute("SELECT supplier_name FROM suppliers WHERE supplier_id='EX-SUP-001'").fetchone()[0] == "Renamed Via UI"


def test_ui_date_order_selector_changes_result(db):
    do_import("suppliers")
    head = "po_id,product,quantity,unit_price,department,approval_date\n"
    at = go(login(), "Data Upload")
    at = upload(at, "purchase_orders", "p.csv", (head + "PX,Pen,1,1,Ops,25/12/2026").encode())
    assert not at.button(key="up_import_btn").disabled
    at = at.selectbox(key="up_dayfirst").set_value("Month first (MM/DD/YYYY)").run()
    assert at.button(key="up_import_btn").disabled                 # 25 is not a valid month


def test_ui_undo_import_flow(db):
    import_all()
    R.undo_import(batch_id("payments"), "t")
    at = go(login(), "Data Upload")
    at = at.selectbox(key="undo_sel").set_value(batch_id("invoices")).run()
    assert any("cannot be undone" in c.label for c in at.checkbox) and R.table_counts()["Invoices"] == 10
    undo_btn = at.button(key="undo_btn")
    assert undo_btn.disabled                                        # needs the confirmation tick first
    at = at.checkbox(key=f"undo_ok_{batch_id('invoices')}").check().run()
    at = at.button(key="undo_btn").click().run()
    assert R.table_counts()["Invoices"] == 0 and any("Undid import" in s.value for s in at.success)


def test_ui_undo_shows_blockers(db):
    import_all()
    at = go(login(), "Data Upload")
    at = at.selectbox(key="undo_sel").set_value(batch_id("suppliers")).run()
    assert any("Undo those invoice imports first" in w.value for w in at.warning)
    assert not [b for b in at.button if b.key == "undo_btn"]
