"""Phase 3 tests: migrations, validation, duplicates, atomic import, Excel,
dashboard data provider and the Data Upload page."""
import io
import sqlite3
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from database.db import get_connection, init_db
from services import repository as R
from services.data_provider import ALERT_COLUMNS, TX_COLUMNS, get_alerts, get_transactions, is_demo
from services.sample_data import load_transactions
from services.schemas import DATASETS, IMPORT_ORDER, template_csv
from services.validation import Lookups, read_upload, validate

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "templates" / "examples"
APP = str(ROOT / "app.py")
USER, EMAIL, PW = "admin", "admin@test.local", "S3cure-Test-Pass"


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("PROCUREGUARD_DB_PATH", str(tmp_path / "p3.db"))
    monkeypatch.setenv("ADMIN_USERNAME", USER)
    monkeypatch.setenv("ADMIN_EMAIL", EMAIL)
    monkeypatch.setenv("ADMIN_PASSWORD", PW)
    st.cache_resource.clear()
    st.cache_data.clear()
    init_db()
    return tmp_path / "p3.db"


def example_bytes(key):
    return (EXAMPLES / f"{key}_example.csv").read_bytes()


def do_import(key, data=None, name=None):
    data = data if data is not None else example_bytes(key)
    raw, errs = read_upload(name or f"{key}.csv", data)
    assert not errs, errs
    res = validate(key, raw, R.build_lookups(key))
    return res, R.import_dataset(key, res, name or f"{key}.csv", data, "tester")


def import_all():
    for k in IMPORT_ORDER:
        do_import(k)


def csv(text: str) -> pd.DataFrame:
    df, errs = read_upload("x.csv", text.encode())
    assert not errs, errs
    return df


# ------------------------------------------------------------------ database / migrations
def test_all_required_tables_exist(db):
    with get_connection() as c:
        names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert c.execute("PRAGMA user_version").fetchone()[0] == 8
    assert {"users", "suppliers", "purchase_orders", "invoices", "payments", "transactions",
            "fraud_alerts", "audit_log", "import_batches", "login_sessions"} <= names


def test_init_is_idempotent_and_never_deletes_data(db):
    import_all()
    with get_connection() as c:
        c.execute("INSERT INTO users (username,email,password_hash) VALUES ('keep','keep@x.io','h')")
    before = R.table_counts()
    for _ in range(3):
        init_db()
    from auth.service import seed_admin
    seed_admin()
    assert R.table_counts() == before
    with get_connection() as c:
        assert c.execute("SELECT COUNT(*) FROM users WHERE username='keep'").fetchone()[0] == 1


def test_phase1_database_is_upgraded_without_losing_users(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)       # a database exactly as Phase 1 created it (user_version = 0)
    conn.execute("""CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE,
        email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'admin',
        is_active INTEGER NOT NULL DEFAULT 1, failed_attempts INTEGER NOT NULL DEFAULT 0,
        locked_until TEXT, last_login TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("INSERT INTO users (username,email,password_hash) VALUES ('legacy','l@x.io','hash')")
    conn.commit(); conn.close()
    monkeypatch.setenv("PROCUREGUARD_DB_PATH", str(path))
    init_db()
    with get_connection() as c:
        assert c.execute("SELECT username FROM users").fetchone()[0] == "legacy"
        assert c.execute("SELECT COUNT(*) FROM suppliers").fetchone()[0] == 0


def test_foreign_keys_are_enforced(db):
    with pytest.raises(sqlite3.IntegrityError):
        with get_connection() as c:
            c.execute("INSERT INTO invoices (invoice_id,invoice_number,supplier_id,invoice_date,amount,po_id) "
                      "VALUES ('I','N','nope','2026-01-01',1,'nope')")


# ------------------------------------------------------------------ templates
@pytest.mark.parametrize("key", IMPORT_ORDER)
def test_template_files_match_schema(key):
    header = (ROOT / "templates" / f"{key}_template.csv").read_text().strip().split(",")
    assert header == DATASETS[key].names == template_csv(DATASETS[key]).strip().split(",")
    ex = pd.read_csv(EXAMPLES / f"{key}_example.csv", dtype=str)
    assert list(ex.columns) == DATASETS[key].names and len(ex) >= 5


# ------------------------------------------------------------------ validation: files and columns
def test_missing_required_column_blocks_file():
    res = validate("purchase_orders", csv("po_id,product\nP1,Pen"))
    assert res.file_errors and "quantity" in res.file_errors[0] and not res.can_import


def test_headers_case_spaces_and_aliases_accepted():
    res = validate("purchase_orders",
                   csv("PO ID,Product,Quantity,Price,Department,Approved Date\nP1,Pen,2,1.5,Ops,2026-01-02"))
    assert not res.file_errors and res.valid_count == 1
    assert res.clean.iloc[0]["unit_price"] == 1.5 and res.clean.iloc[0]["category"] == "Uncategorised"


def test_unknown_columns_are_noted_not_fatal():
    res = validate("payments", csv("payment_id,invoice_id,payment_date,amount,payment_status,junk\n"
                                   "A,I,2026-01-01,5,paid,zzz"), Lookups(invoices={"I"}))
    assert not res.file_errors and any("junk" in n for n in res.notes) and res.valid_count == 1
    assert res.clean.iloc[0]["payment_status"] == "Completed"        # alias 'paid'


def test_duplicate_column_after_normalisation_is_error():
    res = validate("invoices", csv("invoice_id,Invoice No,invoice_number,supplier_id,invoice_date,amount,po_id\n1,a,b,c,2026-01-01,1,p"))
    assert any("twice" in e for e in res.file_errors)


# ------------------------------------------------------------------ validation: cell rules
PO_HEAD = "po_id,product,quantity,unit_price,department,approval_date\n"


def po(rows):
    return validate("purchase_orders", csv(PO_HEAD + rows))


def issues(res):
    return {(r.Row, r.Column, r.Issue.split(" (")[0]) for r in res.issues.itertuples()}


def test_missing_required_values_detected():
    res = po("P1,,5,2,Ops,2026-01-01\n,Pen,5,2,Ops,2026-01-01")
    assert res.valid_count == 0 and res.invalid_rows == 2
    assert (2, "product", "Missing required value") in issues(res)
    assert (3, "po_id", "Missing required value") in issues(res)


@pytest.mark.parametrize("qty,price", [("abc", "2"), ("0", "2"), ("-3", "2"), ("5", "0"), ("5", "nan"), ("inf", "2")])
def test_invalid_numbers_rejected(qty, price):
    res = po(f"P1,Pen,{qty},{price},Ops,2026-01-01")
    assert res.valid_count == 0 and res.error_count >= 1


def test_numbers_with_thousand_separators_and_currency_symbol():
    res = po('P1,Pen,"1,200",$2.50,Ops,2026-01-01')
    assert res.valid_count == 1 and res.clean.iloc[0]["quantity"] == 1200 and res.clean.iloc[0]["unit_price"] == 2.5


@pytest.mark.parametrize("raw,iso", [("2026-03-04", "2026-03-04"), ("04/03/2026", "2026-03-04"),
                                     ("04-03-2026", "2026-03-04"), ("2026-03-04 00:00:00", "2026-03-04")])
def test_date_formats_normalised_to_iso(raw, iso):
    res = po(f"P1,Pen,1,1,Ops,{raw}")
    assert res.valid_count == 1 and res.clean.iloc[0]["approval_date"] == iso


@pytest.mark.parametrize("raw", ["not a date", "2026-13-40", "31/02/2026", "0202-01-01", "01/01/1900", "2099-01-01"])
def test_invalid_dates_rejected(raw):
    assert po(f"P1,Pen,1,1,Ops,{raw}").valid_count == 0


def test_supplier_field_rules_and_missing_optional_warnings():
    head = "supplier_id,supplier_name,registration_number,address,bank_name,bank_account_number,bank_code,contact_person,contact_email,contact_phone\n"
    res = validate("suppliers", csv(head +
        "S1,Good Co,R1,Addr,Bank,gb 12-3456 7890,X,Me,Ops@Good.CO,+44 20 7946 0958\n"
        "S2,Bad Mail,,,,,,,not-an-email,12\n"
        "S3,Bad Bank,R,A,B,12,,,,\n"))
    ok = res.clean.set_index("supplier_id")
    assert list(ok.index) == ["S1"]
    assert ok.loc["S1", "bank_account_number"] == "GB1234567890" and ok.loc["S1", "contact_email"] == "ops@good.co"
    got = issues(res)
    assert (3, "contact_email", "Invalid e-mail address") in got
    assert (3, "contact_phone", "Invalid phone number") in got
    assert (4, "bank_account_number", "Invalid account number") in got
    assert any(i.Severity == "Warning" and i.Row == 3 and i.Column == "registration_number" for i in res.issues.itertuples())


def test_payment_status_must_be_known():
    res = validate("payments", csv("payment_id,invoice_id,payment_date,amount,payment_status\nA,I,2026-01-01,5,Banana"),
                   Lookups(invoices={"I"}))
    assert res.valid_count == 0 and "Must be one of" in res.issues.iloc[0]["Issue"]


def test_blank_rows_ignored_and_row_numbers_match_spreadsheet():
    res = po("P1,Pen,1,1,Ops,2026-01-01\n,,,,,\nP2,Ink,x,1,Ops,2026-01-01")
    assert res.total_rows == 2
    assert (4, "quantity", "Not a valid number") in issues(res)       # header=1, P1=2, blank=3, P2=4


# ------------------------------------------------------------------ validation: duplicates + references
def test_duplicate_id_inside_file_is_rejected():
    res = po("P1,Pen,1,1,Ops,2026-01-01\nP1,Ink,2,2,Ops,2026-01-02")
    assert res.valid_count == 1 and any("Duplicate ID within file" in i for i in res.issues["Issue"])


def test_records_already_in_database_are_skipped_not_errors():
    res = validate("purchase_orders", csv(PO_HEAD + "P1,Pen,1,1,Ops,2026-01-01\nP2,Ink,1,1,Ops,2026-01-01"),
                   Lookups(existing_ids={"P1"}))
    assert res.duplicate_count == 1 and res.valid_count == 1 and res.invalid_rows == 0


INV_HEAD = "invoice_id,invoice_number,supplier_id,invoice_date,amount,po_id\n"


def test_invoice_references_must_exist():
    res = validate("invoices", csv(INV_HEAD + "I1,N1,S9,2026-01-01,10,P9"), Lookups(suppliers={"S1"}, purchase_orders={"P1"}))
    cols = {i.Column for i in res.issues.itertuples()}
    assert res.valid_count == 0 and {"supplier_id", "po_id"} <= cols


def test_duplicate_invoice_number_for_same_supplier_flagged():
    lk = Lookups(suppliers={"S1"}, purchase_orders={"P1"}, invoice_keys={("S1", "n1"): "OLD"})
    res = validate("invoices", csv(INV_HEAD +
        "I1,N1,S1,2026-01-01,10,P1\n"          # same supplier + number as stored invoice OLD (case-insensitive)
        "I2,N2,S1,2026-01-01,10,P1\n"
        "I3,n2,S1,2026-01-02,10,P1"), lk)       # same supplier + number as row 3 within the file
    assert list(res.clean["invoice_id"]) == ["I2"]
    msgs = " | ".join(res.issues["Issue"])
    assert "invoice ID OLD" in msgs and "same supplier and number as row 3" in msgs


def test_same_invoice_number_for_different_suppliers_is_fine():
    lk = Lookups(suppliers={"S1", "S2"}, purchase_orders={"P1"})
    res = validate("invoices", csv(INV_HEAD + "I1,N1,S1,2026-01-01,10,P1\nI2,N1,S2,2026-01-01,10,P1"), lk)
    assert res.valid_count == 2


def test_payment_needs_existing_invoice():
    res = validate("payments", csv("payment_id,invoice_id,payment_date,amount,payment_status\nA,NOPE,2026-01-01,5,Completed"),
                   Lookups(invoices={"I1"}))
    assert res.valid_count == 0 and "Invoice not found" in res.issues.iloc[0]["Issue"]


# ------------------------------------------------------------------ reading files
def test_excel_upload_with_real_dates_and_numeric_cells(db):
    buf = io.BytesIO()
    pd.DataFrame({"po_id": ["XL-1", "XL-2"], "product": ["Pen", "Ink"], "quantity": [10, 2.5],
                  "unit_price": [1.25, 9], "department": ["Ops", "IT"],
                  "approval_date": pd.to_datetime(["2026-02-01", "2026-02-02"])}).to_excel(buf, index=False)
    raw, errs = read_upload("orders.xlsx", buf.getvalue())
    assert not errs
    res = validate("purchase_orders", raw)
    assert res.valid_count == 2 and res.clean.iloc[0]["approval_date"] == "2026-02-01"
    assert res.clean.iloc[1]["quantity"] == 2.5


@pytest.mark.parametrize("name,data,fragment", [
    ("a.csv", b"", "empty"),
    ("a.csv", b"po_id,product\n", "no data rows"),
    ("a.xls", b"xx", "Legacy .xls"),
    ("a.txt", b"x", "Unsupported"),
    ("a.xlsx", b"this is not a zip", "Could not read"),
])
def test_unreadable_files_give_clear_errors(name, data, fragment):
    raw, errs = read_upload(name, data)
    assert raw is None and fragment in errs[0]


def test_row_limit_enforced(monkeypatch):
    monkeypatch.setattr("services.validation.MAX_UPLOAD_ROWS", 2)
    raw, errs = read_upload("a.csv", b"a\n1\n2\n3")
    assert raw is None and "limit" in errs[0]


def test_semicolon_and_utf8_bom_csv():
    raw, errs = read_upload("a.csv", "﻿po_id;product\nP1;Café".encode("utf-8"))
    assert not errs and list(raw.columns) == ["po_id", "product"] and raw.iloc[0]["product"] == "Café"


# ------------------------------------------------------------------ import behaviour
def test_full_import_creates_linked_records(db):
    import_all()
    assert R.table_counts()["Transactions"] == 10 and R.table_counts()["Audit Log"] == 4
    t = R.fetch_table("Transactions").set_index("invoice_id")
    assert t.loc["EX-INV-001", "status"] == "Paid"
    assert t.loc["EX-INV-003", "status"] == "Partially Paid"        # 1000 of 2160 completed; 1160 only pending
    assert t.loc["EX-INV-005", "status"] == "Unpaid"                # its only payment failed
    assert t["risk_score"].isna().all()
    a = R.fetch_table("Audit Log")
    assert set(a["action"]) == {"IMPORT"} and (a["username"] == "tester").all()


def test_same_file_cannot_be_imported_twice(db):
    do_import("suppliers")
    res, _ = None, None
    raw, _ = read_upload("s.csv", example_bytes("suppliers"))
    res = validate("suppliers", raw, R.build_lookups("suppliers"))
    with pytest.raises(R.ImportFailed):          # now every row is a duplicate -> nothing valid to import
        R.import_dataset("suppliers", res, "s.csv", example_bytes("suppliers"), "tester")
    assert R.find_import_by_hash("suppliers", R.file_hash(example_bytes("suppliers")))["rows_imported"] == 5
    # even if validation were bypassed, the database refuses the identical file
    fresh = validate("suppliers", raw, Lookups())
    with pytest.raises(R.DuplicateImportError):
        R.import_dataset("suppliers", fresh, "s.csv", example_bytes("suppliers"), "tester")
    assert R.table_counts()["Suppliers"] == 5


def test_overlapping_file_imports_only_new_rows(db):
    do_import("suppliers")
    extra = example_bytes("suppliers") + b"EX-SUP-006,Example Supplier Six,REG-6,6 Road,Bank,EXBANK0000000006,,Contact,six@example.example,+1 555 010 0106\n"
    res, out = do_import("suppliers", extra, "suppliers_v2.csv")
    assert out["imported"] == 1 and out["duplicates"] == 5 and R.table_counts()["Suppliers"] == 6


def test_failed_import_is_rolled_back_completely(db, monkeypatch):
    do_import("suppliers"); do_import("purchase_orders")
    data = example_bytes("invoices")
    raw, _ = read_upload("i.csv", data)
    res = validate("invoices", raw, R.build_lookups("invoices"))
    def boom(conn): raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(R, "rebuild_transactions", boom)
    with pytest.raises(R.ImportFailed):
        R.import_dataset("invoices", res, "i.csv", data, "tester")
    c = R.table_counts()
    assert c["Invoices"] == 0 and c["Transactions"] == 0
    assert R.find_import_by_hash("invoices", R.file_hash(data)) is None        # batch row rolled back too


def test_import_with_rejected_rows_saves_only_valid_ones(db):
    do_import("suppliers"); do_import("purchase_orders")
    data = example_bytes("invoices") + b"EX-INV-900,EX-2026-0900,NOPE,2026-08-01,10,EX-PO-001\n"
    res, out = do_import("invoices", data, "mixed.csv")
    assert out == {"import_id": out["import_id"], "imported": 10, "updated": 0, "duplicates": 0, "invalid": 1}


def test_supplier_bank_numbers_masked_in_display(db):
    import_all()
    shown = R.fetch_table("Suppliers")["bank_account_number"]
    assert all(v.startswith("•") and v.endswith(v[-4:]) for v in shown) and "EXBANK0000000001" not in set(shown)
    with get_connection() as c:                                   # stored in full
        assert c.execute("SELECT bank_account_number FROM suppliers WHERE supplier_id='EX-SUP-001'").fetchone()[0] == "EXBANK0000000001"


# ------------------------------------------------------------------ dashboard data source
def test_dashboard_uses_demo_until_real_data_exists(db):
    assert is_demo() and len(get_transactions()) == len(load_transactions())
    import_all()
    assert not is_demo()
    tx = get_transactions()
    assert list(tx.columns) == TX_COLUMNS and len(tx) == 10 and (tx["risk_category"] == "Unscored").all()
    al = get_alerts()
    assert list(al.columns) == ALERT_COLUMNS and al.empty


def test_alerts_flow_through_to_dashboard_frame(db):
    import_all()
    with get_connection() as c:
        c.execute("INSERT INTO fraud_alerts (alert_id, transaction_id, alert_type, severity) "
                  "VALUES ('ALT-1','TXN-EX-INV-001','Test alert','High')")
    al = get_alerts()
    assert len(al) == 1 and al.iloc[0]["supplier_name"] == "Example Supplier One Ltd"


def test_imports_with_only_suppliers_keep_demo_mode(db):
    do_import("suppliers")
    assert is_demo()


# ------------------------------------------------------------------ UI
def login(monkeypatch=None):
    at = AppTest.from_file(APP, default_timeout=60).run()
    at.text_input(key="login_identifier").set_value(USER)
    at.text_input(key="login_password").set_value(PW)
    at.button[0].click()
    return at.run()


def go(at, label):
    r = at.sidebar.radio[0]
    return r.set_value(next(o for o in r.options if label in o)).run()


def md(at):
    return " ".join(m.value for m in at.markdown)


def upload(at, key, name, data):
    at = at.radio(key="up_dataset").set_value(key).run()
    at.file_uploader(key=f"up_file_{key}").set_value((name, data, "text/csv"))
    return at.run()


def test_upload_page_validates_then_imports_in_ui(db):
    at = go(login(), "Data Upload")
    assert not at.exception and "<h1>Data Upload</h1>" in md(at) and "DEMO DATA" not in md(at)
    at = upload(at, "suppliers", "s.csv", example_bytes("suppliers"))
    assert not at.exception and "New records" in md(at)
    assert R.table_counts()["Suppliers"] == 0                     # validation alone saves nothing
    btn = at.button(key="up_import_btn")
    assert not btn.disabled
    at = btn.click().run()
    assert not at.exception and R.table_counts()["Suppliers"] == 5
    assert any("Imported 5" in s.value for s in at.success)


def test_upload_page_blocks_reimport_of_same_file(db):
    do_import("suppliers")
    at = go(login(), "Data Upload")
    at = upload(at, "suppliers", "s.csv", example_bytes("suppliers"))
    assert at.button(key="up_import_btn").disabled
    assert any("already imported" in w.value for w in at.warning)


def test_upload_page_shows_bad_file_errors(db):
    at = go(login(), "Data Upload")
    at = upload(at, "purchase_orders", "bad.csv", b"po_id,product\nP1,Pen")
    assert any("Missing required column" in e.value for e in at.error)
    assert not [b for b in at.button if b.key == "up_import_btn"]   # no import button for an unusable file


def test_upload_page_reports_row_errors_and_disables_when_nothing_valid(db):
    at = go(login(), "Data Upload")
    at = upload(at, "purchase_orders", "bad.csv", (PO_HEAD + "P1,Pen,abc,1,Ops,not-a-date").encode())
    assert at.button(key="up_import_btn").disabled and R.table_counts()["Purchase Orders"] == 0


@pytest.mark.parametrize("label", ["Overview", "Fraud Alerts", "Invoice History", "Product History",
                                   "Supplier Analysis", "AI Assistant", "Reports", "Data Upload"])
def test_every_page_works_with_real_imported_data(db, label):
    import_all()
    at = go(login(), label)
    assert not at.exception, at.exception
    assert f"<h1>{label}</h1>" in md(at)
    if label not in ("AI Assistant", "Data Upload"):
        assert "LIVE DATA" in md(at) and "DEMO DATA" not in md(at)


def test_overview_shows_real_numbers_not_demo(db):
    import_all()
    at = login()
    text = md(at)
    assert "LIVE DATA" in text and "650" not in text            # demo total is 650; real total is 10
    assert "10 unscored" in text.replace("&middot;", "·") or "10 unscored" in text


def test_stored_data_tab_lists_every_table(db):
    import_all()
    at = go(login(), "Data Upload")
    for label in R.TABLE_LABELS:
        at = at.selectbox(key="sd_table").set_value(label).run()
        assert not at.exception
