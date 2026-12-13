"""SQLite connection helper and versioned, NON-DESTRUCTIVE schema migrations.

Startup only ever runs CREATE TABLE/INDEX IF NOT EXISTS. Nothing is dropped,
truncated or rewritten, so existing users and imported data always survive.
The applied version is tracked with PRAGMA user_version.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from typing import Iterator

from config.settings import get_settings

# --- Migration 1 (Phase 1): authentication ---------------------------------
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    username        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    email           TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash   TEXT NOT NULL,
    role            TEXT NOT NULL DEFAULT 'admin',
    is_active       INTEGER NOT NULL DEFAULT 1,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until    TEXT,
    last_login      TEXT,
    created_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

# --- Migration 2 (Phase 3): procurement data -------------------------------
PROCUREMENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS import_batches (
    import_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    dataset       TEXT NOT NULL,
    filename      TEXT NOT NULL,
    file_hash     TEXT NOT NULL,            -- SHA-256 of the uploaded file
    uploaded_by   TEXT NOT NULL,
    uploaded_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    rows_total    INTEGER NOT NULL,
    rows_imported INTEGER NOT NULL,
    rows_duplicate INTEGER NOT NULL DEFAULT 0,
    rows_invalid  INTEGER NOT NULL DEFAULT 0,
    UNIQUE (dataset, file_hash)             -- the same file cannot be imported twice
);

CREATE TABLE IF NOT EXISTS suppliers (
    supplier_id         TEXT PRIMARY KEY,
    supplier_name       TEXT NOT NULL,
    registration_number TEXT,
    address             TEXT,
    bank_name           TEXT,
    bank_account_number TEXT,
    bank_code           TEXT,
    contact_person      TEXT,
    contact_email       TEXT,
    contact_phone       TEXT,
    import_id           INTEGER REFERENCES import_batches(import_id),
    created_at          TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS purchase_orders (
    po_id         TEXT PRIMARY KEY,
    product       TEXT NOT NULL,
    category      TEXT NOT NULL DEFAULT 'Uncategorised',
    quantity      REAL NOT NULL CHECK (quantity > 0),
    unit_price    REAL NOT NULL CHECK (unit_price > 0),
    department    TEXT NOT NULL,
    approval_date TEXT NOT NULL,            -- ISO date YYYY-MM-DD
    import_id     INTEGER REFERENCES import_batches(import_id),
    created_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS invoices (
    invoice_id     TEXT PRIMARY KEY,
    invoice_number TEXT NOT NULL,
    supplier_id    TEXT NOT NULL REFERENCES suppliers(supplier_id),
    invoice_date   TEXT NOT NULL,
    amount         REAL NOT NULL CHECK (amount > 0),
    po_id          TEXT NOT NULL REFERENCES purchase_orders(po_id),
    import_id      INTEGER REFERENCES import_batches(import_id),
    created_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (supplier_id, invoice_number)    -- same supplier cannot bill one number twice
);

CREATE TABLE IF NOT EXISTS payments (
    payment_id     TEXT PRIMARY KEY,
    invoice_id     TEXT NOT NULL REFERENCES invoices(invoice_id),
    payment_date   TEXT NOT NULL,
    amount         REAL NOT NULL CHECK (amount > 0),
    payment_status TEXT NOT NULL,
    import_id      INTEGER REFERENCES import_batches(import_id),
    created_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- One row per invoice, joined with its PO. Risk columns stay NULL until the
-- Phase 4 scoring engine fills them in.
CREATE TABLE IF NOT EXISTS transactions (
    transaction_id TEXT PRIMARY KEY,
    invoice_id     TEXT NOT NULL UNIQUE REFERENCES invoices(invoice_id),
    po_id          TEXT NOT NULL REFERENCES purchase_orders(po_id),
    supplier_id    TEXT NOT NULL REFERENCES suppliers(supplier_id),
    txn_date       TEXT NOT NULL,
    amount         REAL NOT NULL,
    product        TEXT,
    category       TEXT,
    quantity       REAL,
    unit_price     REAL,
    department     TEXT,
    status         TEXT NOT NULL DEFAULT 'Unpaid',   -- Paid / Partially Paid / Unpaid
    risk_score     REAL,
    risk_category  TEXT,
    scored_at      TEXT,
    created_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS fraud_alerts (
    alert_id       TEXT PRIMARY KEY,
    transaction_id TEXT NOT NULL REFERENCES transactions(transaction_id),
    alert_type     TEXT NOT NULL,
    severity       TEXT NOT NULL CHECK (severity IN ('High', 'Medium', 'Low')),
    description    TEXT,
    status         TEXT NOT NULL DEFAULT 'Open'
                   CHECK (status IN ('Open', 'Investigating', 'Resolved', 'Dismissed')),
    created_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    resolved_at    TEXT,
    reviewed_by    TEXT
);

-- Audit / review history: who did what, and when.
CREATE TABLE IF NOT EXISTS audit_log (
    log_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    username    TEXT NOT NULL,
    action      TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id   TEXT,
    old_value   TEXT,
    new_value   TEXT,
    details     TEXT
);

CREATE INDEX IF NOT EXISTS idx_invoices_supplier ON invoices(supplier_id);
CREATE INDEX IF NOT EXISTS idx_invoices_po       ON invoices(po_id);
CREATE INDEX IF NOT EXISTS idx_payments_invoice  ON payments(invoice_id);
CREATE INDEX IF NOT EXISTS idx_txn_supplier      ON transactions(supplier_id);
CREATE INDEX IF NOT EXISTS idx_txn_date          ON transactions(txn_date);
CREATE INDEX IF NOT EXISTS idx_alerts_txn        ON fraud_alerts(transaction_id);
CREATE INDEX IF NOT EXISTS idx_audit_entity      ON audit_log(entity_type, entity_id);
"""

def _migration_3(conn: sqlite3.Connection) -> None:
    """Phase 3.1: track updated rows per import + server-side login sessions."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(import_batches)")}
    if "rows_updated" not in cols:
        conn.execute("ALTER TABLE import_batches ADD COLUMN rows_updated INTEGER NOT NULL DEFAULT 0")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS login_sessions (
            token_hash TEXT PRIMARY KEY,                       -- SHA-256 of the cookie token (never the token)
            user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_user ON login_sessions(user_id)")


def _migration_4(conn: sqlite3.Connection) -> None:
    """Phase 4: optional product ID on purchase orders (groups repeat purchases of one product)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(purchase_orders)")}
    if "product_id" not in cols:
        conn.execute("ALTER TABLE purchase_orders ADD COLUMN product_id TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_po_product_id ON purchase_orders(product_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_po_approval ON purchase_orders(approval_date)")


def _migration_5(conn: sqlite3.Connection) -> None:
    """Phase 5: detection engine. Non-destructive: only adds columns / tables / indexes."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(fraud_alerts)")}
    for name, ddl in (("source", "TEXT NOT NULL DEFAULT 'rule'"),   # 'rule' | 'ml' (demo/legacy rows: 'rule')
                      ("rule_code", "TEXT"), ("evidence", "TEXT"),   # JSON facts behind the alert
                      ("fingerprint", "TEXT"),                       # stable key: re-running never duplicates
                      ("run_id", "INTEGER")):
        if name not in cols:
            conn.execute(f"ALTER TABLE fraud_alerts ADD COLUMN {name} {ddl}")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_alerts_fingerprint ON fraud_alerts(fingerprint) "
                 "WHERE fingerprint IS NOT NULL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS detection_runs (
            run_id            INTEGER PRIMARY KEY AUTOINCREMENT,
            run_at            TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            run_by            TEXT NOT NULL,
            config_json       TEXT NOT NULL,
            n_transactions    INTEGER NOT NULL,
            n_rule_findings   INTEGER NOT NULL,
            n_ml_flagged      INTEGER NOT NULL,
            new_alerts        INTEGER NOT NULL,
            model_status      TEXT,
            model_trained_at  TEXT,
            model_n_samples   INTEGER
        )
        """)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ml_anomaly_scores (
            run_id         INTEGER NOT NULL REFERENCES detection_runs(run_id),
            transaction_id TEXT NOT NULL REFERENCES transactions(transaction_id),
            anomaly_score  REAL NOT NULL,          -- higher = more unusual (NOT a fraud probability)
            score_rank     INTEGER NOT NULL,       -- 1 = most unusual
            flagged        INTEGER NOT NULL,
            top_factors    TEXT,
            PRIMARY KEY (run_id, transaction_id)
        )
        """)


def _migration_6(conn: sqlite3.Connection) -> None:
    """Phase 5.2: editable application settings (key/value). Non-destructive."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS app_settings (
            key        TEXT PRIMARY KEY,
            value      TEXT NOT NULL,
            updated_by TEXT,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """)


def _migration_7(conn: sqlite3.Connection) -> None:
    """Phase 6: alert review workflow, per-transaction risk records, delete protection.

    * fraud_alerts is rebuilt (copy -> verify -> swap) because SQLite cannot change a CHECK constraint. Existing rows are
      kept; 'Investigating' becomes 'Under Review' and the old 'Dismissed' (only used for stale alerts) becomes 'Closed'.
    * New append-only alert_review_history; new transaction_risk (score breakdown + explanation).
    * Triggers refuse DELETE on alerts, review history and audit_log, and UPDATE on review history."""
    ddl = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='fraud_alerts'").fetchone()[0]
    if "Under Review" not in ddl:
        old_cols = [r[1] for r in conn.execute("PRAGMA table_info(fraud_alerts)")]
        conn.execute("DROP TABLE IF EXISTS fraud_alerts_new")
        conn.execute(
            """
            CREATE TABLE fraud_alerts_new (
                alert_id       TEXT PRIMARY KEY,
                transaction_id TEXT NOT NULL REFERENCES transactions(transaction_id),
                alert_type     TEXT NOT NULL,
                severity       TEXT NOT NULL CHECK (severity IN ('High', 'Medium', 'Low')),
                description    TEXT,
                status         TEXT NOT NULL DEFAULT 'Open'
                               CHECK (status IN ('Open', 'Under Review', 'Resolved', 'False Positive', 'Closed')),
                created_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                resolved_at    TEXT,
                reviewed_by    TEXT,
                reviewed_at    TEXT,
                source         TEXT NOT NULL DEFAULT 'rule',
                rule_code      TEXT,
                evidence       TEXT,
                fingerprint    TEXT,
                run_id         INTEGER
            )
            """)
        new_cols = [r[1] for r in conn.execute("PRAGMA table_info(fraud_alerts_new)")]
        common = [c for c in new_cols if c in old_cols]
        sel = ", ".join("CASE status WHEN 'Investigating' THEN 'Under Review' WHEN 'Dismissed' THEN 'Closed' ELSE status END"
                        if c == "status" else c for c in common)
        conn.execute(f"INSERT INTO fraud_alerts_new ({', '.join(common)}) SELECT {sel} FROM fraud_alerts")
        n_old = conn.execute("SELECT COUNT(*) FROM fraud_alerts").fetchone()[0]
        n_new = conn.execute("SELECT COUNT(*) FROM fraud_alerts_new").fetchone()[0]
        if n_old != n_new:                                   # never swap unless every row was copied
            conn.execute("DROP TABLE fraud_alerts_new")
            raise RuntimeError("fraud_alerts migration aborted: row count mismatch")
        conn.execute("DROP TABLE fraud_alerts")
        conn.execute("ALTER TABLE fraud_alerts_new RENAME TO fraud_alerts")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_alerts_txn ON fraud_alerts(transaction_id)")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_alerts_fingerprint ON fraud_alerts(fingerprint) WHERE fingerprint IS NOT NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_alerts_status ON fraud_alerts(status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_alerts_created ON fraud_alerts(created_at)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS alert_review_history (
            history_id    INTEGER PRIMARY KEY AUTOINCREMENT,
            alert_id      TEXT NOT NULL REFERENCES fraud_alerts(alert_id),
            action        TEXT NOT NULL,              -- STATUS_CHANGE | NOTE
            old_status    TEXT,
            new_status    TEXT,
            notes         TEXT,
            reviewer      TEXT NOT NULL,
            reviewer_role TEXT,
            reviewed_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_review_alert ON alert_review_history(alert_id, history_id)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS transaction_risk (
            transaction_id TEXT PRIMARY KEY REFERENCES transactions(transaction_id) ON DELETE CASCADE,
            run_id         INTEGER,
            risk_score     REAL NOT NULL,
            risk_category  TEXT NOT NULL,
            breakdown      TEXT NOT NULL,            -- JSON: indicator, severity, points (weights used at scoring time)
            explanation    TEXT NOT NULL,
            scored_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """)
    for name, event, tbl, msg in (
            ("trg_no_delete_alerts", "DELETE", "fraud_alerts", "alerts cannot be deleted"),
            ("trg_no_delete_review_history", "DELETE", "alert_review_history", "review history cannot be deleted"),
            ("trg_no_update_review_history", "UPDATE", "alert_review_history", "review history is append-only"),
            ("trg_no_delete_audit_log", "DELETE", "audit_log", "audit records cannot be deleted")):
        conn.execute(f"CREATE TRIGGER IF NOT EXISTS {name} BEFORE {event} ON {tbl} BEGIN SELECT RAISE(ABORT, '{msg}'); END")


def _migration_8(conn: sqlite3.Connection) -> None:
    """Phase 7: optional supplier on purchase orders (nullable, so existing rows and imports are untouched)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(purchase_orders)")}
    if "supplier_id" not in cols:
        conn.execute("ALTER TABLE purchase_orders ADD COLUMN supplier_id TEXT REFERENCES suppliers(supplier_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_po_supplier ON purchase_orders(supplier_id)")


MIGRATIONS: list[tuple[int, object]] = [(1, SCHEMA), (2, PROCUREMENT_SCHEMA), (3, _migration_3), (4, _migration_4), (5, _migration_5), (6, _migration_6), (7, _migration_7), (8, _migration_8)]


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    path = get_settings().db_path
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """Apply any pending migrations (idempotent, never destructive)."""
    with get_connection() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        current = conn.execute("PRAGMA user_version").fetchone()[0]
        for version, sql in MIGRATIONS:
            if version > current:
                if callable(sql):
                    sql(conn)
                else:
                    conn.executescript(sql)
                conn.execute(f"PRAGMA user_version = {version}")
