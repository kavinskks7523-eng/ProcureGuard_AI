"""Plain-language reasons built ONLY from stored evidence (never invented).

Each reason states what matched, using values recorded in the finding. Indicators are suspicious signs for human
review; none of these texts says or implies that fraud is confirmed.
"""
from __future__ import annotations

import json

from fraud.findings import ML_CODE, RULE_TITLES

DISCLAIMER = "These are suspicious indicators for review, not confirmed fraud."


def _m(v) -> str:
    return f"{float(v):,.2f}"


def reason(rule_code: str, ev: dict) -> str:
    """One short clause for a rule finding, from its evidence dict. Falls back to the rule title."""
    try:
        if rule_code == "DUPLICATE_INVOICE":
            if ev.get("check") == "same_number":
                return ("the invoice number matches another invoice from the same supplier" if ev.get("same_supplier")
                        else "the invoice number is also used by a different supplier")
            return f"the same supplier issued another invoice with the same amount within {ev['window_days']} days"
        if rule_code == "HIGH_PRICE":
            return (f"the unit price is {ev['pct_above']:.1f}% above the median of earlier purchases of this product "
                    f"({_m(ev['unit_price'])} vs {_m(ev['baseline_median'])})")
        if rule_code == "SPLIT_PURCHASE":
            return (f"{ev['invoice_count']} invoices within {ev['window_days']} days are each below the approval limit "
                    f"{_m(ev['approval_limit'])} but total {_m(ev['group_total'])}")
        if rule_code == "SHARED_DETAILS":
            return f"the supplier shares its {ev['field']} with {len(ev['supplier_ids']) - 1} other supplier(s)"
        if rule_code == "ROUND_PAYMENTS":
            return f"{ev['round_payments']} of {ev['all_payments']} completed payments to this supplier are round amounts"
        if rule_code == "PAYMENT_TIMING":
            c = ev.get("check")
            return {"paid_before_invoice": f"a payment was made {-ev.get('lag_days', 0)} day(s) before the invoice date",
                    "weekend": f"a payment was made on a {ev.get('weekday', 'weekend day')}",
                    "lag_outlier": f"the payment delay ({ev.get('lag_days')} days) is far from the typical {ev.get('median_lag'):g} days"}.get(c, "unusual payment timing")
        if rule_code == "TX_FREQUENCY":
            return f"the supplier issued {ev['invoices_in_window']} invoices within {ev['window_days']} days"
        if rule_code == "OVERPAYMENT":
            return f"completed payments exceed the invoice amount by {_m(ev['excess'])} ({ev['excess_pct']:.1f}%)"
        if rule_code == "PO_MISMATCH":
            if ev.get("check") == "invoice_before_po":
                return f"the invoice is dated {ev['days_before']} day(s) before its purchase order was approved"
            return f"invoices for the purchase order total {ev['pct_above']:.1f}% more than the PO value"
        if rule_code == "REPEATED_AMOUNT":
            return f"the identical payment amount {_m(ev['amount'])} was paid on {ev['times']} different invoices"
        if rule_code == ML_CODE:
            return (f"the Isolation Forest ranks it {ev['rank']} of {ev['of']} by unusualness (a statistical signal, "
                    "unconfirmed and not a fraud probability)")
    except (KeyError, TypeError, ValueError):
        pass
    return RULE_TITLES.get(rule_code, "a suspicious indicator").lower()


def alert_reason(rule_code: str, evidence_json: str | None) -> str:
    try:
        ev = json.loads(evidence_json) if evidence_json else {}
    except ValueError:
        ev = {}
    return reason(rule_code, ev)


def compose(score: float, category: str, reasons: list[str]) -> str:
    """Sentence for a transaction: category, score and the data-backed reasons. Empty reasons -> no indicators."""
    if not reasons:
        return f"No suspicious indicators were detected (risk score {score:.0f}/100). {DISCLAIMER}"
    uniq = list(dict.fromkeys(reasons))
    body = uniq[0] if len(uniq) == 1 else "; ".join(uniq[:-1]) + "; and " + uniq[-1]
    return (f"{category}-risk transaction (score {score:.0f}/100) because {body}. {DISCLAIMER}")
