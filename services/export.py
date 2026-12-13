"""Safe CSV export helpers."""
from __future__ import annotations

import pandas as pd

_DANGEROUS = ("=", "+", "-", "@", "\t", "\r")


def _neutralise(v):
    # Text starting with = + - @ would run as a formula when opened in Excel.
    if isinstance(v, str) and v.startswith(_DANGEROUS):
        return "'" + v
    return v


def to_csv_bytes(df: pd.DataFrame) -> bytes:
    safe = df.copy()
    for c in safe.columns:
        if safe[c].dtype == object or str(safe[c].dtype).startswith("str"):
            safe[c] = safe[c].map(_neutralise)
    return safe.to_csv(index=False).encode("utf-8-sig")
