"""Reusable header / card components."""
from __future__ import annotations

import html

import streamlit as st

from config.settings import APP_NAME, APP_TAGLINE, DEMO_NOTICE


def page_header(title: str, subtitle: str = "") -> None:
    sub = f"<p>{html.escape(subtitle)}</p>" if subtitle else ""
    st.markdown(
        f'<div class="pg-header"><h1>{html.escape(title)}</h1>{sub}</div>',
        unsafe_allow_html=True,
    )


def brand_header() -> None:
    """Centered brand block used on the login screen."""
    st.markdown(
        f"""
        <div class="pg-brand">
            <div class="pg-logo">🛡️</div>
            <h1>{html.escape(APP_NAME)}</h1>
            <p>{html.escape(APP_TAGLINE)}</p>
        </div>
        """,
        unsafe_allow_html=True,
    )


def info_card(label: str, value: str) -> None:
    st.markdown(
        f'<div class="pg-card"><h4>{html.escape(label)}</h4>'
        f'<div class="pg-value">{html.escape(value)}</div></div>',
        unsafe_allow_html=True,
    )


def data_banner() -> None:
    """Label the data source: DEMO data until real records are imported."""
    from services.data_provider import has_real_data, is_demo  # local import keeps components light

    if is_demo():
        hint = ("You switched to demo data in the sidebar; your imported records are untouched."
                if has_real_data() else "Import your own records on the Data Upload page.")
        st.markdown(
            f'<div class="pg-demo"><b>DEMO DATA</b> &nbsp;{html.escape(DEMO_NOTICE)} {hint}</div>',
            unsafe_allow_html=True,
        )
    else:
        from services.data_provider import get_transactions

        scored = bool((get_transactions()["risk_category"] != "Unscored").any())
        note = ("Risk categories come from the rule-based score of the latest saved detection run (Fraud Alerts → Detection Engine)."
                if scored else "Not scored yet: run and save detection (Fraud Alerts → Detection Engine) to score transactions.")
        st.markdown(f'<div class="pg-live"><b>LIVE DATA</b> &nbsp;Showing records imported into the database. {note}</div>',
                    unsafe_allow_html=True)


def db_banner() -> None:
    """For pages that only ever show records stored in the database (never demo data)."""
    st.markdown(
        '<div class="pg-live"><b>LIVE DATA</b> &nbsp;Showing only records stored in the database.</div>',
        unsafe_allow_html=True,
    )


demo_banner = data_banner  # backwards-compatible name from Phase 2


def section_title(text: str, caption: str = "") -> None:
    cap = f'<span class="pg-sec-cap">{html.escape(caption)}</span>' if caption else ""
    st.markdown(f'<div class="pg-sec"><h3>{html.escape(text)}</h3>{cap}</div>', unsafe_allow_html=True)
