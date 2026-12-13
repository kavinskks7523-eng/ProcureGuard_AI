"""Database access for the procurement data. All writes happen inside a single
transaction: an import either fully succeeds or leaves the database untouched."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone

import pandas as pd

from database.db import get_connection, init_db
from services.schemas import DATASETS
from services.validation import Lookups, ValidationResult


class DuplicateImportError(Exception):
    """The exact same file was already imported for this dataset."""


class ImportFailed(Exception):
    """The database rejected the import (it has been rolled back)."""


def file_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


# --------------------------------------------------------------------------- lookups
def build_lookups(dataset_key: str, with_rows: bool = False) -> Lookups:
    """Snapshot of the database for validation. with_rows=True also loads the stored
    records (needed to diff updates)."""
    ds = DATASETS[dataset_key]
    init_db()
    with get_connection() as conn:
        lk = Lookups()
        lk.existing_ids = {r[0] for r in conn.execute(f"SELECT {ds.pk} FROM {ds.table}")}
        if dataset_key == "purchase_orders":
            lk.suppliers = {r[0] for r in conn.execute("SELECT supplier_id FROM suppliers")}
        if dataset_key == "invoices":
            lk.suppliers = {r[0] for r in conn.execute("SELECT supplier_id FROM suppliers")}
            lk.purchase_orders = {r[0] for r in conn.execute("SELECT po_id FROM purchase_orders")}
            lk.invoice_keys = {
                (r[0], r[1].casefold()): r[2]
                for r in conn.execute("SELECT supplier_id, invoice_number, invoice_id FROM invoices")
            }
        elif dataset_key == "payments":
            lk.invoices = {r[0] for r in conn.execute("SELECT invoice_id FROM invoices")}
            lk.invoice_amounts = {r[0]: r[1] for r in conn.execute("SELECT invoice_id, amount FROM invoices")}
            lk.paid_totals = {r[0]: r[1] for r in conn.execute(
                "SELECT invoice_id, SUM(amount) FROM payments WHERE payment_status = 'Completed' GROUP BY invoice_id")}
        if with_rows:
            conn.row_factory = sqlite3.Row
            lk.existing_rows = {r[ds.pk]: dict(r) for r in conn.execute(f"SELECT * FROM {ds.table}")}
    return lk


def find_import_by_hash(dataset_key: str, digest: str) -> dict | None:
    init_db()
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM import_batches WHERE dataset = ? AND file_hash = ?", (dataset_key, digest)
        ).fetchone()
    return dict(row) if row else None


# --------------------------------------------------------------------------- audit
def log_audit(conn: sqlite3.Connection, username: str, action: str, entity_type: str,
              entity_id: str | None = None, old_value: str | None = None,
              new_value: str | None = None, details: str | None = None) -> None:
    conn.execute(
        "INSERT INTO audit_log (timestamp, username, action, entity_type, entity_id, old_value, new_value, details) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (_now(), username, action, entity_type, entity_id, old_value, new_value, details),
    )


# --------------------------------------------------------------------------- transactions
def rebuild_transactions(conn: sqlite3.Connection) -> None:
    """Create a transaction for every invoice that lacks one and refresh the
    payment-derived status. Never deletes rows and never touches risk columns."""
    conn.execute(
        """
        INSERT OR IGNORE INTO transactions
            (transaction_id, invoice_id, po_id, supplier_id, txn_date, amount,
             product, category, quantity, unit_price, department)
        SELECT 'TXN-' || i.invoice_id, i.invoice_id, i.po_id, i.supplier_id, i.invoice_date, i.amount,
               p.product, p.category, p.quantity, p.unit_price, p.department
        FROM invoices i JOIN purchase_orders p ON p.po_id = i.po_id
        """
    )
    conn.execute(
        """
        UPDATE transactions SET txn_date = src.invoice_date, amount = src.amount, supplier_id = src.supplier_id,
               po_id = src.po_id, product = src.product, category = src.category, quantity = src.quantity,
               unit_price = src.unit_price, department = src.department
        FROM (SELECT i.invoice_id, i.invoice_date, i.amount, i.supplier_id, i.po_id, p.product, p.category,
                     p.quantity, p.unit_price, p.department
              FROM invoices i JOIN purchase_orders p ON p.po_id = i.po_id) AS src
        WHERE transactions.invoice_id = src.invoice_id
        """
    )
    conn.execute(
        """
        UPDATE transactions SET status = CASE
            WHEN paid >= amount - 0.005 THEN 'Paid'
            WHEN paid > 0 THEN 'Partially Paid'
            ELSE 'Unpaid' END
        FROM (
            SELECT t.transaction_id AS tid,
                   COALESCE((SELECT SUM(pm.amount) FROM payments pm
                             WHERE pm.invoice_id = t.invoice_id AND pm.payment_status = 'Completed'), 0) AS paid
            FROM transactions t
        ) AS calc
        WHERE transactions.transaction_id = calc.tid
        """
    )


# --------------------------------------------------------------------------- import
def import_dataset(dataset_key: str, result: ValidationResult, filename: str,
                   data: bytes, username: str) -> dict:
    """Insert the validated rows atomically and record the batch + audit entry."""
    if not result.can_import:
        raise ImportFailed("There are no valid records to import.")
    ds = DATASETS[dataset_key]
    digest = file_hash(data)
    clean = result.clean.astype(object)
    clean = clean.where(clean.notna(), None)
    n_updates = result.update_count

    try:
        with get_connection() as conn:
            try:
                cur = conn.execute(
                    "INSERT INTO import_batches (dataset, filename, file_hash, uploaded_by, uploaded_at, "
                    "rows_total, rows_imported, rows_duplicate, rows_invalid, rows_updated) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (dataset_key, filename, digest, username, _now(), result.total_rows,
                     result.valid_count, result.duplicate_count, result.invalid_rows, n_updates),
                )
            except sqlite3.IntegrityError as exc:
                raise DuplicateImportError("This exact file has already been imported.") from exc
            import_id = cur.lastrowid
            cols = ds.names + ["import_id"]
            rows = [tuple(r) + (import_id,) for r in clean.itertuples(index=False, name=None)]
            if rows:
                conn.executemany(
                    f"INSERT INTO {ds.table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", rows
                )
            for pk, new, old in result.update_ops:                 # update mode: change only the differing columns
                sets = ", ".join(f"{c} = ?" for c in new)
                conn.execute(f"UPDATE {ds.table} SET {sets} WHERE {ds.pk} = ?", [*new.values(), pk])
                log_audit(conn, username, "UPDATE", ds.table, pk,
                          old_value=json.dumps(_audit_safe(old), default=str),
                          new_value=json.dumps(_audit_safe(new), default=str),
                          details=f"import #{import_id}; file={filename}")
            if dataset_key != "suppliers":
                rebuild_transactions(conn)
            log_audit(conn, username, "IMPORT", ds.table, str(import_id),
                      new_value=f"{result.valid_count} rows",
                      details=f"file={filename}; total={result.total_rows}; imported={result.valid_count}; "
                              f"updated={n_updates}; duplicates_skipped={result.duplicate_count}; "
                              f"invalid={result.invalid_rows}")
    except DuplicateImportError:
        raise
    except sqlite3.Error as exc:
        raise ImportFailed(f"The database rejected the import and nothing was saved: {exc}") from exc
    return {"import_id": import_id, "imported": result.valid_count, "updated": n_updates,
            "duplicates": result.duplicate_count, "invalid": result.invalid_rows}


def _audit_safe(d: dict) -> dict:
    """Audit entries never contain full bank account numbers."""
    return {k: (mask_account(v) if k == "bank_account_number" else v) for k, v in d.items()}


# --------------------------------------------------------------------------- undo
def _batch(conn: sqlite3.Connection, import_id: int):
    return conn.execute("SELECT * FROM import_batches WHERE import_id = ?", (import_id,)).fetchone()


def undo_blockers(import_id: int) -> list[str]:
    """Reasons why an import cannot be undone right now (empty list = safe to undo)."""
    init_db()
    with get_connection() as conn:
        b = _batch(conn, import_id)
        if b is None:
            return ["Import not found."]
        out: list[str] = []
        if b["rows_updated"]:
            out.append(f"This import also updated {b['rows_updated']} existing record(s); that cannot be "
                       "reverted automatically.")
        d = b["dataset"]
        q = lambda sql: conn.execute(sql, (import_id,)).fetchone()[0]
        if d == "suppliers":
            n = q("SELECT COUNT(*) FROM invoices WHERE supplier_id IN (SELECT supplier_id FROM suppliers WHERE import_id = ?)")
            if n:
                out.append(f"{n} invoice(s) use suppliers from this import. Undo those invoice imports first.")
        elif d == "purchase_orders":
            n = q("SELECT COUNT(*) FROM invoices WHERE po_id IN (SELECT po_id FROM purchase_orders WHERE import_id = ?)")
            if n:
                out.append(f"{n} invoice(s) use purchase orders from this import. Undo those invoice imports first.")
        elif d == "invoices":
            n = q("SELECT COUNT(*) FROM payments WHERE invoice_id IN (SELECT invoice_id FROM invoices WHERE import_id = ?)")
            if n:
                out.append(f"{n} payment(s) refer to invoices from this import. Undo those payment imports first.")
            n = q("SELECT COUNT(*) FROM fraud_alerts WHERE transaction_id IN (SELECT transaction_id FROM transactions "
                  "WHERE invoice_id IN (SELECT invoice_id FROM invoices WHERE import_id = ?))")
            if n:
                out.append(f"{n} fraud alert(s) exist for these invoices. Resolve or remove them first.")
        return out


def undo_import(import_id: int, username: str) -> dict:
    """Remove every record created by one import and free its file hash so a corrected file can be re-uploaded."""
    blockers = undo_blockers(import_id)
    if blockers:
        raise ImportFailed(" ".join(blockers))
    with get_connection() as conn:
        b = _batch(conn, import_id)
        ds = DATASETS[b["dataset"]]
        if b["dataset"] == "invoices":
            conn.execute("DELETE FROM transactions WHERE invoice_id IN "
                         "(SELECT invoice_id FROM invoices WHERE import_id = ?)", (import_id,))
        removed = conn.execute(f"DELETE FROM {ds.table} WHERE import_id = ?", (import_id,)).rowcount
        conn.execute("DELETE FROM import_batches WHERE import_id = ?", (import_id,))
        if b["dataset"] == "payments":
            rebuild_transactions(conn)                              # payment-derived status changes
        log_audit(conn, username, "UNDO_IMPORT", ds.table, str(import_id),
                  old_value=f"{removed} rows", details=f"file={b['filename']}; originally by {b['uploaded_by']} at {b['uploaded_at']}")
    return {"removed": removed, "dataset": b["dataset"], "filename": b["filename"]}


# --------------------------------------------------------------------------- reading
_TABLE_QUERIES = {
    "Suppliers": "SELECT supplier_id, supplier_name, registration_number, address, bank_name, "
                 "bank_account_number, bank_code, contact_person, contact_email, contact_phone, import_id "
                 "FROM suppliers ORDER BY supplier_id",
    "Purchase Orders": "SELECT po_id, product_id, product, category, quantity, unit_price, department, approval_date, import_id "
                       "FROM purchase_orders ORDER BY approval_date DESC",
    "Invoices": "SELECT invoice_id, invoice_number, supplier_id, invoice_date, amount, po_id, import_id "
                "FROM invoices ORDER BY invoice_date DESC",
    "Payments": "SELECT payment_id, invoice_id, payment_date, amount, payment_status, import_id "
                "FROM payments ORDER BY payment_date DESC",
    "Transactions": "SELECT transaction_id, invoice_id, po_id, supplier_id, txn_date, amount, product, category, "
                    "quantity, unit_price, department, status, risk_score, risk_category "
                    "FROM transactions ORDER BY txn_date DESC",
    "Fraud Alerts": "SELECT alert_id, transaction_id, alert_type, severity, description, status, created_at, "
                    "resolved_at, reviewed_by FROM fraud_alerts ORDER BY created_at DESC",
    "Audit Log": "SELECT log_id, timestamp, username, action, entity_type, entity_id, old_value, new_value, details "
                 "FROM audit_log ORDER BY log_id DESC",
}
TABLE_LABELS = list(_TABLE_QUERIES)
_COUNT_TABLES = {"Suppliers": "suppliers", "Purchase Orders": "purchase_orders", "Invoices": "invoices",
                 "Payments": "payments", "Transactions": "transactions", "Fraud Alerts": "fraud_alerts",
                 "Audit Log": "audit_log"}


def mask_account(value) -> str | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    s = str(value)
    return ("•" * max(len(s) - 4, 0)) + s[-4:]


def fetch_table(label: str, limit: int = 20000) -> pd.DataFrame:
    init_db()
    with get_connection() as conn:
        df = pd.read_sql_query(f"{_TABLE_QUERIES[label]} LIMIT {int(limit)}", conn)
    if label == "Suppliers" and "bank_account_number" in df:   # never show full account numbers
        df["bank_account_number"] = df["bank_account_number"].map(mask_account)
    return df


def table_counts() -> dict[str, int]:
    init_db()
    with get_connection() as conn:
        return {label: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for label, t in _COUNT_TABLES.items()}


def import_history() -> pd.DataFrame:
    init_db()
    with get_connection() as conn:
        return pd.read_sql_query(
            "SELECT import_id, uploaded_at, dataset, filename, uploaded_by, rows_total, rows_imported, "
            "rows_updated, rows_duplicate, rows_invalid FROM import_batches ORDER BY import_id DESC", conn)
