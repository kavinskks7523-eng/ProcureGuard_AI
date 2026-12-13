"""Phase 9: one continuous walk through every module, from login to report download and logout (FICTIONAL EX- data)."""
import pytest

from database.db import get_connection
from services import repository as Rp
from tests.test_data_import import EXAMPLES, db, go, login, md, upload  # noqa: F401
from tests.test_fraud import fdb  # noqa: F401


def test_full_application_walkthrough(db):
    at = login()
    assert not at.exception and "DEMO DATA" in md(at)                                    # 1-2 login, dashboard on demo data
    for k in ["suppliers", "purchase_orders", "invoices", "payments"]:                  # 3 upload through the UI
        at = go(at, "Data Upload")
        at = upload(at, k, f"{k}.csv", (EXAMPLES / f"fraud_{k}_example.csv").read_bytes())
        assert not at.exception
        at = at.button(key="up_import_btn").click().run()
        assert not at.exception, k
    assert Rp.table_counts()["Invoices"] == 51
    at = go(at, "Overview")
    assert "LIVE DATA" in md(at) and "DEMO DATA" not in md(at)
    at = go(at, "Invoice History")                                                       # 4
    assert not at.exception and "Invoice History" in md(at)
    at = go(at, "Product History")                                                       # 5
    assert not at.exception
    at = go(at, "Fraud Alerts")                                                          # 6-7 detection, save, alerts
    at.button(key="de_run").click().run()
    at.button(key="de_save").click().run()
    assert not at.exception and any("saved" in s.value for s in at.success)
    at = go(at, "Fraud Alerts")
    at = at.selectbox(key="fa_detail").run()
    aid = at.selectbox(key="fa_detail").value
    at.text_area(key="ra_notes_0").set_value("integration test review").run()
    at.button(key="ra_under_review").click().run()
    assert not at.exception
    with get_connection() as c:
        assert c.execute("SELECT status FROM fraud_alerts WHERE alert_id=?", (aid,)).fetchone()[0] == "Under Review"
    at = go(at, "Supplier Analysis")                                                     # 8
    assert not at.exception and len(at.tabs) == 5
    at = go(at, "AI Assistant")                                                          # 9
    at.chat_input[0].set_value("What is the total procurement value?").run()
    assert not at.exception and "314,425.65" in md(at)
    at = go(at, "Reports")                                                               # 10
    for k in ("transactions", "alerts", "high_risk", "suppliers", "invoices"):
        at.selectbox(key="rp_kind").set_value(k).run()
        assert not at.exception and at.get("download_button"), k
    counts = Rp.table_counts()
    assert counts["Invoices"] == 51 and counts["Suppliers"] == 8                         # records intact
    at = go(at, "Overview")
    next(b for b in at.sidebar.button if "Logout" in b.label).click().run()               # logout blocks the app again
    assert not at.exception and at.text_input(key="login_identifier") and "Overview" not in [r for r in at.sidebar.radio]
