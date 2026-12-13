"""Fraud Alerts page (protected): alert list + review, detection engine, detection settings."""
from __future__ import annotations

import streamlit as st

from auth import require_login
from auth.session import current_user
from components.header import data_banner, page_header
from views.alert_management import render_alert_management
from views.detection_engine import render_detection_engine
from views.detection_settings import render_detection_settings


@require_login
def render_fraud_alerts() -> None:
    page_header("Fraud Alerts", "Review and manage flagged procurement activity")
    data_banner()
    user = current_user() or {}
    tab_alerts, tab_engine, tab_settings = st.tabs(["🚨  Alerts", "🧠  Detection Engine", "⚙️  Detection Settings"])
    with tab_alerts:
        render_alert_management(user)
    with tab_engine:
        render_detection_engine(user.get("username", "admin"))
    with tab_settings:
        render_detection_settings(user.get("username", "admin"))
