"""Machine-learning anomaly detection (Isolation Forest). NO rule logic in this module.

MODEL INPUTS   One row per transaction with the numeric features in ``features.FEATURES``.
PIPELINE       median imputation of missing values  ->  IsolationForest (unsupervised).
MODEL OUTPUTS  ``anomaly_score``: higher = easier to isolate = more unusual compared with the OTHER
               transactions in the data. It is NOT a probability of fraud.
               ``flagged``: the top ``ml_flag_fraction`` of scores, nominated for human review.
WHAT THIS IS NOT
               There are no labelled fraud cases, so no accuracy, precision or recall can be computed, and none
               is reported. An anomaly can be a perfectly legitimate unusual purchase.

The trained pipeline is stored with joblib, next to a JSON file holding its SHA-256, scikit-learn version, feature
list and training size. A model is only reloaded when all of those match; otherwise it is retrained.
SECURITY: joblib files are pickles. Only load files this application wrote into its own models/ folder.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import IsolationForest
from sklearn.impute import SimpleImputer
from sklearn.pipeline import Pipeline

from fraud.config import DetectionConfig
from fraud.features import FEATURES

MODEL_FILE = "isolation_forest.joblib"
META_FILE = "isolation_forest.json"


@dataclass
class MlResult:
    scores: pd.DataFrame          # index transaction_id: anomaly_score, score_rank, flagged, top_factors
    status: str                   # loaded | trained | retrained (reason) | skipped (reason)
    meta: dict                    # model metadata (empty when skipped)

    @property
    def ran(self) -> bool:
        return not self.scores.empty


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_pipeline(cfg: DetectionConfig) -> Pipeline:
    return Pipeline([
        ("impute", SimpleImputer(strategy="median", keep_empty_features=True)),
        ("forest", IsolationForest(n_estimators=cfg.ml_n_estimators, contamination="auto",
                                   random_state=cfg.ml_random_state)),
    ])


def save_model(pipe: Pipeline, n_samples: int, cfg: DetectionConfig, model_dir: Path) -> dict:
    model_dir.mkdir(parents=True, exist_ok=True)
    mp = model_dir / MODEL_FILE
    joblib.dump(pipe, mp)
    meta = {"trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "n_samples": int(n_samples),
            "features": FEATURES, "sklearn_version": sklearn.__version__, "sha256": _sha(mp),
            "n_estimators": cfg.ml_n_estimators, "random_state": cfg.ml_random_state}
    (model_dir / META_FILE).write_text(json.dumps(meta, indent=2))
    return meta


def load_model(model_dir: Path) -> tuple[Pipeline | None, dict, str]:
    """Return (pipeline, meta, reason). pipeline is None when nothing usable is stored."""
    mp, jp = model_dir / MODEL_FILE, model_dir / META_FILE
    if not mp.exists() or not jp.exists():
        return None, {}, "no saved model"
    try:
        meta = json.loads(jp.read_text())
    except (OSError, ValueError):
        return None, {}, "model metadata unreadable"
    if meta.get("sha256") != _sha(mp):
        return None, {}, "model file does not match its recorded checksum"
    if meta.get("sklearn_version") != sklearn.__version__:
        return None, {}, f"saved with scikit-learn {meta.get('sklearn_version')}, running {sklearn.__version__}"
    if meta.get("features") != FEATURES:
        return None, {}, "feature list changed since training"
    try:
        return joblib.load(mp), meta, ""
    except Exception as exc:  # corrupt pickle etc.
        return None, {}, f"model could not be loaded ({type(exc).__name__})"


def explain(X: pd.DataFrame, pipe: Pipeline, ids: list, top: int = 3) -> dict[str, str]:
    """Descriptive only: which features of a flagged row sit furthest from the typical (median) value.
    This is NOT the forest's internal reasoning; it helps a reviewer see what looks unusual."""
    Xi = pd.DataFrame(pipe.named_steps["impute"].transform(X), index=X.index, columns=X.columns)
    med = Xi.median()
    mad = (Xi - med).abs().median() * 1.4826
    scale = mad.where(mad > 0, Xi.std(ddof=0)).replace(0, np.nan)
    out = {}
    for tid in ids:
        z = ((Xi.loc[tid] - med) / scale).abs().dropna().sort_values(ascending=False).head(top)
        out[tid] = "; ".join(f"{f} = {Xi.loc[tid, f]:.4g} (typical {med[f]:.4g})" for f in z.index if z[f] > 0)
    return out


def run_ml(X: pd.DataFrame, cfg: DetectionConfig, model_dir: Path, force_retrain: bool = False) -> MlResult:
    n = len(X)
    if n < cfg.ml_min_samples:
        return MlResult(pd.DataFrame(), f"skipped: {n} transactions, at least {cfg.ml_min_samples} are needed to train", {})
    pipe, meta, reason = (None, {}, "retrain requested") if force_retrain else load_model(model_dir)
    if pipe is not None and n > meta["n_samples"] * (1 + cfg.ml_retrain_growth):
        pipe, reason = None, f"data grew from {meta['n_samples']} to {n} transactions"
    if pipe is None:
        pipe = build_pipeline(cfg).fit(X)
        meta = save_model(pipe, n, cfg, model_dir)
        status = "trained (first run)" if reason == "no saved model" else f"retrained ({reason})"
    else:
        status = "loaded saved model"
    raw = -pipe.score_samples(X)                         # higher = more anomalous
    s = pd.DataFrame({"anomaly_score": raw}, index=X.index)
    s["score_rank"] = s["anomaly_score"].rank(ascending=False, method="first").astype(int)
    k = max(1, int(np.ceil(cfg.ml_flag_fraction * n)))
    s["flagged"] = s["score_rank"] <= k
    s["top_factors"] = ""
    flagged_ids = s.index[s["flagged"]].tolist()
    for tid, txt in explain(X, pipe, flagged_ids).items():
        s.loc[tid, "top_factors"] = txt
    return MlResult(s.sort_values("score_rank"), status, meta)
