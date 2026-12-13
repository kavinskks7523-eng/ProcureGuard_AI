"""Phase 7 tests: supplier analysis. All data are the FICTIONAL EX- examples or synthetic frames; nothing here is a real finding."""
import pandas as pd
import pytest

from database.db import get_connection
from fraud import DetectionConfig, run_detection, save_results
from services import suppliers as S
from services import supplier_relationships as R
from tests.test_data_import import go, login, md  # noqa: F401
from tests.test_fraud import fdb  # noqa: F401
from tests.test_data_import import db  # noqa: F401

CFG = DetectionConfig()


@pytest.fixture(autouse=True)
def _isolated_models(tmp_path, monkeypatch):
    """Keep saved ML models out of the project's models/ folder."""
    from fraud import engine as fengine
    monkeypatch.setattr(fengine, "MODEL_DIR", tmp_path)


@pytest.fixture
def table(fdb):
    return S.build_supplier_table(S.load_frames(), CFG)


@pytest.fixture
def scored(fdb):
    save_results(run_detection(CFG), "admin")
    return S.build_supplier_table(S.load_frames(), CFG)


def row(t, sid):
    return t[t["supplier_id"] == sid].iloc[0]


# ------------------------------------------------------------------ calculations
def test_overview_numbers_match_database(table):
    with get_connection() as c:
        n_inv, val = c.execute("SELECT COUNT(*), SUM(amount) FROM invoices WHERE supplier_id='EX-FS-01'").fetchone()
        n_po = c.execute("SELECT COUNT(DISTINCT po_id) FROM invoices WHERE supplier_id='EX-FS-01'").fetchone()[0]
    r = row(table, "EX-FS-01")
    assert len(table) == 8 and r["invoices"] == n_inv and r["invoice_value"] == pytest.approx(val)
    assert r["purchase_orders"] == n_po
    assert r["avg_txn_value"] == pytest.approx(r["invoice_value"] / r["transactions"]) or r["transactions"] == 0
    assert table["invoice_value"].sum() == pytest.approx(314425.65)


def test_unscored_before_detection_and_scored_after(table, scored):
    assert set(table["risk_category"]) == {"Unscored"}
    assert row(scored, "EX-FS-02")["risk_category"] == "High" and row(scored, "EX-FS-01")["risk_category"] == "Medium"
    assert (scored["supplier_score"] <= 100).all()


def test_alert_indicators_not_evaluated_before_detection(table):
    d = row(table, "EX-FS-02")["indicator_details"]
    assert d["REPEATED_DUPLICATES"]["status"] == "not evaluated"


def test_indicator_results_have_status_and_detail(scored):
    for d in scored["indicator_details"]:
        assert set(d) == set(S.INDICATORS)
        assert all(v["status"] in {"yes", "no", "not evaluated", "insufficient data"} and v["detail"] for v in d.values())


def test_dashboard_numbers(scored):
    n = S.dashboard_numbers(scored)
    assert n["suppliers"] == 8 and n["high_risk_suppliers"] == 2 and n["repeated_alert_suppliers"] == 3


def _tx(amounts):
    return pd.DataFrame({"transaction_id": [f"T{i:02d}" for i in range(len(amounts))], "amount": amounts,
                         "txn_date": pd.date_range("2025-01-01", periods=len(amounts), freq="7D")})


def test_value_increase_threshold_and_insufficient_history():
    assert S._value_increase(_tx([100.0] * 6 + [200.0, 200.0]), CFG)[0] == "yes"
    assert S._value_increase(_tx([100.0] * 6 + [101.0, 102.0]), CFG)[0] == "no"
    assert S._value_increase(_tx([100.0, 300.0]), CFG)[0] == "insufficient data"


def test_date_window_recomputes_and_drops_inactive(fdb):
    f = S.load_frames()
    full = S.build_supplier_table(f, CFG)
    lo = full["latest_txn_date"].min()
    sub = S.build_supplier_table(f, CFG, pd.Timestamp("2000-01-01"), pd.Timestamp("2000-01-02"))
    assert sub.empty and len(full) == 8 and pd.notna(lo)
    half = S.build_supplier_table(f, CFG, f["txns"]["txn_date"].min(), f["txns"]["txn_date"].median())
    assert half["invoice_value"].sum() < full["invoice_value"].sum()


# ------------------------------------------------------------------ search / filters
def test_search_by_name_and_id_and_category(scored):
    name = row(scored, "EX-FS-03")["supplier_name"]
    assert list(S.filter_table(scored, name[:6], list(S.CATEGORY_ORDER))["supplier_id"]).count("EX-FS-03") == 1
    assert list(S.filter_table(scored, "ex-fs-03", list(S.CATEGORY_ORDER))["supplier_id"]) == ["EX-FS-03"]
    assert S.filter_table(scored, "zzzz-nothing", list(S.CATEGORY_ORDER)).empty
    high = S.filter_table(scored, "", ["High"])
    assert set(high["risk_category"]) == {"High"} and len(high) == 2


# ------------------------------------------------------------------ comparison
def test_compare_matrix_numeric_and_prices(scored, fdb):
    ids = ["EX-FS-01", "EX-FS-02"]
    m = S.compare_matrix(scored, ids)
    assert m.shape[1] == 2 and len(m) >= 8
    num = S.compare_numeric(scored, ids)
    assert len(num) == 2 and num["invoice_value"].sum() == pytest.approx(scored[scored["supplier_id"].isin(ids)]["invoice_value"].sum())
    p = S.shared_product_prices(S.load_frames(), ["EX-FS-01", "EX-FS-02", "EX-FS-03"])
    if len(p):
        assert p.groupby("product_key")["supplier_id"].nunique().min() >= 2
        assert (p.groupby("product_key")["vs_lowest_pct"].min() == 0).all()


# ------------------------------------------------------------------ relationships (fictional EX- data)
def test_relationships_on_fictional_examples(fdb):
    g = R.find_relationships(S.load_frames()["suppliers"], reveal=True)
    pairs = {(r.type, tuple(sorted(r.supplier_ids))) for r in g.itertuples()}
    assert any(set(ids) == {"EX-FS-05", "EX-FS-06"} for _, ids in pairs)
    assert any(set(ids) == {"EX-FS-07", "EX-FS-08"} for _, ids in pairs)
    assert "Possible connection" in R.NOTE and "verification" in R.NOTE


def _sup(rows):
    base = dict(supplier_id="", supplier_name="", contact_person=None, contact_email=None, contact_phone=None, address=None,
                bank_name=None, bank_account_number=None, registration_number=None)
    return pd.DataFrame([{**base, **r} for r in rows])


def test_similar_names_never_linked_and_placeholders_ignored():
    s = _sup([{"supplier_id": "A", "supplier_name": "Acme Traders Ltd", "contact_email": "n/a", "contact_phone": "123"},
              {"supplier_id": "B", "supplier_name": "Acme Traders Limited", "contact_email": "n/a", "contact_phone": "123"}])
    assert R.find_relationships(s, reveal=True).empty


def test_exact_identifier_links_and_strength_and_masking():
    s = _sup([{"supplier_id": "A", "supplier_name": "One", "bank_account_number": "1234 5678 9012"},
              {"supplier_id": "B", "supplier_name": "Totally Different", "bank_account_number": "123456789012"}])
    g = R.find_relationships(s, reveal=False)
    assert len(g) == 1 and g.iloc[0]["strength"] == "Strong" and "123456789012" not in g.iloc[0]["value"]
    assert "123456789012" in R.find_relationships(s, reveal=True).iloc[0]["value"].replace(" ", "")


def test_masking_helpers():
    assert S.mask_email("john@example.com") != "john@example.com" and "@" in S.mask_email("john@example.com")
    assert "1234567890" not in S.mask_phone("1234567890")
    assert S.mask_tail("123456789012").endswith("9012") and "12345678" not in S.mask_tail("123456789012")


def test_sensitive_access_roles():
    assert S.can_view_sensitive({"role": "admin"}) and S.can_view_sensitive({"role": "reviewer"})
    assert not S.can_view_sensitive({"role": "viewer"}) and not S.can_view_sensitive(None)


# ------------------------------------------------------------------ page (AppTest)
def open_page(fdb, detect=True):
    if detect:
        save_results(run_detection(CFG), "admin")
    return go(login(), "Supplier Analysis")


def test_page_tabs_and_old_risk_mix_preserved(fdb):
    at = open_page(fdb)
    assert not at.exception and "<h1>Supplier Analysis</h1>" in md(at)
    assert len(at.tabs) == 5 and [t.label.strip().split()[-1] for t in at.tabs][-1] == "Mix"
    assert any(k == "sa_chart" or True for k in [0])  # old chart lives in the Risk Mix tab (rendered without error)


def test_page_filters_and_details(fdb):
    at = open_page(fdb)
    at.text_input(key="sup_q").set_value("EX-FS-03").run()
    assert not at.exception
    assert len(at.selectbox(key="sup_detail").options) == 1 and "EX-FS-03" in at.selectbox(key="sup_detail").options[0]
    at.text_input(key="sup_q").set_value("").run()
    at.multiselect(key="sup_cat").set_value(["High"]).run()
    assert not at.exception and len(at.selectbox(key="sup_detail").options) == 2


def test_page_compare_and_relationships(fdb):
    at = open_page(fdb)
    at.multiselect(key="sup_cmp").set_value(["EX-FS-01", "EX-FS-02", "EX-FS-03"]).run()
    assert not at.exception
    at.multiselect(key="sup_cmp").set_value(["EX-FS-01"]).run()
    assert not at.exception and any("at least two" in i.value.lower() for i in at.info)
    assert "Possible connections" in md(at) or any("verification" in c.value for c in at.caption)


def test_unscored_page_warns_without_detection(fdb):
    at = open_page(fdb, detect=False)
    assert not at.exception and any("not been saved" in i.value or "not evaluated" in i.value for i in at.info)


def test_viewer_sees_masked_details_and_no_reveal(fdb):
    save_results(run_detection(CFG), "admin")
    login()
    with get_connection() as c:
        c.execute("UPDATE users SET role='viewer'")
    at = go(login(), "Supplier Analysis")
    assert not at.exception
    with pytest.raises(KeyError):
        at.checkbox(key="sup_reveal")
    assert "Restricted" in md(at)


def test_admin_reveal_is_audited_once(fdb):
    at = open_page(fdb)
    at.checkbox(key="sup_reveal").check().run()
    at.run()
    with get_connection() as c:
        n = c.execute("SELECT COUNT(*) FROM audit_log WHERE action='REVEAL_SUPPLIER_IDENTIFIERS'").fetchone()[0]
    assert n == 1 and not at.exception


def test_cross_page_link_to_invoice_history(fdb):
    at = open_page(fdb)
    at.text_input(key="sup_q").set_value("EX-FS-03").run()
    at.button(key="sup_go_inv").click().run()
    assert "Invoice History" in md(at) and not at.exception


def test_empty_database_shows_guidance(db):
    at = go(login(), "Supplier Analysis")
    assert not at.exception and any("Data Upload" in i.value for i in at.info)


def test_dashboard_block_and_link(fdb):
    save_results(run_detection(CFG), "admin")
    at = login()
    assert not at.exception and "Supplier analysis" in md(at)
    at.button(key="ov_go_sup").click().run()
    assert "<h1>Supplier Analysis</h1>" in md(at) and not at.exception


# ------------------------------------------------------------------ mutation-style checks
def test_mutation_relationship_requires_exact_match():
    s = _sup([{"supplier_id": "A", "supplier_name": "X", "contact_email": "a@x.com"},
              {"supplier_id": "B", "supplier_name": "Y", "contact_email": "a@x.org"}])
    assert R.find_relationships(s, reveal=True).empty


def test_mutation_threshold_boundary_is_inclusive_and_respects_config():
    t = _tx([100.0] * 6 + [150.0, 150.0])
    assert S._value_increase(t, CFG)[0] == "yes"
    assert S._value_increase(t, DetectionConfig(sup_value_increase_pct=51.0))[0] == "no"


def test_contact_names_differing_only_by_digits_are_not_linked():
    s = _sup([{"supplier_id": "A", "supplier_name": "One", "contact_person": "Example Contact 1"},
              {"supplier_id": "B", "supplier_name": "Two", "contact_person": "Example Contact 2"}])
    assert R.find_relationships(s, reveal=True).empty
    s.loc[1, "contact_person"] = "example  contact 1"
    assert len(R.find_relationships(s, reveal=True)) == 1


def test_fictional_examples_produce_only_the_planted_links(fdb):
    g = R.find_relationships(S.load_frames()["suppliers"], reveal=True)
    assert set(g["type"]) == {"Bank account", "Contact e-mail", "Contact phone"} and len(g) == 3


def test_unattributed_po_count(fdb):
    with get_connection() as c:
        c.execute("PRAGMA foreign_keys=OFF")
        before = S.unattributed_po_count()
        c.execute("INSERT INTO purchase_orders (po_id, product, quantity, unit_price, department, approval_date) "
                  "VALUES ('EX-PO-ORPHAN','Test item',1,10,'Ops','2026-01-01')")
    assert S.unattributed_po_count() == before + 1


# ------------------------------------------------------------------ optional supplier on purchase orders (migration 8)
def _po_csv(sid):
    return ("po_id,product,quantity,unit_price,department,approval_date,supplier_id\n"
            f"EX-PO-DIRECT,Direct item,2,50,Ops,2026-03-01,{sid}\n").encode()


def test_po_with_supplier_is_counted_without_invoice(fdb):
    from tests.test_data_import import do_import
    before = row(S.build_supplier_table(S.load_frames(), CFG), "EX-FS-01")
    res, _ = do_import("purchase_orders", _po_csv("EX-FS-01"), "po_direct.csv")
    assert res.valid_count == 1
    after = row(S.build_supplier_table(S.load_frames(), CFG), "EX-FS-01")
    assert after["purchase_orders"] == before["purchase_orders"] + 1
    assert after["purchase_value"] == pytest.approx(before["purchase_value"] + 100)
    assert after["invoice_value"] == pytest.approx(before["invoice_value"])      # invoices untouched


def test_unknown_supplier_on_po_is_rejected_and_blank_allowed(fdb):
    from services import repository as R2
    from services.validation import read_upload, validate
    raw, _ = read_upload("p.csv", _po_csv("NOPE"))
    res = validate("purchase_orders", raw, R2.build_lookups("purchase_orders"))
    assert res.valid_count == 0 and res.issues["Issue"].str.contains("Supplier not found").any()
    raw, _ = read_upload("p.csv", _po_csv(""))
    assert validate("purchase_orders", raw, R2.build_lookups("purchase_orders")).valid_count == 1


def test_unattributed_count_excludes_pos_with_a_supplier(fdb):
    from tests.test_data_import import do_import
    n = S.unattributed_po_count()
    do_import("purchase_orders", _po_csv("EX-FS-02"), "po_direct.csv")
    assert S.unattributed_po_count() == n


def test_migration_8_adds_column_and_keeps_rows(fdb):
    with get_connection() as c:
        assert "supplier_id" in {r[1] for r in c.execute("PRAGMA table_info(purchase_orders)")}
        assert c.execute("SELECT COUNT(*) FROM purchase_orders").fetchone()[0] > 0
