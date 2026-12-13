"""Persisted detection settings (table ``app_settings``). Defaults are demonstration values (see config.py)."""
from __future__ import annotations

import json

from database.db import get_connection
from fraud.config import DetectionConfig

KEY = "detection_config"


def load_config() -> DetectionConfig:
    """Stored settings overlaid on the defaults; unreadable or invalid stored values fall back to the defaults."""
    try:
        with get_connection() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key=?", (KEY,)).fetchone()
        return DetectionConfig.from_dict(json.loads(row[0])) if row else DetectionConfig()
    except (ValueError, TypeError, KeyError):
        return DetectionConfig()


def is_customised() -> bool:
    with get_connection() as conn:
        return conn.execute("SELECT 1 FROM app_settings WHERE key=?", (KEY,)).fetchone() is not None


def save_config(cfg: DetectionConfig, username: str) -> None:
    cfg.validate()
    with get_connection() as conn:
        old = conn.execute("SELECT value FROM app_settings WHERE key=?", (KEY,)).fetchone()
        conn.execute("INSERT INTO app_settings (key, value, updated_by) VALUES (?,?,?) ON CONFLICT(key) DO UPDATE SET "
                     "value=excluded.value, updated_by=excluded.updated_by, updated_at=CURRENT_TIMESTAMP",
                     (KEY, json.dumps(cfg.to_dict()), username))
        conn.execute("INSERT INTO audit_log (username, action, entity_type, entity_id, old_value, new_value, details) "
                     "VALUES (?,?,?,?,?,?,?)", (username, "UPDATE_SETTINGS", "app_settings", KEY, old[0] if old else None,
                                                json.dumps(cfg.to_dict()), "detection thresholds / weights"))


def reset_config(username: str) -> None:
    with get_connection() as conn:
        old = conn.execute("SELECT value FROM app_settings WHERE key=?", (KEY,)).fetchone()
        conn.execute("DELETE FROM app_settings WHERE key=?", (KEY,))      # only the settings row, never user data
        conn.execute("INSERT INTO audit_log (username, action, entity_type, entity_id, old_value, details) VALUES (?,?,?,?,?,?)",
                     (username, "RESET_SETTINGS", "app_settings", KEY, old[0] if old else None, "restored demonstration defaults"))
