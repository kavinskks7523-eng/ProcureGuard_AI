"""Read-only database access for the assistant. The connection is opened in SQLite read-only mode and with query_only,
so even a coding mistake cannot modify or delete a record. Only fixed SQL strings from handlers.py are ever run; user text
is never placed into SQL, only bound as validated parameters."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from typing import Iterator
from urllib.parse import quote

import pandas as pd

from config.settings import get_settings
from database.db import init_db


@contextmanager
def readonly() -> Iterator[sqlite3.Connection]:
    init_db()
    path = get_settings().db_path
    conn = sqlite3.connect(f"file:{quote(str(path))}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    try:
        yield conn
    finally:
        conn.close()


def query(sql: str, params: tuple = ()) -> pd.DataFrame:
    """Run one fixed SELECT with bound parameters."""
    if not sql.lstrip().upper().startswith(("SELECT", "WITH")) or ";" in sql.strip().rstrip(";"):
        raise ValueError("only a single SELECT statement is allowed")
    with readonly() as c:
        return pd.read_sql_query(sql, c, params=params)


def scalar(sql: str, params: tuple = ()):
    with readonly() as c:
        return c.execute(sql, params).fetchone()[0]
