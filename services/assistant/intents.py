"""Question understanding. Deterministic rules map a question to ONE of a fixed list of intents and extract validated
parameters (an invoice reference, a top-N, supplier or product names that really exist in the database). No question text
is ever turned into SQL."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

HELP = "help"
TOP_RISK = "top_risk_invoices"
DUPLICATES = "duplicate_invoices"
SUPPLIER_ALERTS = "supplier_alerts"
EXPLAIN = "explain_invoice"
PRICE_COMPARE = "price_compare"
PRICE_INCREASES = "price_increases"
AWAITING = "awaiting_review"
TOTAL_VALUE = "total_value"
HIGH_VALUE_PO = "high_value_pos"
COMPARE_SUPPLIERS = "compare_suppliers"
REPEATED_PAY = "repeated_payments"
SUMMARY = "latest_summary"
UNSUPPORTED = "unsupported"

SUPPORTED = [TOP_RISK, DUPLICATES, SUPPLIER_ALERTS, EXPLAIN, PRICE_COMPARE, PRICE_INCREASES, AWAITING, TOTAL_VALUE,
             HIGH_VALUE_PO, COMPARE_SUPPLIERS, REPEATED_PAY, SUMMARY, HELP]
MAX_QUESTION = 500
SAFE_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,39}$")

EXAMPLES = [
    "Which invoices have the highest risk scores?",
    "Show duplicate invoices.",
    "Which suppliers have the most suspicious alerts?",
    "Which transactions are awaiting review?",
    "What is the total procurement value?",
    "Show unusual product price increases.",
    "Compare two suppliers.",
    "Summarize the latest suspicious procurement activities.",
]


@dataclass
class Parsed:
    intent: str
    top_n: int = 10
    invoice_ref: str | None = None
    raw: str = ""
    params: dict = field(default_factory=dict)


def clean_question(q: str | None) -> str:
    q = re.sub(r"[\x00-\x1f\x7f]+", " ", str(q or "")).strip()
    return q[:MAX_QUESTION]


def extract_top_n(q: str, default: int = 10) -> int:
    m = re.search(r"\b(?:top|first|latest|last|highest)\s+(\d{1,3})\b", q, re.I) or re.search(r"\b(\d{1,3})\s+(?:invoices|suppliers|transactions|orders|results)\b", q, re.I)
    return max(1, min(50, int(m.group(1)))) if m else default


def extract_invoice_ref(q: str) -> str | None:
    """An invoice number or ID mentioned in the question, only if it has a safe shape. Existence is checked later."""
    m = re.search(r"\b(?:invoice|inv)\s*(?:no\.?|number|id|#)?\s*[:#]?\s*([A-Za-z0-9][A-Za-z0-9._/-]*)", q, re.I)
    cands = [m.group(1)] if m else []
    cands += re.findall(r"\b([A-Za-z]{2,}[-_/][A-Za-z0-9][A-Za-z0-9._/-]*)\b", q)       # e.g. INV-1005, EX-2026-0101
    for c in cands:
        c = c.rstrip(".,;:!?)")
        if SAFE_REF.match(c) and not c.lower() in {"invoice", "invoices", "number", "high", "risk", "classified", "flagged"}:
            return c
    return None


def has(q: str, *pats: str) -> bool:
    return all(re.search(p, q, re.I) for p in pats)


def any_of(q: str, *pats: str) -> bool:
    return any(re.search(p, q, re.I) for p in pats)


def classify(question: str) -> Parsed:
    q = clean_question(question)
    p = Parsed(UNSUPPORTED, raw=q, top_n=extract_top_n(q))
    if not q:
        return p
    ref = extract_invoice_ref(q)
    if any_of(q, r"\bwhy\b", r"\bexplain\b", r"\breason", r"\bhow come\b") and (ref or any_of(q, r"\binvoice\b")):
        p.intent, p.invoice_ref = EXPLAIN, ref
    elif any_of(q, r"\bcompare\b", r"\bversus\b", r"\bvs\.?\b", r"\bdifference between\b") and any_of(q, r"\bsuppliers?\b", r"\bvendors?\b"):
        p.intent = COMPARE_SUPPLIERS
    elif any_of(q, r"\bprice", r"\bcost\b") and any_of(q, r"\bincrease", r"\bunusual", r"\bspike", r"\bjump", r"\brise", r"\brising", r"\bsurge", r"\bhike"):
        p.intent = PRICE_INCREASES
    elif any_of(q, r"\bprice", r"\bunit cost") and any_of(q, r"\bprevious", r"\bpast\b", r"\bearlier", r"\bhistor", r"\bcompare", r"\bcurrent", r"\bchange"):
        p.intent = PRICE_COMPARE
    elif any_of(q, r"\bduplicat", r"\brepeated invoice", r"\bsame invoice number"):
        p.intent = DUPLICATES
    elif any_of(q, r"repeated (?:payment|amount)", r"same (?:payment )?amount", r"identical payment", r"repeat(?:ed|ing)? payments?"):
        p.intent = REPEATED_PAY
    elif any_of(q, r"await", r"pending review", r"to be reviewed", r"need(?:s|ing)? review", r"not (?:yet )?reviewed", r"unreviewed", r"open alerts?", r"under review", r"review queue"):
        p.intent = AWAITING
    elif any_of(q, r"\bsummar", r"\boverview\b", r"latest suspicious", r"recent suspicious", r"what(?:'s| is| has) (?:been )?happening") :
        p.intent = SUMMARY
    elif any_of(q, r"high[- ]value", r"\blargest\b", r"\bbiggest\b", r"\bexpensive") and any_of(q, r"purchase orders?", r"\bpos?\b", r"\borders?\b", r"\bpurchases?\b"):
        p.intent = HIGH_VALUE_PO
    elif any_of(q, r"total", r"how much", r"overall", r"sum of") and any_of(q, r"procurement", r"spend", r"spent", r"purchas", r"invoice value", r"\bvalue\b"):
        p.intent = TOTAL_VALUE
    elif any_of(q, r"\bsuppliers?\b|\bvendors?\b") and any_of(q, r"\balerts?\b", r"suspicious", r"\brisk", r"flagged"):
        p.intent = SUPPLIER_ALERTS
    elif any_of(q, r"\bhighest\b", r"\btop\b", r"\bmost\b", r"\briskiest\b", r"\bhigh[- ]risk") and any_of(q, r"\brisk", r"\bscores?\b", r"\binvoices?\b", r"\btransactions?\b"):
        p.intent = TOP_RISK
    elif any_of(q, r"^\s*(help|hi|hello|hey|what can you do)\b", r"\bwhat (?:can|could) (?:you|i) ask"):
        p.intent = HELP
    p.invoice_ref = p.invoice_ref or ref
    return p
