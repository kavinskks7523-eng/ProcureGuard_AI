"""Reusable filter widgets. Each page passes a unique `key` prefix."""
from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st


def date_range_filter(df: pd.DataFrame, key: str, label: str = "Date range") -> tuple[pd.Timestamp, pd.Timestamp]:
    """Date-range picker bounded by the data. Returns (start, end) timestamps.
    While the user has picked only one date, the range is open-ended."""
    if df.empty:
        lo = hi = date.today()
    else:
        lo, hi = df["date"].min().date(), df["date"].max().date()
    # The data bounds are part of the widget key: when the data changes (new import, demo/real switch)
    # the filter resets to the full range instead of silently hiding records behind a stale window.
    picked = st.date_input(label, value=(lo, hi), min_value=lo, max_value=hi, key=f"{key}_dates_{lo}_{hi}")
    if isinstance(picked, date):
        picked = (picked,)
    start = pd.Timestamp(picked[0]) if len(picked) >= 1 else pd.Timestamp(lo)
    end = pd.Timestamp(picked[1]) if len(picked) >= 2 else pd.Timestamp(hi)
    return start, end


def filter_by_date(df: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    return df[(df["date"] >= start) & (df["date"] <= end)]


def search_box(key: str, placeholder: str = "Search…") -> str:
    return st.text_input("Search", placeholder=placeholder, key=f"{key}_search", label_visibility="collapsed").strip()


def apply_search(df: pd.DataFrame, query: str, columns: list[str]) -> pd.DataFrame:
    """Case-insensitive 'contains' search across several columns."""
    if not query:
        return df
    mask = pd.Series(False, index=df.index)
    for c in columns:
        mask |= df[c].astype(str).str.contains(query, case=False, regex=False, na=False)
    return df[mask]
