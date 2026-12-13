"""Detection settings. Every threshold and scoring weight lives here so nothing is hidden inside the rules.

ACADEMIC PROTOTYPE: every default below is an INITIAL DEMONSTRATION VALUE. None comes from a real procurement
policy or from validation against confirmed fraud cases; all of them require real-world validation before use.
``approval_limit`` (INR 10,000) is a temporary demonstration placeholder, not a real delegated-authority limit.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields


ML_MIN_TRANSACTIONS = 30   # fixed project requirement; the setting may be raised but never lowered
DEMO_LABEL = "Initial demonstration value, requires real-world validation"
ACCURACY_TEXT = "Not yet measurable – confirmed fraud labels are unavailable."


@dataclass(frozen=True)
class DetectionConfig:
    # --- rule: duplicate invoices
    dup_amount_window_days: int = 7        # same supplier + same amount, different number, within N days
    # --- rule: unusually high product price
    price_threshold_pct: float = 25.0      # unit price vs median of EARLIER purchases of the same product
    # --- rule: split purchases
    approval_limit: float = 10_000.0       # PLACEHOLDER policy limit (see module docstring)
    split_window_days: int = 7
    # --- rule: shared supplier details
    # (no thresholds: identical normalised bank account / e-mail / phone across suppliers)
    # --- rule: repeated round payments
    round_base: float = 1000.0             # an amount is "round" if it is a multiple of this
    round_min_amount: float = 1000.0
    round_min_count: int = 3               # at least N round payments to one supplier ...
    round_min_share: float = 0.5           # ... making up at least this share of its completed payments
    # --- rule: payment timing
    check_weekend_payments: bool = True
    lag_min_payments: int = 8              # lag-outlier test needs this many payments overall
    lag_mad_k: float = 3.5                 # robust deviation (MAD) multiplier
    # --- rule: transaction frequency
    freq_window_days: int = 7
    freq_min_invoices: int = 4             # N+ invoices from one supplier within the window
    # --- machine learning (Isolation Forest)
    ml_min_samples: int = 30               # FIXED floor (see ML_MIN_TRANSACTIONS): below this the model is not trained
    ml_flag_fraction: float = 0.05         # flag the most unusual X % of transactions for review
    ml_n_estimators: int = 200
    ml_random_state: int = 42
    ml_retrain_growth: float = 0.25        # retrain automatically when data grew by more than this since training
    # --- rule-based risk score weights (points per distinct rule, highest severity of that rule on the transaction)
    score_points_high: int = 40
    score_points_medium: int = 20
    score_points_low: int = 8
    score_points_ml: int = 10              # extra points when the Isolation Forest flags the transaction (unconfirmed signal)
    score_high_at: int = 70                # score >= this -> High   (0-39 Low, 40-69 Medium, 70-100 High)
    score_medium_at: int = 40              # score >= this -> Medium, else Low
    # --- rules added in Phase 6
    overpay_tolerance_pct: float = 1.0     # completed payments above the invoice amount by more than this %
    po_mismatch_pct: float = 10.0          # total invoiced for a PO above the PO value by at least this %
    repeated_min_count: int = 3            # same payment amount paid this many times to one supplier
    # --- supplier analysis (Phase 7); initial demonstration values, require real-world validation
    sup_value_increase_pct: float = 50.0   # latest 2 transactions vs median of the supplier's earlier transactions
    sup_min_history: int = 4               # earlier transactions needed before value changes are judged
    sup_high_risk_share: float = 0.2       # share of the supplier's transactions in the High category ...
    sup_high_risk_min: int = 2             # ... and at least this many High transactions
    sup_repeat_alerts: int = 2             # duplicate-invoice alerts on this many invoices = "repeated"
    sup_suspicious_invoices: int = 3       # this many invoices with active alerts = "multiple suspicious invoices"
    sup_activity_ratio: float = 2.0        # latest active month vs average of earlier active months (up or down)
    sup_points_per_indicator: int = 20     # supplier indicator score = points x indicators matched (cap 100)

    def validate(self) -> "DetectionConfig":
        bad = []
        if self.approval_limit <= 0: bad.append("approval_limit must be > 0")
        if self.round_base <= 0: bad.append("round_base must be > 0")
        if not 0 < self.ml_flag_fraction <= 0.5: bad.append("ml_flag_fraction must be in (0, 0.5]")
        if self.price_threshold_pct <= 0: bad.append("price_threshold_pct must be > 0")
        if min(self.dup_amount_window_days, self.split_window_days, self.freq_window_days) < 1:
            bad.append("window sizes must be >= 1 day")
        if self.ml_min_samples < ML_MIN_TRANSACTIONS:
            bad.append(f"ml_min_samples cannot be lower than {ML_MIN_TRANSACTIONS}")
        if not 0 <= self.score_points_ml <= 100: bad.append("score_points_ml must be between 0 and 100")
        if self.overpay_tolerance_pct < 0 or self.po_mismatch_pct <= 0 or self.repeated_min_count < 2:
            bad.append("overpayment tolerance >= 0, PO mismatch > 0 and repeated count >= 2 are required")
        if (self.sup_value_increase_pct <= 0 or self.sup_min_history < 2 or not 0 < self.sup_high_risk_share <= 1
                or self.sup_high_risk_min < 1 or self.sup_repeat_alerts < 2 or self.sup_suspicious_invoices < 2
                or self.sup_activity_ratio <= 1 or not 0 < self.sup_points_per_indicator <= 100):
            bad.append("supplier analysis settings are out of range")
        if not self.score_points_high >= self.score_points_medium >= self.score_points_low >= 0:
            bad.append("score points must satisfy High >= Medium >= Low >= 0")
        if not 0 < self.score_medium_at < self.score_high_at <= 100:
            bad.append("score category limits must satisfy 0 < medium < high <= 100")
        if bad:
            raise ValueError("; ".join(bad))
        return self

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "DetectionConfig":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names}).validate()


# (field, label, kind, min, max, step, help, group). The Detection Settings tab is generated from this table.
FIELD_SPECS = [
    ("approval_limit", "Approval limit (₹) – PLACEHOLDER", "float", 1.0, 1e9, 500.0, "Temporary demonstration limit used by the split-purchase rule. Replace with the real delegated-authority limit.", "Approval limit"),
    ("split_window_days", "Split-purchase window (days)", "int", 1, 60, 1, "Invoices from one supplier + department inside this window are added together.", "Rule thresholds"),
    ("dup_amount_window_days", "Duplicate amount window (days)", "int", 1, 60, 1, "Same supplier and amount, different number, within this many days.", "Rule thresholds"),
    ("price_threshold_pct", "High-price threshold (%)", "float", 5.0, 500.0, 5.0, "Unit price above the median of earlier purchases by at least this much.", "Rule thresholds"),
    ("round_base", "Round-amount base (₹)", "float", 10.0, 1e6, 100.0, "A payment is round if it is a multiple of this.", "Rule thresholds"),
    ("round_min_count", "Round payments needed", "int", 2, 50, 1, "At least this many round payments to one supplier.", "Rule thresholds"),
    ("round_min_share", "Round payment share", "float", 0.1, 1.0, 0.05, "… making up at least this share of its completed payments.", "Rule thresholds"),
    ("lag_mad_k", "Payment-delay outlier multiplier", "float", 1.0, 10.0, 0.5, "Robust (MAD) deviation limit for unusual payment delay.", "Rule thresholds"),
    ("freq_window_days", "Frequency window (days)", "int", 1, 60, 1, "Window for counting a supplier's invoices.", "Rule thresholds"),
    ("freq_min_invoices", "Invoices per window", "int", 2, 50, 1, "This many invoices in the window triggers the rule.", "Rule thresholds"),
    ("overpay_tolerance_pct", "Overpayment tolerance (%)", "float", 0.0, 50.0, 0.5, "Completed payments above the invoice amount by more than this share.", "Rule thresholds"),
    ("po_mismatch_pct", "PO value mismatch (%)", "float", 1.0, 500.0, 1.0, "Total invoiced for a purchase order above its value by at least this much.", "Rule thresholds"),
    ("repeated_min_count", "Repeated payment amount (count)", "int", 2, 50, 1, "Same payment amount made this many times to one supplier.", "Rule thresholds"),
    ("sup_value_increase_pct", "Supplier: value increase (%)", "float", 5.0, 1000.0, 5.0, "Latest 2 transactions this much above the median of earlier ones.", "Supplier analysis"),
    ("sup_min_history", "Supplier: earlier transactions needed", "int", 2, 100, 1, "History required before value changes are judged.", "Supplier analysis"),
    ("sup_high_risk_share", "Supplier: High-risk transaction share", "float", 0.05, 1.0, 0.05, "Share of a supplier's transactions in the High category.", "Supplier analysis"),
    ("sup_high_risk_min", "Supplier: High-risk transactions needed", "int", 1, 100, 1, "Minimum number of High transactions.", "Supplier analysis"),
    ("sup_repeat_alerts", "Supplier: repeated duplicate invoices", "int", 2, 50, 1, "Invoices with duplicate-invoice alerts that count as repeated.", "Supplier analysis"),
    ("sup_suspicious_invoices", "Supplier: invoices with active alerts", "int", 2, 100, 1, "Invoices with active alerts that count as multiple.", "Supplier analysis"),
    ("sup_activity_ratio", "Supplier: activity change ratio", "float", 1.2, 20.0, 0.1, "Latest active month vs average of earlier months (increase or decrease).", "Supplier analysis"),
    ("sup_points_per_indicator", "Supplier: points per indicator", "int", 1, 100, 1, "Supplier indicator score = points x indicators matched (max 100).", "Supplier analysis"),
    ("score_points_high", "Points: High finding", "int", 0, 100, 5, "Added to a transaction's risk score per distinct rule.", "Risk score weights"),
    ("score_points_medium", "Points: Medium finding", "int", 0, 100, 5, "", "Risk score weights"),
    ("score_points_low", "Points: Low finding", "int", 0, 100, 1, "", "Risk score weights"),
    ("score_points_ml", "Points: ML-flagged anomaly", "int", 0, 100, 5, "Added when the Isolation Forest flags the transaction (unconfirmed statistical signal).", "Risk score weights"),
    ("score_high_at", "Score for High risk", "int", 2, 100, 5, "Initial demonstration threshold: 70-100 is High.", "Risk score weights"),
    ("score_medium_at", "Score for Medium risk", "int", 1, 99, 5, "Initial demonstration threshold: 40-69 is Medium; 0-39 is Low.", "Risk score weights"),
    ("ml_flag_fraction", "ML: share flagged for review", "float", 0.01, 0.20, 0.01, "Most unusual share of transactions nominated for review.", "Machine learning"),
]
