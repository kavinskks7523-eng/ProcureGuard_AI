"""Rule-based detection. Deterministic, explainable, NO machine learning in this module.

Each rule is a function ``rule(bundle, cfg) -> list[dict]`` of findings (see findings.py). A finding states a
FACT that matched a rule (e.g. "two invoices share a number"); it never states that fraud occurred.
"""
from __future__ import annotations

import hashlib

import pandas as pd

from fraud.config import DetectionConfig
from fraud.data import Bundle, norm_email, norm_phone, norm_text_key
from fraud.findings import make_finding, to_frame


def _m(v: float) -> str:
    return f"{v:,.2f}"


def _d(v) -> str:
    return "n/a" if pd.isna(v) else f"{v:%Y-%m-%d}"


def _first_txn(inv: pd.DataFrame) -> dict:
    """Stable anchor for supplier-level findings: the supplier's EARLIEST transaction."""
    x = inv[inv["transaction_id"].notna()].sort_values(["invoice_date", "invoice_id"])
    return x.groupby("supplier_id").first()[["transaction_id", "invoice_id", "supplier_name"]].to_dict("index")


# --------------------------------------------------------------------------- 1. duplicate invoices
def rule_duplicate_invoice(b: Bundle, cfg: DetectionConfig) -> list[dict]:
    inv, out = b.invoices, []
    # (a) same invoice number after ignoring case / spaces / punctuation
    for key, g in inv[inv["number_key"] != ""].groupby("number_key"):
        if len(g) < 2:
            continue
        same = g["supplier_id"].nunique() == 1
        sev = "High" if same else "Medium"
        for r in g.itertuples():
            others = g[g["invoice_id"] != r.invoice_id]
            kind = "the same supplier" if same else "different suppliers"
            out.append(make_finding(
                "DUPLICATE_INVOICE", sev, r.transaction_id, r.invoice_id, r.supplier_id, r.supplier_name,
                f"Invoice number '{r.invoice_number}' matches {len(others)} other invoice(s) from {kind}: "
                + ", ".join(f"{o.invoice_id} ({o.invoice_number}, {o.supplier_name}, {_m(o.amount)})" for o in others.itertuples()) + ".",
                {"check": "same_number", "number_key": key, "same_supplier": bool(same),
                 "invoice_ids": sorted(g["invoice_id"])}, f"num|{key}|{r.invoice_id}"))
    # (b) same supplier, same amount, different number, close dates -> possible re-billing
    for (sid, amt), g in inv.groupby(["supplier_id", inv["amount"].round(2)]):
        if len(g) < 2:
            continue
        g = g.sort_values(["invoice_date", "invoice_id"])
        keys = g["number_key"].tolist()
        dates = g["invoice_date"].tolist()
        flagged = set()
        for i in range(len(g)):
            for j in range(i + 1, len(g)):
                if keys[i] != keys[j] and (dates[j] - dates[i]).days <= cfg.dup_amount_window_days:
                    flagged.update((i, j))
        for i in sorted(flagged):
            r = g.iloc[i]
            others = [g.iloc[j] for j in sorted(flagged) if j != i]
            out.append(make_finding(
                "DUPLICATE_INVOICE", "Medium", r["transaction_id"], r["invoice_id"], sid, r["supplier_name"],
                f"{r['supplier_name']} issued invoices with the same amount ({_m(amt)}) within "
                f"{cfg.dup_amount_window_days} days under different numbers: "
                + ", ".join(f"{o['invoice_id']} ({o['invoice_number']}, {_d(o['invoice_date'])})" for o in others) + ".",
                {"check": "same_supplier_same_amount", "amount": float(amt), "window_days": cfg.dup_amount_window_days,
                 "invoice_ids": sorted(g.iloc[list(flagged)]["invoice_id"])}, f"amt|{sid}|{amt}|{r['invoice_id']}"))
    return out


# --------------------------------------------------------------------------- 2. unusually high prices
def rule_high_price(b: Bundle, cfg: DetectionConfig) -> list[dict]:
    po = b.pos.sort_values(["product_key", "approval_date", "po_id"]).copy()
    base = po.groupby("product_key")["unit_price"].transform(lambda s: s.shift(1).expanding().median())
    po["baseline"] = base
    po["pct"] = (po["unit_price"] / po["baseline"] - 1) * 100
    hit = po[po["pct"] >= cfg.price_threshold_pct]
    out = []
    for p in hit.itertuples():
        sev = "High" if p.pct >= 2 * cfg.price_threshold_pct else "Medium"
        for r in b.invoices[b.invoices["po_id"] == p.po_id].itertuples():
            out.append(make_finding(
                "HIGH_PRICE", sev, r.transaction_id, r.invoice_id, r.supplier_id, r.supplier_name,
                f"Unit price {_m(p.unit_price)} for '{p.product}' (PO {p.po_id}, {_d(p.approval_date)}) is {p.pct:.1f}% above "
                f"the median {_m(p.baseline)} of this product's earlier purchases (threshold {cfg.price_threshold_pct:g}%).",
                {"po_id": p.po_id, "product_key": p.product_key, "unit_price": float(p.unit_price),
                 "baseline_median": float(p.baseline), "pct_above": round(float(p.pct), 2),
                 "threshold_pct": cfg.price_threshold_pct}, f"{p.po_id}|{r.invoice_id}"))
    return out


# --------------------------------------------------------------------------- 3. split purchases
def rule_split_purchase(b: Bundle, cfg: DetectionConfig) -> list[dict]:
    lim, win = cfg.approval_limit, pd.Timedelta(days=cfg.split_window_days)
    below = b.invoices[b.invoices["amount"] < lim]
    out = []
    for (sid, dept), g in below.groupby(["supplier_id", "department"]):
        g = g.sort_values(["invoice_date", "invoice_id"]).reset_index(drop=True)
        best: dict[str, tuple] = {}
        for i in range(len(g)):
            w = g[(g["invoice_date"] >= g.loc[i, "invoice_date"]) & (g["invoice_date"] <= g.loc[i, "invoice_date"] + win)]
            if len(w) >= 2 and w["amount"].sum() >= lim:
                info = (len(w), float(w["amount"].sum()), w["invoice_date"].min(), w["invoice_date"].max(), sorted(w["invoice_id"]))
                for iid in w["invoice_id"]:
                    if iid not in best or info[1] > best[iid][1]:
                        best[iid] = info
        for r in g[g["invoice_id"].isin(best)].itertuples():
            n, total, d0, d1, ids = best[r.invoice_id]
            sev = "High" if n >= 3 else "Medium"
            out.append(make_finding(
                "SPLIT_PURCHASE", sev, r.transaction_id, r.invoice_id, r.supplier_id, r.supplier_name,
                f"{n} invoices from {r.supplier_name} for department '{dept}' between {_d(d0)} and {_d(d1)} are each below the "
                f"approval limit {_m(lim)} but total {_m(total)}: {', '.join(ids)}.",
                {"approval_limit": lim, "group_total": total, "invoice_count": n, "window_days": cfg.split_window_days,
                 "department": dept, "invoice_ids": ids}, f"{sid}|{dept}|{r.invoice_id}"))
    return out


# --------------------------------------------------------------------------- 4. shared bank / contact details
def _mask(v: str) -> str:
    return "…" + v[-4:] if len(v) > 4 else "…"


def rule_shared_details(b: Bundle, cfg: DetectionConfig) -> list[dict]:
    s = b.suppliers.copy()
    s["bank"] = norm_text_key(s["bank_account_number"])
    s["email"] = norm_email(s["contact_email"])
    s["phone"] = norm_phone(s["contact_phone"])
    anchors, out = _first_txn(b.invoices), []
    for col, label, sev in (("bank", "bank account", "High"), ("email", "contact e-mail", "Medium"),
                            ("phone", "contact phone number", "Medium")):
        for val, g in s[s[col] != ""].groupby(col):
            if g["supplier_id"].nunique() < 2:
                continue
            vh = hashlib.sha1(val.encode()).hexdigest()[:10]       # never store the raw value in the fingerprint
            shown = _mask(val) if col == "bank" else ("(hidden)" if col == "phone" else val)
            for r in g.itertuples():
                a = anchors.get(r.supplier_id) or {"transaction_id": None, "invoice_id": None}   # no invoices yet: reported as unattached
                others = g[g["supplier_id"] != r.supplier_id]
                out.append(make_finding(
                    "SHARED_DETAILS", sev, a["transaction_id"], a["invoice_id"], r.supplier_id, r.supplier_name,
                    f"{r.supplier_name} shares the same {label} ({shown}) with: "
                    + ", ".join(f"{o.supplier_name} ({o.supplier_id})" for o in others.itertuples()) + ".",
                    {"field": label, "value_shown": shown, "supplier_ids": sorted(g["supplier_id"])}, f"{col}|{vh}|{r.supplier_id}"))
    return out


# --------------------------------------------------------------------------- 5. repeated round payments
def rule_round_payments(b: Bundle, cfg: DetectionConfig) -> list[dict]:
    p = b.payments[b.payments["completed"]].copy()
    if p.empty:
        return []
    q = p["amount"] / cfg.round_base
    p["is_round"] = (p["amount"] >= cfg.round_min_amount) & ((q.round() * cfg.round_base - p["amount"]).abs() < 0.005)
    out = []
    for sid, g in p.groupby("supplier_id"):
        r_ = g[g["is_round"]]
        share = len(r_) / len(g)
        if len(r_) < cfg.round_min_count or share < cfg.round_min_share:
            continue
        sev = "Medium" if share >= 0.75 else "Low"
        for r in r_.itertuples():
            out.append(make_finding(
                "ROUND_PAYMENTS", sev, r.transaction_id, r.invoice_id, sid, r.supplier_name,
                f"Payment {r.payment_id} of {_m(r.amount)} is a multiple of {_m(cfg.round_base)}; {len(r_)} of {len(g)} completed "
                f"payments to {r.supplier_name} ({share:.0%}) are round amounts.",
                {"payment_id": r.payment_id, "amount": float(r.amount), "round_base": cfg.round_base,
                 "round_payments": int(len(r_)), "all_payments": int(len(g)), "share": round(share, 3)}, f"{sid}|{r.payment_id}"))
    return out


# --------------------------------------------------------------------------- 6. unusual payment timing
def rule_payment_timing(b: Bundle, cfg: DetectionConfig) -> list[dict]:
    p = b.payments[b.payments["completed"]].copy()
    if p.empty:
        return []
    p["lag"] = (p["payment_date"] - p["invoice_date"]).dt.days
    out = []

    def add(r, sev, text, ev, tag):
        out.append(make_finding("PAYMENT_TIMING", sev, r.transaction_id, r.invoice_id, r.supplier_id, r.supplier_name,
                                text, ev, f"{tag}|{r.payment_id}"))

    for r in p[p["lag"] < 0].itertuples():
        add(r, "High", f"Payment {r.payment_id} ({_d(r.payment_date)}) was made {-int(r.lag)} day(s) BEFORE its invoice "
            f"{r.invoice_id} was dated ({_d(r.invoice_date)}).", {"check": "paid_before_invoice", "lag_days": int(r.lag)}, "before")
    if cfg.check_weekend_payments:
        for r in p[p["payment_date"].dt.dayofweek >= 5].itertuples():
            add(r, "Low", f"Payment {r.payment_id} was made on a {r.payment_date:%A} ({_d(r.payment_date)}).",
                {"check": "weekend", "weekday": f"{r.payment_date:%A}"}, "weekend")
    ok = p[p["lag"] >= 0]
    if len(ok) >= cfg.lag_min_payments:
        med = float(ok["lag"].median())
        mad = max(1.4826 * float((ok["lag"] - med).abs().median()), 1.0)
        for r in ok.itertuples():
            dev = abs(r.lag - med) / mad
            if dev > cfg.lag_mad_k:
                add(r, "Medium" if dev > 2 * cfg.lag_mad_k else "Low",
                    f"Payment {r.payment_id} was made {int(r.lag)} day(s) after its invoice; the typical delay across all "
                    f"payments is {med:g} day(s) (robust deviation {dev:.1f}, limit {cfg.lag_mad_k:g}).",
                    {"check": "lag_outlier", "lag_days": int(r.lag), "median_lag": med, "robust_deviation": round(dev, 2)}, "lag")
    return out


# --------------------------------------------------------------------------- 7. transaction frequency
def rule_tx_frequency(b: Bundle, cfg: DetectionConfig) -> list[dict]:
    win = pd.Timedelta(days=cfg.freq_window_days)
    out = []
    for sid, g in b.invoices.groupby("supplier_id"):
        g = g.sort_values(["invoice_date", "invoice_id"]).reset_index(drop=True)
        best: dict[str, tuple] = {}
        for i in range(len(g)):
            w = g[(g["invoice_date"] >= g.loc[i, "invoice_date"]) & (g["invoice_date"] <= g.loc[i, "invoice_date"] + win)]
            if len(w) >= cfg.freq_min_invoices:
                for iid in w["invoice_id"]:
                    if iid not in best or len(w) > best[iid][0]:
                        best[iid] = (len(w), w["invoice_date"].min(), w["invoice_date"].max())
        span = max((g["invoice_date"].max() - g["invoice_date"].min()).days, 1)
        per30 = len(g) / span * 30
        for r in g[g["invoice_id"].isin(best)].itertuples():
            n, d0, d1 = best[r.invoice_id]
            out.append(make_finding(
                "TX_FREQUENCY", "Medium" if n >= 2 * cfg.freq_min_invoices else "Low", r.transaction_id, r.invoice_id, sid, r.supplier_name,
                f"{r.supplier_name} issued {n} invoices between {_d(d0)} and {_d(d1)} (limit {cfg.freq_min_invoices} per "
                f"{cfg.freq_window_days} days). Over its {span}-day history it averages {per30:.1f} invoices per 30 days.",
                {"invoices_in_window": n, "window_days": cfg.freq_window_days, "average_per_30_days": round(per30, 2)},
                f"{sid}|{r.invoice_id}"))
    return out


# --------------------------------------------------------------------------- 8. overpayments (Phase 6)
def rule_overpayment(b: Bundle, cfg: DetectionConfig) -> list[dict]:
    paid = b.payments[b.payments["completed"]].groupby("invoice_id")["amount"].sum()
    out = []
    for r in b.invoices.itertuples():
        total = float(paid.get(r.invoice_id, 0.0))
        excess = total - r.amount
        pct = excess / r.amount * 100
        if excess > 0.005 and pct > cfg.overpay_tolerance_pct:
            out.append(make_finding(
                "OVERPAYMENT", "High" if pct >= 10 else "Medium", r.transaction_id, r.invoice_id, r.supplier_id, r.supplier_name,
                f"Completed payments of {_m(total)} exceed invoice {r.invoice_id} ({_m(r.amount)}) by {_m(excess)} ({pct:.1f}%).",
                {"invoice_amount": float(r.amount), "paid": total, "excess": round(excess, 2), "excess_pct": round(pct, 2)}, r.invoice_id))
    return out


# --------------------------------------------------------------------------- 9. purchase-order patterns (Phase 6)
def rule_po_mismatch(b: Bundle, cfg: DetectionConfig) -> list[dict]:
    inv, out = b.invoices, []
    inv = inv.assign(po_value=inv["quantity"] * inv["unit_price"])
    total = inv.groupby("po_id")["amount"].transform("sum")
    pct = (total / inv["po_value"] - 1) * 100
    for r, t, p in zip(inv.itertuples(), total, pct):
        if p >= cfg.po_mismatch_pct:
            out.append(make_finding(
                "PO_MISMATCH", "High" if p >= 5 * cfg.po_mismatch_pct else "Medium", r.transaction_id, r.invoice_id, r.supplier_id, r.supplier_name,
                f"Invoices for PO {r.po_id} total {_m(t)}, which is {p:.1f}% above the purchase order value {_m(r.po_value)} "
                f"(threshold {cfg.po_mismatch_pct:g}%).",
                {"check": "over_po_value", "po_id": r.po_id, "po_value": float(r.po_value), "total_invoiced": float(t),
                 "pct_above": round(float(p), 2)}, f"value|{r.invoice_id}"))
        days = (r.invoice_date - r.approval_date).days
        if days < 0:
            out.append(make_finding(
                "PO_MISMATCH", "Medium", r.transaction_id, r.invoice_id, r.supplier_id, r.supplier_name,
                f"Invoice {r.invoice_id} is dated {-days} day(s) before PO {r.po_id} was approved ({_d(r.approval_date)}).",
                {"check": "invoice_before_po", "po_id": r.po_id, "days_before": -days}, f"date|{r.invoice_id}"))
    return out


# --------------------------------------------------------------------------- 10. repeated payment amounts (Phase 6)
def rule_repeated_amount(b: Bundle, cfg: DetectionConfig) -> list[dict]:
    p = b.payments[b.payments["completed"]].copy()
    out = []
    for (sid, amt), g in p.groupby(["supplier_id", p["amount"].round(2)]):
        if g["invoice_id"].nunique() < cfg.repeated_min_count:
            continue
        for r in g.itertuples():
            out.append(make_finding(
                "REPEATED_AMOUNT", "Medium" if len(g) >= 2 * cfg.repeated_min_count - 1 else "Low", r.transaction_id, r.invoice_id, sid, r.supplier_name,
                f"{r.supplier_name} received the identical payment amount {_m(amt)} on {g['invoice_id'].nunique()} different invoices "
                f"(including {r.payment_id}).",
                {"amount": float(amt), "times": int(g["invoice_id"].nunique()), "payment_ids": sorted(g["payment_id"])}, f"{sid}|{amt}|{r.payment_id}"))
    return out


RULES = {
    "DUPLICATE_INVOICE": rule_duplicate_invoice,
    "HIGH_PRICE": rule_high_price,
    "SPLIT_PURCHASE": rule_split_purchase,
    "SHARED_DETAILS": rule_shared_details,
    "ROUND_PAYMENTS": rule_round_payments,
    "PAYMENT_TIMING": rule_payment_timing,
    "TX_FREQUENCY": rule_tx_frequency,
    "OVERPAYMENT": rule_overpayment,
    "PO_MISMATCH": rule_po_mismatch,
    "REPEATED_AMOUNT": rule_repeated_amount,
}


def run_rules(b: Bundle, cfg: DetectionConfig, only: list[str] | None = None, include_unattached: bool = False) -> pd.DataFrame:
    """Run every rule (or the chosen subset). A rule that fails is reported, never silently skipped."""
    rows: list[dict] = []
    for code, fn in RULES.items():
        if only is not None and code not in only:
            continue
        rows.extend(fn(b, cfg))
    df = to_frame(rows)
    if not include_unattached:
        df = df[df["transaction_id"].notna()].reset_index(drop=True)   # an alert must attach to a stored transaction
    order = {"High": 0, "Medium": 1, "Low": 2}
    return df.sort_values(["severity", "rule_code", "invoice_id"], key=lambda c: c.map(order) if c.name == "severity" else c).reset_index(drop=True)
