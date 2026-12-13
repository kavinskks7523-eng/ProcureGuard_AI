"""Phase 9: reports and exports. FICTIONAL EX- data only."""
import io

import openpyxl
import pandas as pd
import pytest

from database.db import get_connection
from fraud import DetectionConfig, run_detection, save_results
from services import reports as R
from tests.test_data_import import db, go, login, md  # noqa: F401
from tests.test_fraud import fdb  # noqa: F401

U = {"username": "admin", "role": "admin"}


@pytest.fixture
def scored(fdb):
    save_results(run_detection(DetectionConfig()), "admin")
    return fdb


def test_all_five_reports_build_from_stored_data(scored):
    with get_connection() as c:
        inv_total = c.execute("SELECT SUM(amount) FROM invoices").fetchone()[0]
        n_alerts = c.execute("SELECT COUNT(*) FROM fraud_alerts").fetchone()[0]
    for k in R.REPORTS:
        r = R.build(k, U)
        assert r.title == R.REPORTS[k] and len(r.main) > 0 and r.generated_by == "admin" and R.DISCLAIMER in r.notes
        assert "data_source" in r.main.columns and set(r.main["data_source"]) == {R.EXAMPLE_LABEL}
        assert "Fictional example" in r.source
    assert R.build("transactions", U).main["amount"].sum() == pytest.approx(inv_total)
    assert len(R.build("alerts", U).main) == n_alerts
    assert (R.build("high_risk", U).main["risk_category"] == "High").all()
    assert R.build("invoices", U).main["amount"].sum() == pytest.approx(inv_total)
    assert len(R.build("suppliers", U).main) == 8


def test_date_window_filters_reports(scored):
    full = R.build("transactions", U)
    part = R.build("transactions", U, "2026-01-01", "2026-03-31")
    assert 0 < len(part.main) < len(full.main) and pd.to_datetime(part.main["date"]).max() <= pd.Timestamp("2026-03-31")
    with pytest.raises(R.ReportUnavailable):
        R.build("transactions", U, "2000-01-01", "2000-01-31")


def test_reports_exclude_sensitive_supplier_data(scored):
    for k in R.REPORTS:
        r = R.build(k, U)
        blob = " ".join(df.to_string() for df in r.sheets.values()) + " ".join(r.sheets)
        assert "EXFBANK0000000007" not in blob and "billing7@example-fs7.example" not in blob and "+1 555 020 0005" not in blob
        assert not {"contact_email", "contact_phone", "bank_account_number", "address"} & {c for df in r.sheets.values() for c in df.columns}


def test_excel_and_csv_files_are_valid_and_labelled(scored):
    r = R.build("alerts", U)
    wb = openpyxl.load_workbook(io.BytesIO(R.excel_bytes(r)))
    assert wb.sheetnames[0] == "Summary" and "Alerts" in wb.sheetnames
    cells = " ".join(str(c.value) for row in wb["Summary"].iter_rows() for c in row if c.value)
    assert "not confirmed fraud" in cells and "Fictional example" in cells and "ProcureGuard AI" in cells
    assert wb["Alerts"].max_row == len(r.main) + 1
    csv = pd.read_csv(io.BytesIO(R.csv_bytes(r)))
    assert len(csv) == len(r.main) and "data_source" in csv.columns


def test_exports_neutralise_spreadsheet_formulas(scored):
    r = R.build("transactions", U)
    r.sheets["Transactions"].loc[r.main.index[0], "product"] = "=HYPERLINK(\"http://x\")"
    ws = openpyxl.load_workbook(io.BytesIO(R.excel_bytes(r)))["Transactions"]
    vals = [c.value for row in ws.iter_rows() for c in row]
    assert "'=HYPERLINK(\"http://x\")" in vals and not any(isinstance(v, str) and v.startswith("=") for v in vals)
    assert b"'=HYPERLINK" in R.csv_bytes(r)


def test_demo_mode_labels_and_limits(db):
    r = R.build("transactions", U)                                           # empty database -> demonstration data
    assert r.source.startswith("DEMONSTRATION DATA") and set(r.main["data_source"]) == {R.DEMO_LABEL} and R.file_stem(r).endswith("_DEMO")
    for k in R.DB_ONLY:
        with pytest.raises(R.ReportUnavailable):
            R.build(k, U)


def test_high_risk_report_before_detection_is_unavailable(fdb):
    with pytest.raises(R.ReportUnavailable, match="detection"):
        R.build("high_risk", U)


def test_reports_page_and_download_audit(scored):
    at = go(login(), "Reports")
    assert not at.exception and "<h1>Reports</h1>" in md(at)
    for k in R.REPORTS:
        at.selectbox(key="rp_kind").set_value(k).run()
        assert not at.exception, k
    assert at.get("download_button")
    R.log_export(U, "alerts", "csv")
    with get_connection() as c:
        assert c.execute("SELECT COUNT(*) FROM audit_log WHERE action='EXPORT_REPORT'").fetchone()[0] == 1


def test_reports_page_empty_state(db):
    at = go(login(), "Reports")
    assert not at.exception and "DEMO DATA" in md(at)
    at.selectbox(key="rp_kind").set_value("suppliers").run()
    assert not at.exception and any("imported records" in i.value for i in at.info)
