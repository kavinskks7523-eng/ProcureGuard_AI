"""Reusable KPI cards."""
from __future__ import annotations

import html

import streamlit as st

from config.settings import COLORS


def kpi_card(label: str, value: str, subtext: str = "", accent: str | None = None) -> None:
    """One KPI card. `accent` is a hex colour for the left bar."""
    color = accent or COLORS["blue"]
    sub = f'<div class="pg-kpi-sub">{html.escape(subtext)}</div>' if subtext else ""
    st.markdown(
        f"""
        <div class="pg-kpi" style="border-left:5px solid {color}">
            <div class="pg-kpi-label">{html.escape(label)}</div>
            <div class="pg-kpi-value">{html.escape(value)}</div>
            {sub}
        </div>
        """,
        unsafe_allow_html=True,
    )


def kpi_row(items: list[dict]) -> None:
    """items: [{label, value, subtext?, accent?}, ...] laid out in equal columns."""
    for col, item in zip(st.columns(len(items)), items):
        with col:
            kpi_card(item["label"], item["value"], item.get("subtext", ""), item.get("accent"))


def detail_card(title: str, items: dict) -> None:
    """Key/value card used on detail panels. Values are escaped; empty values show an en dash."""
    rows = "".join(
        f'<tr><td class="pg-k">{html.escape(str(k))}</td><td class="pg-v">{html.escape(str(v)) if v not in (None, "") else "–"}</td></tr>'
        for k, v in items.items()
    )
    st.markdown(f'<div class="pg-card"><h4>{html.escape(title)}</h4><table class="pg-kv">{rows}</table></div>',
                unsafe_allow_html=True)
