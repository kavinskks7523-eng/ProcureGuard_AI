"""Reusable alert list ("cards") for recent fraud alerts."""
from __future__ import annotations

import html

import pandas as pd
import streamlit as st

from config.settings import CURRENCY, RISK_COLORS


def alert_list(alerts: pd.DataFrame, limit: int = 6) -> None:
    if alerts.empty:
        st.info("No alerts in the selected period.")
        return
    cards = []
    for r in alerts.head(limit).itertuples():
        color = RISK_COLORS.get(r.severity, "#2F6FDE")
        cards.append(
            f'<div class="pg-alert" style="border-left:5px solid {color}">'
            f'<div class="pg-alert-top"><b>{html.escape(r.alert_type)}</b>'
            f'<span class="pg-sev" style="background:{color}">{html.escape(r.severity)}</span></div>'
            f'<div class="pg-alert-meta">{html.escape(r.supplier_name)} · {html.escape(r.transaction_id)} · '
            f'{CURRENCY}{r.amount:,.2f}</div>'
            f'<div class="pg-alert-meta">{r.date:%d %b %Y} · {html.escape(r.status)}</div></div>'
        )
    st.markdown("".join(cards), unsafe_allow_html=True)
