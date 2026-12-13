"""Orchestration: load data -> rule detection -> (separately) ML detection. Nothing is written to the database here."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from config.settings import MODEL_DIR
from fraud.config import DetectionConfig
from fraud.data import load_bundle
from fraud.features import build_features
from fraud.ml import MlResult, run_ml
from fraud.rules import run_rules


@dataclass
class DetectionResult:
    config: DetectionConfig
    n_transactions: int
    rule_findings: pd.DataFrame      # rule-based only
    ml: MlResult                     # machine-learning only
    features: pd.DataFrame
    unattached: pd.DataFrame         # rule findings that match no stored transaction (e.g. supplier has no invoices yet)

    def ml_with_context(self) -> pd.DataFrame:
        """ML scores joined to transaction facts and to the NUMBER of rule findings on the same transaction."""
        if not self.ml.ran:
            return pd.DataFrame()
        b = load_bundle()
        info = b.invoices.set_index("transaction_id")[["invoice_id", "invoice_number", "supplier_name", "amount", "invoice_date"]]
        out = self.ml.scores.join(info)
        out["rule_findings"] = out.index.map(self.rule_findings.groupby("transaction_id").size()).fillna(0).astype(int)
        return out.reset_index()


def run_detection(cfg: DetectionConfig | None = None, model_dir: Path | None = None,
                  force_retrain: bool = False, conn=None) -> DetectionResult:
    cfg = (cfg or DetectionConfig()).validate()
    bundle = load_bundle(conn)
    allf = run_rules(bundle, cfg, include_unattached=True)
    rules = allf[allf["transaction_id"].notna()].reset_index(drop=True)
    unattached = allf[allf["transaction_id"].isna()].reset_index(drop=True)
    X = build_features(bundle)
    ml = run_ml(X, cfg, model_dir or MODEL_DIR, force_retrain)
    return DetectionResult(cfg, bundle.n_transactions, rules, ml, X, unattached)
