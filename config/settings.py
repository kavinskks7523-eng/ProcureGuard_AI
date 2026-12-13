"""Central configuration. Secrets are read from the environment / .env file,
never hard-coded in source."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

APP_NAME = "ProcureGuard AI"
APP_TAGLINE = "Intelligent AI System for Smart Procurement Fraud Detection"
APP_VERSION = "0.8.0 (Phase 8)"

# Brand palette (navy / white / subtle blue accents)
COLORS = {
    "navy": "#0B1F3A",
    "navy_light": "#13294B",
    "blue": "#2F6FDE",
    "blue_soft": "#E8F0FE",
    "border": "#D6E0F0",
    "text": "#0B1F3A",
    "muted": "#5B6B82",
    "bg": "#F5F8FD",
    "white": "#FFFFFF",
    "danger": "#C62828",
}

# Dashboard (Phase 2)
CURRENCY = "₹"                     # display symbol (Indian rupee)
RISK_HIGH_MIN = 70                 # score >= 70  -> High
RISK_MEDIUM_MIN = 40               # score 40-69 -> Medium, below -> Low
RISK_ORDER = ["High", "Medium", "Low"]
RISK_ORDER_ALL = RISK_ORDER + ["Unscored"]   # Unscored = imported data, no risk score yet (Phase 4)
RISK_COLORS = {"High": "#C62828", "Medium": "#E6A23C", "Low": "#2E9E6B", "Unscored": "#8A99B0"}
DEMO_NOTICE = (
    "Demonstration data: every record on this page is randomly generated sample data. "
    "No real suppliers or transactions are shown, and risk scores are not produced by a fraud model yet."
)

# Data upload (Phase 3)
MAX_UPLOAD_ROWS = 50_000
MAX_UPLOAD_MB = 20
TEMPLATES_DIR = BASE_DIR / "templates"

# History pages (Phase 4)
PRICE_UNUSUAL_PCT = 25             # price change >= this % vs previous / historical median = "Unusual"
INVOICE_PO_DIFF_PCT = 10           # invoice amount differs from PO value by more than this % = observation

# Persistent login (survives browser refresh)
SESSION_COOKIE = "pg_session"
SESSION_HOURS = 8

# Auth policy
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_MINUTES = 5
MIN_PASSWORD_LENGTH = 8


@dataclass(frozen=True)
class Settings:
    db_path: Path
    admin_username: str | None
    admin_email: str | None
    admin_password: str | None


def get_settings() -> Settings:
    """Read settings at call time so tests can override env vars."""
    db = os.getenv("PROCUREGUARD_DB_PATH") or str(BASE_DIR / "data" / "procureguard.db")
    return Settings(
        db_path=Path(db),
        admin_username=os.getenv("ADMIN_USERNAME"),
        admin_email=os.getenv("ADMIN_EMAIL"),
        admin_password=os.getenv("ADMIN_PASSWORD"),
    )

# Phase 5 – detection engine
MODEL_DIR = Path(os.getenv("PROCUREGUARD_MODEL_DIR", str(BASE_DIR / "models")))
