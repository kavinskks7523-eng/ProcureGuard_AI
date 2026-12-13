"""Phase 4 tests: invoice history, product history, product_id support, migration 4."""
import sqlite3

import pandas as pd
import pytest

from database.db import get_connection, init_db, MIGRATIONS
from services import history as H
from services import repository as R
from services.schemas import DATASETS, template_csv
from tests.test_data_import import EXAMPLES, db, do_import, go, import_all, login, md  # noqa: F401

HIST = [("purchase_orders", "history_purchase_orders_example"),
        ("invoices", "history_invoices_example"),
        ("payments", "history_payments_example")]


@pytest.fixture
def loaded(db):
    import_all()
    for key, f in HIST:
        do_import(key, (EXAMPLES / f"{f}.csv").read_bytes(), f + ".csv")
    return db


# ------------------------------------------------------------------ migration / schema
def test_migration_4_upgrades_v3_db_and_is_rerunnable(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    monkeypatch.setenv("PROCUREGUARD_DB_PATH", str(path))
    conn = sqlite3.connect(path)
    for v, m in MIGRATIONS[:3]:
        (m(conn) if callable(m) else conn.executescript(m))
    conn.execute("PRAGMA user_version=3")
    conn.execute("INSERT INTO suppliers(supplier_id, supplier_name) VALUES('S1','Keep Me')")
    conn.commit(); conn.close()
    init_db()
    with get_connection() as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == 8
        assert "product_id" in {r[1] for r in c.execute("PRAGMA table_info(purchase_orders)")}
        assert c.execute("SELECT supplier_name FROM suppliers").fetchone()[0] == "Keep Me"
        MIGRATIONS[3][1](c); MIGRATIONS[4][1](c)  # rerun must not fail


def test_product_id_is_optional_in_template_and_upload(db):
    assert "product_id" in template_csv(DATASETS["purchase_orders"])
    spec = DATASETS["purchase_orders"]
    assert "product_id" not in [c.name for c in spec.columns if getattr(c, "required", False)]


# ------------------------------------------------------------------ invoice logic
def test_invoice_enrichment_and_duplicates(loaded):
    inv = H.get_invoices()
    assert len(inv) >= 24
    st_ = dict(zip(inv.invoice_id, inv.payment_status))
    assert st_["EX-INV-107"] == "Overpaid" and st_["EX-INV-108"] == "Partially Paid"
    r = inv[inv.invoice_id == "EX-INV-114"].iloc[0]
    assert r.days_after_po < 0 and r.vs_po_pct == pytest.approx(78.57, abs=0.01)
    g = H.duplicate_groups(inv)
    assert set(g["Type"]) == {"Same supplier", "Different suppliers"}
    same = inv[inv.number_key == H.normalise_number(pd.Series(["EX-2026-0101"])).iloc[0]]
    assert set(same.invoice_number) == {"EX-2026-0101", "EX2026-0101"}


def test_compare_invoices_shape(loaded):
    inv = H.get_invoices()
    sid = inv.groupby("supplier_id").size().idxmax()
    sub = inv[inv.supplier_id == sid]
    t = H.compare_invoices(sub, list(sub.invoice_id[:2]))
    assert t.shape[1] == 2 and len(t) > 3


# ------------------------------------------------------------------ product logic
def test_price_analysis_flags_known_spikes(loaded):
    purchases, links = H.get_purchases()
    a = H.analyze_prices(purchases, 25)
    s = H.product_summary(a, links)
    paper = s[s["product"].str.contains("paper", case=False)].iloc[0]
    assert paper["level"] == "Unusual" and paper["latest_change_pct"] != 0
    first = a.sort_values("approval_date").groupby("product_key").head(1)
    assert (first["level"] == "First purchase").all()
    # a higher threshold removes unusual flags
    assert (H.product_summary(H.analyze_prices(purchases, 100), links)["level"] == "Unusual").sum() == 0


def test_search_by_name_and_id(loaded):
    purchases, _ = H.get_purchases()
    assert H.search_product_keys(purchases, "PAPER")
    assert H.search_product_keys(purchases, "ex-prod-001")
    assert not H.search_product_keys(purchases, "zzz-nothing")


# ------------------------------------------------------------------ pages
def test_invoice_page_search_filter_detail_compare_duplicates(loaded):
    at = go(login(), "Invoice History")
    assert not at.exception and "LIVE DATA" in md(at) and "DEMO DATA" not in md(at)
    assert len(at.tabs) == 4
    at.text_input(key="ih_num").set_value("EX-INV-NOPE").run()
    assert not at.exception and any("No invoices match" in i.value for i in at.info)
    at.text_input(key="ih_num").set_value("EX2026-0101").run()   # matches both punctuation variants
    assert not at.exception and "2" in md(at)
    at.text_input(key="ih_num").set_value("").run()
    at.text_input(key="ih_sup").set_value("zzzz").run()
    assert not at.exception
    at.text_input(key="ih_sup").set_value("").run()
    at.checkbox(key="ih_dup_only").check().run()
    assert not at.exception
    at.checkbox(key="ih_dup_only").uncheck().run()
    at.multiselect(key="ih_status").set_value(["Overpaid"]).run()
    assert not at.exception
    at.multiselect(key="ih_status").set_value(["Paid", "Partially Paid", "Overpaid", "Pending", "Unpaid"]).run()
    assert at.selectbox(key="ih_detail_sel").options and not at.exception
    assert at.selectbox(key="ih_cmp_sup") and at.selectbox(key="ih_dup_sel")
    assert not at.exception


def test_invoice_details_show_overpaid_warning(loaded):
    at = go(login(), "Invoice History")
    at.selectbox(key="ih_detail_sel").set_value("EX-INV-107").run()
    assert not at.exception
    assert any("exceed" in w.value.lower() for w in at.warning)


def test_product_page_search_threshold_and_charts(loaded):
    at = go(login(), "Product History")
    assert not at.exception and "LIVE DATA" in md(at) and "DEMO DATA" not in md(at)
    assert any("unusual" in w.value.lower() for w in at.warning) or at.selectbox(key="ph_sel")
    at.text_input(key="ph_q").set_value("EX-PROD-001").run()
    assert not at.exception
    at.text_input(key="ph_q").set_value("nothing-matches-this").run()
    assert any("No products match" in i.value for i in at.info)
    at.text_input(key="ph_q").set_value("").run()
    at.checkbox(key="ph_unusual").check().run()
    assert not at.exception
    at.slider(key="ph_thr").set_value(100).run()
    assert not at.exception


@pytest.mark.parametrize("label", ["Invoice History", "Product History"])
def test_pages_ignore_demo_toggle_and_empty_db(db, label):
    at = go(login(), label)
    assert not at.exception and f"<h1>{label}</h1>" in md(at)
    assert "DEMO DATA" not in md(at) and at.info
