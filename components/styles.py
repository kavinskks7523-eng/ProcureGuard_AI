"""Global CSS theme (navy / white / subtle blue accents)."""
from __future__ import annotations

import streamlit as st

from config.settings import COLORS as C


def apply_theme(hide_sidebar: bool = False) -> None:
    hide = (
        """
        [data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"],
        [data-testid="collapsedControl"] { display: none !important; }
        """
        if hide_sidebar
        else ""
    )
    st.markdown(
        f"""
        <style>
        #MainMenu, footer {{ visibility: hidden; }}
        .stApp {{ background: {C['bg']}; color: {C['text']}; }}
        .block-container {{ padding-top: 2rem; max-width: 1200px; }}
        h1, h2, h3, h4 {{ color: {C['navy']}; letter-spacing: -0.01em; }}

        /* Sidebar */
        [data-testid="stSidebar"] {{ background: {C['navy']}; }}
        [data-testid="stSidebar"] * {{ color: #E6EEFB; }}
        [data-testid="stSidebar"] a {{ color: #9DB8EA !important; text-decoration: none; }}
        [data-testid="stSidebar"] hr {{ border-color: rgba(255,255,255,0.12); }}
        [data-testid="stSidebar"] .stButton > button {{
            width: 100%; background: transparent; color: #fff;
            border: 1px solid rgba(255,255,255,0.28); border-radius: 8px;
        }}
        [data-testid="stSidebar"] .stButton > button:hover {{
            background: {C['blue']}; border-color: {C['blue']};
        }}
        [data-testid="stSidebar"] [role="radiogroup"] label {{
            padding: 0.5rem 0.75rem; border-radius: 8px;
        }}
        [data-testid="stSidebar"] [role="radiogroup"] label:has(input:checked) {{
            background: rgba(47,111,222,0.35);
        }}

        /* Primary buttons / forms */
        .stButton > button[kind="primary"],
        [data-testid="stFormSubmitButton"] > button {{
            background: {C['blue']}; color: #fff; border: none;
            border-radius: 8px; font-weight: 600; padding: 0.6rem 1rem;
        }}
        .stButton > button[kind="primary"]:hover,
        [data-testid="stFormSubmitButton"] > button:hover {{ background: #2459B8; color: #fff; }}
        .stTextInput input {{ border-radius: 8px; }}
        [data-testid="stForm"] {{
            background: {C['white']}; border: 1px solid {C['border']};
            border-radius: 14px; padding: 1.75rem 1.75rem 1.25rem;
            box-shadow: 0 8px 28px rgba(11,31,58,0.08);
        }}

        /* Reusable cards */
        .pg-card {{
            background: {C['white']}; border: 1px solid {C['border']};
            border-radius: 14px; padding: 1.25rem 1.5rem;
            box-shadow: 0 2px 10px rgba(11,31,58,0.04);
        }}
        .pg-card h4 {{ margin: 0 0 0.35rem; font-size: 0.8rem; color: {C['muted']};
            text-transform: uppercase; letter-spacing: 0.06em; }}
        .pg-card .pg-value {{ font-size: 1.15rem; font-weight: 600; color: {C['navy']}; }}
        .pg-badge {{
            display: inline-block; background: {C['blue_soft']}; color: {C['blue']};
            border-radius: 999px; padding: 0.15rem 0.7rem; font-size: 0.75rem; font-weight: 600;
        }}

        /* Page header */
        .pg-header {{
            background: linear-gradient(120deg, {C['navy']} 0%, {C['navy_light']} 60%, #1C3F73 100%);
            border-radius: 16px; padding: 1.5rem 2rem; margin-bottom: 1.5rem;
        }}
        .pg-header h1 {{ color: #fff; margin: 0; font-size: 1.7rem; }}
        .pg-header p {{ color: #B9CBEA; margin: 0.3rem 0 0; }}

        /* Login branding */
        .pg-brand {{ text-align: center; margin-bottom: 1.25rem; }}
        .pg-brand .pg-logo {{
            width: 56px; height: 56px; margin: 0 auto 0.75rem; border-radius: 14px;
            background: {C['navy']}; color: #fff; display: flex; align-items: center;
            justify-content: center; font-size: 1.6rem;
        }}
        .pg-brand h1 {{ margin: 0; font-size: 2rem; }}
        .pg-brand p {{ color: {C['muted']}; margin: 0.35rem 0 0; font-size: 0.95rem; }}

        /* KPI cards */
        .pg-kpi {{ background: {C['white']}; border: 1px solid {C['border']}; border-radius: 14px;
            padding: 1rem 1.25rem; box-shadow: 0 2px 10px rgba(11,31,58,0.05); min-height: 112px; }}
        .pg-kpi-label {{ font-size: 0.78rem; color: {C['muted']}; text-transform: uppercase;
            letter-spacing: 0.06em; font-weight: 600; }}
        .pg-kpi-value {{ font-size: clamp(1.25rem, 2.1vw, 2rem); font-weight: 700; color: {C['navy']}; line-height: 1.25; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
        .pg-kpi-sub {{ font-size: 0.82rem; color: {C['muted']}; }}

        /* Demo banner + section titles */
        .pg-demo {{ background: #FFF8E6; border: 1px solid #F3DFA8; color: #7A5800; border-radius: 10px;
            padding: 0.55rem 1rem; font-size: 0.85rem; margin-bottom: 1.25rem; }}
        .pg-live {{ background: #E8F0FE; border: 1px solid #C5D8F8; color: #1F4FA8; border-radius: 10px;
            padding: 0.55rem 1rem; font-size: 0.85rem; margin-bottom: 1.25rem; }}
        .pg-sec {{ display: flex; align-items: baseline; gap: 0.75rem; margin: 1.5rem 0 0.5rem; }}
        .pg-sec h3 {{ margin: 0; font-size: 1.15rem; }}
        .pg-sec-cap {{ color: {C['muted']}; font-size: 0.85rem; }}

        /* Chart panels (bordered containers) */
        [data-testid="stVerticalBlockBorderWrapper"] {{ background: {C['white']}; border-radius: 14px; }}

        /* Alert cards */
        .pg-alert {{ background: {C['white']}; border: 1px solid {C['border']}; border-radius: 10px;
            padding: 0.65rem 1rem; margin-bottom: 0.6rem; }}
        .pg-alert-top {{ display: flex; justify-content: space-between; align-items: center; }}
        .pg-alert-meta {{ color: {C['muted']}; font-size: 0.82rem; margin-top: 0.15rem; }}
        .pg-sev {{ color: #fff; font-size: 0.7rem; font-weight: 700; border-radius: 999px; padding: 0.1rem 0.6rem; }}

        .pg-kv {{ width: 100%; border-collapse: collapse; margin-top: 0.4rem; }}
        .pg-kv td {{ padding: 0.3rem 0; border-bottom: 1px solid {C['border']}; font-size: 0.9rem; vertical-align: top; }}
        .pg-kv tr:last-child td {{ border-bottom: none; }}
        .pg-k {{ color: {C['muted']}; width: 42%; }}
        .pg-v {{ color: {C['navy']}; font-weight: 500; word-break: break-word; }}

        /* Narrow screens: tighter padding */
        @media (max-width: 900px) {{
            .block-container {{ padding: 1rem 0.75rem; }}
            .pg-kpi-value {{ font-size: 1.5rem; }}
        }}
        {hide}
        </style>
        """,
        unsafe_allow_html=True,
    )
