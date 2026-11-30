from __future__ import annotations

from typing import Any

from ..db import Conn

import json


def write_ledger(conn: Conn, rows: list[dict[str, Any]]) -> None:
    for r in rows:
        conn.execute(
            "INSERT INTO qa.defect_ledger (defect_id, sim_day, table_name, primary_key, kind, detail, expected_outcome)"
            " VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (
                r["defect_id"],
                r["sim_day"],
                r["table_name"],
                str(r["primary_key"]),
                r["kind"],
                json.dumps(r.get("detail") or {}, default=str),
                r["expected_outcome"],
            ),
        )


def write_canaries(conn: Conn, rows: list[dict[str, Any]]) -> None:
    for r in rows:
        conn.execute(
            "INSERT INTO qa.canary_registry (canary, kind, value, table_name, primary_key, sim_day)"
            " VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (r["canary"], r["kind"], r["value"],
             r["table_name"], r["primary_key"], r["sim_day"]),
        )
