from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from string import Template
from typing import Any, TypeAlias

from psycopg.rows import dict_row
from psycopg import Connection

from .errors import InfrastructureError
from .settings import ROOT, Settings, get_settings

import time
import psycopg


Row: TypeAlias = dict[str, Any]
Conn: TypeAlias = "Connection[Row]"


def connect(dsn: str, autocommit: bool = False, retries: int = 30) -> Conn:
    last: Exception | None = None
    for _ in range(retries):
        try:
            return psycopg.connect(dsn, autocommit=autocommit, row_factory=dict_row)
        except psycopg.OperationalError as e:  # container still starting
            last = e
            time.sleep(1)
    raise InfrastructureError(
        f"cannot connect to {dsn.split('@')[-1]}: {last}")


def read_sql(path: str | Path) -> str:
    return Path(ROOT / path if not Path(path).is_absolute() else path).read_text()


def render_sql(path: str | Path, s: Settings | None = None, **extra: Any) -> str:
    """SQL lives in .sql files; $placeholders are filled with names built by the naming function.
    (Files that use $$ dollar-quoting are read raw with read_sql, never templated.)"""
    s = s or get_settings()
    return Template(read_sql(path)).safe_substitute({**s.names.sql_vars(), **extra})


def run_sql_file(conn: Conn, path: str | Path, s: Settings | None = None, **extra: Any) -> None:
    conn.execute(render_sql(path, s, **extra))


def fetch_all(conn: Conn, sql: str, params: Iterable[Any] | None = None) -> list[dict[str, Any]]:
    return conn.execute(sql, tuple(params) if params else None).fetchall()


def fetch_one(conn: Conn, sql: str, params: Iterable[Any] | None = None) -> dict[str, Any] | None:
    return conn.execute(sql, tuple(params) if params else None).fetchone()


def req(row: Row | None) -> Row:
    """A row that must exist (aggregate queries always return one); a clear error instead of a TypeError."""
    if row is None:
        raise LookupError("expected one row, query returned none")
    return row


def one(conn: Conn, sql: str, params: Iterable[Any] | None = None) -> Row:
    """Exactly one row, or an error (aggregate queries always return one)."""
    row = fetch_one(conn, sql, params)
    if row is None:
        raise LookupError(f"query returned no row: {sql[:80]}")
    return row


def scalar(conn: Conn, sql: str, params: Iterable[Any] | None = None) -> Any:
    row = fetch_one(conn, sql, params)
    return next(iter(row.values())) if row else None


def oltp(s: Settings | None = None, autocommit: bool = False) -> Conn:
    return connect((s or get_settings()).oltp_dsn.get_secret_value(), autocommit)


def olap(s: Settings | None = None, autocommit: bool = False) -> Conn:
    return connect((s or get_settings()).olap_dsn.get_secret_value(), autocommit)
