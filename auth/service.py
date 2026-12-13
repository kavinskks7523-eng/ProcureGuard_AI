"""Authentication business logic: admin seeding and credential checks."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from auth.security import DUMMY_HASH, hash_password, verify_password
from config.settings import (
    LOCKOUT_MINUTES,
    MAX_FAILED_ATTEMPTS,
    MIN_PASSWORD_LENGTH,
    get_settings,
)
from database.db import get_connection, init_db

GENERIC_ERROR = "Invalid username/email or password."


@dataclass(frozen=True)
class AuthResult:
    success: bool
    message: str = ""
    user: dict | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def seed_admin() -> str:
    """Create the development admin from environment variables if missing.

    Returns a short status string. Credentials come from .env, never source.
    """
    init_db()
    s = get_settings()
    if not (s.admin_username and s.admin_email and s.admin_password):
        return "missing-env"
    if len(s.admin_password) < MIN_PASSWORD_LENGTH:
        return "weak-password"
    with get_connection() as conn:
        exists = conn.execute(
            "SELECT 1 FROM users WHERE username = ? OR email = ?",
            (s.admin_username, s.admin_email),
        ).fetchone()
        if exists:
            return "exists"
        conn.execute(
            "INSERT INTO users (username, email, password_hash, role) VALUES (?, ?, ?, 'admin')",
            (s.admin_username.strip(), s.admin_email.strip().lower(), hash_password(s.admin_password)),
        )
    return "created"


def authenticate(identifier: str, password: str) -> AuthResult:
    """Verify credentials by username OR email. Uses a generic error message
    so callers cannot learn whether an account exists."""
    identifier = (identifier or "").strip()
    if not identifier or not password:
        return AuthResult(False, "Please enter your username/email and password.")

    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ? OR email = ?",
            (identifier, identifier),
        ).fetchone()

        if row is None:
            verify_password(password, DUMMY_HASH)  # timing equalisation
            return AuthResult(False, GENERIC_ERROR)

        locked_until = row["locked_until"]
        if locked_until and datetime.fromisoformat(locked_until) > _now():
            return AuthResult(
                False,
                f"Too many failed attempts. Try again in {LOCKOUT_MINUTES} minutes.",
            )

        if not row["is_active"] or not verify_password(password, row["password_hash"]):
            attempts = row["failed_attempts"] + 1
            lock = None
            if attempts >= MAX_FAILED_ATTEMPTS:
                lock = (_now() + timedelta(minutes=LOCKOUT_MINUTES)).isoformat()
                attempts = 0
            conn.execute(
                "UPDATE users SET failed_attempts = ?, locked_until = ? WHERE id = ?",
                (attempts, lock, row["id"]),
            )
            return AuthResult(False, GENERIC_ERROR)

        conn.execute(
            "UPDATE users SET failed_attempts = 0, locked_until = NULL, last_login = ? WHERE id = ?",
            (_now().isoformat(), row["id"]),
        )
        user = {
            "id": row["id"],
            "username": row["username"],
            "email": row["email"],
            "role": row["role"],
        }
        return AuthResult(True, "Welcome back.", user)
