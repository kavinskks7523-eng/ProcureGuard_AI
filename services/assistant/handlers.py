"""One handler per supported question. Every handler reads the existing database through the existing services
(history, alerts, suppliers, fraud settings) or through the fixed read-only SELECTs below, and builds its answer ONLY from
what it retrieved. Nothing is invented: when data is missing the handler says so."""
from __future__ import annotations

import re

import pandas as pd
import streamlit as st

from config.settings import CURRENCY, PRICE_UNUSUAL_PCT
from fraud.explain import alert_reason
from fraud.settings_store import load_config
from services import alerts as A
from services import data_provider as dp
from services import history as H
from services import suppliers as S
from services.assistant import db
from services.assistant.intents import (AWAITING, COMPARE_SUPPLIERS, DUPLICATES, EXAMPLES, EXPLAIN, HELP, HIGH_VALUE_PO, PRICE_COMPARE,
                                        PRICE_INCREASES, REPEATED_PAY, SUMMARY, SUPPLIER_ALERTS, TOP_RISK, TOTAL_VALUE, Parsed, SAFE_REF)
from services.assistant.models import FINDING, INDICATOR, INDICATOR_NOTE, INFO, UNAVAILABLE, Answer

NO_DATA = ("There are no imported procurement records yet, so I have nothing to answer from. "
           "Import Suppliers, Purchase Orders, Invoices and Payments on the **Data Upload** page first.")
NOT_DETECTED = "Fraud detection has not been run and saved yet (Fraud Alerts → Detection Engine), so risk scores and alerts do not exist."


_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()<>#+!|~$&])")


def esc(x) -> str:
    """Escape Markdown so imported text (supplier or product names, invoice numbers) is shown literally and cannot make links or images."""
    return _MD_SPECIAL.sub(r"\\\1", str(x))


def money(x) -> str:
    return f"{CURRENCY}{float(x):,.2f}"


def has_data() -> bool:
    return db.scalar("SELECT COUNT(*) FROM invoices") > 0


def detection_saved() -> bool:
    return db.scalar("SELECT COUNT(*) FROM transaction_risk") > 0


def alert_frame() -> pd.DataFrame:
    return A._db_frame(dp._version())          # database alerts only, never the demonstration alerts


def _money_cfg(*cols):
    return {c: st.column_config.NumberColumn(c, format=f"{CURRENCY}%.2f") for c in cols}


def _stat(n: int, word: str) -> str:
    return f"{n:,} {word}{'' if n == 1 else 's'}"


# ------------------------------------------------------------------ 1. highest risk invoices
_TOP_RISK_SQL = """
SELECT i.invoice_id, i.invoice_number AS invoice, s.supplier_name AS supplier, t.amount,
       COALESCE(r.risk_score, t.risk_score) AS risk_score, COALESCE(r.risk_category, t.risk_category) AS category, t.txn_date AS date
FROM transactions t
JOIN invoices i ON i.invoice_id = t.invoice_id
JOIN suppliers s ON s.supplier_id = t.supplier_id
LEFT JOIN transaction_risk r ON r.transaction_id = t.transaction_id
WHERE COALESCE(r.risk_score, t.risk_score) IS NOT NULL
ORDER BY risk_score DESC, t.amount DESC, i.invoice_id LIMIT ?
"""


def top_risk(p: Parsed) -> Answer:
    if not has_data():
        return Answer(NO_DATA, UNAVAILABLE, TOP_RISK)
    df = db.query(_TOP_RISK_SQL, (p.top_n,))
    if df.empty:
        return Answer(NOT_DETECTED, UNAVAILABLE, TOP_RISK)
    df = df.drop(columns="invoice_id")
    return Answer(f"The {len(df)} invoice(s) with the highest stored risk scores are listed below (scores 0-100, from the latest saved detection run). "
                  f"{INDICATOR_NOTE}", INDICATOR, TOP_RISK, df, [f"invoice {x}" for x in df["invoice"]], _money_cfg("amount"), ["category"])


# ------------------------------------------------------------------ 2. duplicate invoices
def duplicates(p: Parsed) -> Answer:
    if not has_data():
        return Answer(NO_DATA, UNAVAILABLE, DUPLICATES)
    g = H.duplicate_groups(H.get_invoices())
    if g.empty:
        return Answer("No two stored invoices share an invoice number (ignoring case and punctuation).", FINDING, DUPLICATES)
    same = int((g["Type"] == "Same supplier").sum())
    g = g.head(p.top_n)
    out = g[["Type", "Invoice numbers", "Invoices", "Suppliers", "Total amount"]]
    return Answer(f"{_stat(len(g), 'group')} of invoices share an invoice number ({same} with the same supplier). Shared numbers are possible duplicates "
                  f"to verify, not confirmed duplicates. {INDICATOR_NOTE}", INDICATOR, DUPLICATES, out,
                  [f"invoice {x}" for x in g["Invoice IDs"].str.split(", ").explode().head(30)], _money_cfg("Total amount"), [])


# ------------------------------------------------------------------ 3. suppliers with most alerts
def supplier_alerts(p: Parsed) -> Answer:
    if not has_data():
        return Answer(NO_DATA, UNAVAILABLE, SUPPLIER_ALERTS)
    f = alert_frame()
    if f.empty:
        return Answer(NOT_DETECTED if not detection_saved() else "The latest detection run produced no alerts.", UNAVAILABLE, SUPPLIER_ALERTS)
    f = f.assign(active=~f["status"].isin(S.INACTIVE_STATUSES), high=f["risk_category"].eq("High"))
    g = (f.groupby(["supplier_id", "supplier_name"]).agg(alerts=("alert_id", "nunique"), active=("active", "sum"), high=("high", "sum"),
                                                          avg_risk=("risk_score", "mean")).reset_index()
         .sort_values(["alerts", "high", "avg_risk"], ascending=False).head(p.top_n))
    g["avg_risk"] = g["avg_risk"].round(1)
    out = g.rename(columns={"supplier_id": "supplier ID", "supplier_name": "supplier", "active": "active alerts", "high": "high-risk alerts", "avg_risk": "avg risk"})
    return Answer(f"Suppliers ranked by number of stored alerts. Active means not marked False Positive or Closed. {INDICATOR_NOTE}",
                  INDICATOR, SUPPLIER_ALERTS, out, [f"supplier {x}" for x in g["supplier_id"]],
                  {"avg risk": st.column_config.NumberColumn("avg risk", format="%.1f")}, [])


# ------------------------------------------------------------------ 4. explain an invoice
_INV_SQL = """
SELECT i.invoice_id, i.invoice_number, s.supplier_name, i.amount, i.invoice_date, t.transaction_id
FROM invoices i JOIN suppliers s ON s.supplier_id = i.supplier_id LEFT JOIN transactions t ON t.invoice_id = i.invoice_id
WHERE lower(i.invoice_number) = lower(?) OR lower(i.invoice_id) = lower(?) ORDER BY i.invoice_id LIMIT 3
"""


def explain_invoice(p: Parsed) -> Answer:
    if not has_data():
        return Answer(NO_DATA, UNAVAILABLE, EXPLAIN)
    if not p.invoice_ref or not SAFE_REF.match(p.invoice_ref):
        return Answer("Which invoice? Please include the invoice number, for example: *Why is invoice INV-1005 high risk?*", UNAVAILABLE, EXPLAIN)
    inv = db.query(_INV_SQL, (p.invoice_ref, p.invoice_ref))
    if inv.empty:
        return Answer(f"I could not find an invoice numbered **{esc(p.invoice_ref)}** in the database, so I cannot explain it.", UNAVAILABLE, EXPLAIN)
    frame = alert_frame()
    parts, ev, rows = [], [], []
    for r in inv.itertuples():
        head = f"**Invoice {esc(r.invoice_number)}** ({esc(r.supplier_name)}, {money(r.amount)}, dated {r.invoice_date})"
        risk = A.transaction_risk(r.transaction_id) if r.transaction_id else None
        mine = frame[frame["transaction_id"] == r.transaction_id] if r.transaction_id else frame.iloc[0:0]
        ev.append(f"invoice {r.invoice_number}")
        if risk is None and mine.empty:
            parts.append(f"{head}: " + ("no risk score or alert is stored for this invoice."
                                         if detection_saved() else NOT_DETECTED))
            continue
        reasons = list(dict.fromkeys(x for x in mine["reason"].tolist() if x))
        score = f"risk score **{risk['risk_score']:.0f}/100 ({risk['risk_category']})**" if risk else "no stored risk score"
        if reasons:
            parts.append(f"{head} has {score} because these indicators were detected:\n\n" + "\n".join(f"- {esc(x)}" for x in reasons))
            ev += [f"alert {a}" for a in mine["alert_id"].tolist()]
        else:
            parts.append(f"{head} has {score}; no individual indicator is stored for it.")
        rows.append(r.invoice_number)
    text = "\n\n".join(parts) + f"\n\n{INDICATOR_NOTE}" if rows else "\n\n".join(parts)
    return Answer(text, INDICATOR if rows else UNAVAILABLE, EXPLAIN, None, ev)


# ------------------------------------------------------------------ 5/6. product prices
STOP = set("what which show the current product price prices previous past earlier history compare comparison with and for how has have did was are "
           "unusual increase increases increased from change changes changed of to is in a an our me my all any list latest recent against vs versus than".split())


def _purchases():
    purchases, links = H.get_purchases()
    if purchases.empty:
        return purchases, purchases, links
    return purchases, H.analyze_prices(purchases), links


def _find_products(q: str, purchases: pd.DataFrame) -> list[str]:
    ql = q.casefold()
    names = purchases.drop_duplicates("product_key")[["product_key", "product", "product_id"]]
    hits = [r.product_key for r in sorted(names.itertuples(), key=lambda r: -len(str(r.product))) if str(r.product).casefold() in ql]
    hits += [r.product_key for r in names.itertuples() if r.product_id and str(r.product_id).casefold() in ql]
    if hits:
        return list(dict.fromkeys(hits))
    words = [w for w in re.findall(r"[a-z0-9]{3,}", ql) if w not in STOP]
    sets = [k for k in (H.search_product_keys(purchases, w) for w in words) if k and len(k) < len(set(purchases["product_key"]))]
    return list(set.intersection(*sets)) if sets else []


def price_compare(p: Parsed) -> Answer:
    purchases, analyzed, links = _purchases()
    if purchases.empty:
        return Answer(NO_DATA, UNAVAILABLE, PRICE_COMPARE)
    keys = _find_products(p.raw, purchases)
    if not keys:
        names = purchases.drop_duplicates("product_key")["product"].head(12).tolist()
        return Answer("Which product? I could not match a product name in your question. Products on record include: " + ", ".join(f"*{esc(n)}*" for n in names)
                      + ". Try: *Compare the current price of <product> with previous prices.*", UNAVAILABLE, PRICE_COMPARE)
    texts, frames, ev = [], [], []
    for k in keys[:3]:
        g = analyzed[analyzed["product_key"] == k].sort_values(["approval_date", "po_id"])
        last = g.iloc[-1]
        if len(g) == 1:
            texts.append(f"**{esc(last['product'])}** has only one recorded purchase ({money(last['unit_price'])} on {last['approval_date']:%d %b %Y}), so there is no earlier price to compare.")
        else:
            prev = g.iloc[-2]
            texts.append(f"**{esc(last['product'])}**: the latest recorded unit price is {money(last['unit_price'])} ({last['approval_date']:%d %b %Y}, PO {last['po_id']}), "
                         f"versus {money(prev['unit_price'])} on the previous purchase ({last['vs_previous_pct']:+.1f}%) and a median of "
                         f"{money(last['baseline'])} over {len(g) - 1} earlier purchase(s) ({last['vs_history_pct']:+.1f}%). Classification: **{last['level']}**.")
        frames.append(g)
        ev += [f"PO {x}" for x in g["po_id"]]
    t = pd.concat(frames)[["product", "approval_date", "po_id", "unit_price", "prev_price", "vs_previous_pct", "level"]].copy()
    t["approval_date"] = t["approval_date"].dt.strftime("%Y-%m-%d")
    t = t.rename(columns={"approval_date": "date", "po_id": "PO", "unit_price": "unit price", "prev_price": "previous price", "vs_previous_pct": "vs previous %"})
    t["vs previous %"] = t["vs previous %"].round(1)
    return Answer("\n\n".join(texts) + "\n\nA price rise is an indicator to check (new contract, currency, quantity), not proof of overcharging. " + INDICATOR_NOTE,
                  INDICATOR, PRICE_COMPARE, t, ev, _money_cfg("unit price", "previous price"), ["level"])


def price_increases(p: Parsed) -> Answer:
    purchases, analyzed, links = _purchases()
    if purchases.empty:
        return Answer(NO_DATA, UNAVAILABLE, PRICE_INCREASES)
    u = analyzed[(analyzed["level"] == "Unusual") & (analyzed["change_pct"] > 0)].sort_values("change_pct", ascending=False).head(p.top_n)
    if u.empty:
        return Answer(f"No purchase is priced {PRICE_UNUSUAL_PCT:g}% or more above its previous or median earlier price.", FINDING, PRICE_INCREASES)
    t = u[["product", "approval_date", "po_id", "prev_price", "unit_price", "change_pct", "suppliers"]].copy()
    t["approval_date"] = t["approval_date"].dt.strftime("%Y-%m-%d")
    t["change_pct"] = t["change_pct"].round(1)
    t = t.rename(columns={"approval_date": "date", "po_id": "PO", "prev_price": "previous price", "unit_price": "unit price", "change_pct": "increase %", "suppliers": "supplier(s)"})
    return Answer(f"{_stat(len(t), 'purchase')} priced at least {PRICE_UNUSUAL_PCT:g}% above the previous or median earlier price (the larger of the two changes; "
                  f"initial demonstration threshold). {INDICATOR_NOTE}", INDICATOR, PRICE_INCREASES, t, [f"PO {x}" for x in t["PO"]],
                  _money_cfg("previous price", "unit price"), [])


# ------------------------------------------------------------------ 7. awaiting review
def awaiting(p: Parsed) -> Answer:
    if not has_data():
        return Answer(NO_DATA, UNAVAILABLE, AWAITING)
    f = alert_frame()
    pend = f[f["status"].isin(["Open", "Under Review"])]
    if f.empty:
        return Answer(NOT_DETECTED if not detection_saved() else "The latest detection run produced no alerts, so nothing awaits review.", UNAVAILABLE, AWAITING)
    if pend.empty:
        return Answer("No alert is awaiting review: every stored alert is Resolved, False Positive or Closed.", FINDING, AWAITING)
    g = (pend.groupby("transaction_id").agg(invoice=("invoice_number", "first"), supplier=("supplier_name", "first"), amount=("amount", "first"),
                                            score=("risk_score", "first"), category=("risk_category", "first"), alerts=("alert_id", "nunique"),
                                            status=("status", lambda s: ", ".join(sorted(set(s))))).reset_index(drop=True)
         .sort_values(["score", "amount"], ascending=False).head(p.top_n))
    return Answer(f"{_stat(int(pend['transaction_id'].nunique()), 'transaction')} ({_stat(int(pend['alert_id'].nunique()), 'alert')}) await review "
                  f"(status Open or Under Review). Showing the highest-scoring ones. Reviews are done on the Fraud Alerts page.", FINDING, AWAITING, g,
                  [f"invoice {x}" for x in g["invoice"]], _money_cfg("amount"), ["category", "status"])


# ------------------------------------------------------------------ 8. total procurement value
def total_value(p: Parsed) -> Answer:
    if not has_data():
        return Answer(NO_DATA, UNAVAILABLE, TOTAL_VALUE)
    inv = db.query("SELECT COUNT(*) AS n, COALESCE(SUM(amount),0) AS v FROM invoices").iloc[0]
    po = db.query("SELECT COUNT(*) AS n, COALESCE(SUM(quantity*unit_price),0) AS v FROM purchase_orders").iloc[0]
    pay = db.query("SELECT COUNT(*) AS n, COALESCE(SUM(amount),0) AS v FROM payments WHERE payment_status='Completed'").iloc[0]
    sup = db.scalar("SELECT COUNT(*) FROM suppliers")
    t = pd.DataFrame({"measure": ["Invoiced value (total procurement value)", "Purchase order value", "Completed payments"],
                      "records": [int(inv.n), int(po.n), int(pay.n)], "amount": [inv.v, po.v, pay.v]})
    return Answer(f"The total procurement value, counted as the value of all stored invoices, is **{money(inv.v)}** across {_stat(int(inv.n), 'invoice')} "
                  f"and {_stat(int(sup), 'supplier')}. For reference, purchase orders total {money(po.v)} and completed payments {money(pay.v)}.",
                  FINDING, TOTAL_VALUE, t, ["all invoices", "all purchase orders", "all completed payments"], _money_cfg("amount"), [])


# ------------------------------------------------------------------ 9. recent high-value purchase orders
_PO_SQL = """
SELECT po_id, product, quantity, unit_price, quantity*unit_price AS value, department, approval_date AS date
FROM purchase_orders WHERE approval_date >= date(?, '-90 days') ORDER BY value DESC, po_id LIMIT ?
"""


def high_value_pos(p: Parsed) -> Answer:
    latest = db.scalar("SELECT MAX(approval_date) FROM purchase_orders")
    if latest is None:
        return Answer(NO_DATA if not has_data() else "There are no purchase orders on record.", UNAVAILABLE, HIGH_VALUE_PO)
    df = db.query(_PO_SQL, (latest, p.top_n))
    limit = load_config().approval_limit
    df["above demo approval limit"] = df["value"] > limit
    return Answer(f"Highest-value purchase orders approved in the 90 days up to the latest order on record ({latest}). The demonstration approval limit "
                  f"({money(limit)}, a placeholder) is shown for context; a large order is not itself a sign of fraud.", FINDING, HIGH_VALUE_PO, df,
                  [f"PO {x}" for x in df["po_id"]], _money_cfg("unit_price", "value"), [])


# ------------------------------------------------------------------ 10. compare suppliers
def mentioned_suppliers(q: str, sup: pd.DataFrame) -> list[str]:
    work, found = q.casefold(), []
    cands = sorted(sup.itertuples(), key=lambda r: -len(r.supplier_name))
    for r in cands:
        n = r.supplier_name.casefold()
        if n in work:
            found.append(r.supplier_id); work = work.replace(n, " ")
    for r in cands:
        if r.supplier_id not in found and re.search(rf"(?<![a-z0-9]){re.escape(r.supplier_id.casefold())}(?![a-z0-9])", work):
            found.append(r.supplier_id)
    return found


def compare_suppliers(p: Parsed) -> Answer:
    if not has_data():
        return Answer(NO_DATA, UNAVAILABLE, COMPARE_SUPPLIERS)
    t = S.get_supplier_table(load_config())
    ids = mentioned_suppliers(p.raw, t[["supplier_id", "supplier_name"]])[:4]
    if len(ids) < 2:
        names = t.sort_values("invoice_value", ascending=False)["supplier_name"].head(8).tolist()
        return Answer("Which suppliers? I need two or more supplier names or IDs, for example: *Compare Supplier A and Supplier B*. "
                      "Suppliers on record include: " + ", ".join(f"*{esc(n)}*" for n in names) + ".", UNAVAILABLE, COMPARE_SUPPLIERS)
    m = S.compare_matrix(t, ids).reset_index().rename(columns={"index": "measure"})
    m.columns = ["measure"] + list(m.columns[1:])
    return Answer("Comparison of the named suppliers from stored records. Risk indicator rows are signals for review, not evidence of wrongdoing. "
                  + S.DISCLAIMER, INDICATOR, COMPARE_SUPPLIERS, m.astype(str), [f"supplier {x}" for x in ids], {}, [])


# ------------------------------------------------------------------ 11. repeated payment amounts
_REPEAT_SQL = """
SELECT a.alert_id, a.rule_code, a.evidence, i.invoice_number AS invoice, s.supplier_name AS supplier, t.amount, a.severity, a.status
FROM fraud_alerts a JOIN transactions t ON t.transaction_id = a.transaction_id JOIN invoices i ON i.invoice_id = t.invoice_id
JOIN suppliers s ON s.supplier_id = t.supplier_id WHERE a.rule_code = 'REPEATED_AMOUNT' ORDER BY t.amount DESC, a.alert_id LIMIT ?
"""


def repeated_payments(p: Parsed) -> Answer:
    if not has_data():
        return Answer(NO_DATA, UNAVAILABLE, REPEATED_PAY)
    df = db.query(_REPEAT_SQL, (p.top_n,))
    if df.empty:
        return Answer("No repeated-payment-amount indicator is stored." if detection_saved() else NOT_DETECTED,
                      FINDING if detection_saved() else UNAVAILABLE, REPEATED_PAY)
    df["why"] = [alert_reason(c, e) for c, e in zip(df["rule_code"], df["evidence"])]
    ev = [f"alert {x}" for x in df["alert_id"]]
    out = df[["invoice", "supplier", "amount", "severity", "status", "why"]]
    return Answer(f"{_stat(len(out), 'invoice')} carry the repeated-payment-amount indicator (the same amount paid repeatedly to a supplier). {INDICATOR_NOTE}",
                  INDICATOR, REPEATED_PAY, out, ev, _money_cfg("amount"), ["severity", "status"])


# ------------------------------------------------------------------ 12. summary of latest suspicious activity
def latest_summary(p: Parsed) -> Answer:
    if not has_data():
        return Answer(NO_DATA, UNAVAILABLE, SUMMARY)
    f = alert_frame()
    if f.empty:
        return Answer(NOT_DETECTED if not detection_saved() else "The latest detection run produced no alerts, so there is no suspicious activity to summarise.",
                      UNAVAILABLE, SUMMARY)
    s = A.summary(f)
    rec = A.recent_suspicious(f, min(p.top_n, 5))
    top = (f.groupby("supplier_name")["alert_id"].nunique().sort_values(ascending=False).head(3))
    text = (f"There are **{s['total']:,} stored alerts** on {s['suspicious_transactions']:,} transactions: {s['High']:,} High, {s['Medium']:,} Medium, "
            f"{s['Low']:,} Low risk; {s['pending']:,} await review. Suppliers with the most alerts: "
            + ", ".join(f"{esc(n)} ({c})" for n, c in top.items()) + f". The most recent suspicious transactions are listed below. {INDICATOR_NOTE}")
    t = rec[["date", "invoice_number", "supplier_name", "amount", "risk_score", "risk_category", "alerts"]].copy()
    t["date"] = pd.to_datetime(t["date"]).dt.strftime("%Y-%m-%d")
    t = t.rename(columns={"invoice_number": "invoice", "supplier_name": "supplier", "risk_score": "score", "risk_category": "category"})
    return Answer(text, INDICATOR, SUMMARY, t, [f"invoice {x}" for x in t["invoice"]], _money_cfg("amount"), ["category"])


def help_answer(p: Parsed) -> Answer:
    return Answer("I answer questions from the records stored in this application, for example:\n\n" + "\n".join(f"- {e}" for e in EXAMPLES)
                  + "\n- Why is invoice INV-1005 high risk?\n- Compare the current price of <product> with previous prices.\n- Show recent high-value purchase orders.\n"
                  "- Which invoices have repeated payment amounts?\n\nI only read data; I cannot change or delete anything.", INFO, HELP)


HANDLERS = {TOP_RISK: top_risk, DUPLICATES: duplicates, SUPPLIER_ALERTS: supplier_alerts, EXPLAIN: explain_invoice, PRICE_COMPARE: price_compare,
            PRICE_INCREASES: price_increases, AWAITING: awaiting, TOTAL_VALUE: total_value, HIGH_VALUE_PO: high_value_pos,
            COMPARE_SUPPLIERS: compare_suppliers, REPEATED_PAY: repeated_payments, SUMMARY: latest_summary, HELP: help_answer}
