# Run ledger and watermarks in DynamoDB (control state), lineage and DQ results in the OLAP ops schema.

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from boto3.dynamodb.conditions import Attr

from .aws import resource
from .db import olap
from .settings import Settings, get_settings

import json
import uuid


def runs_table(env: str) -> str:
    return f"pipeline_runs_{env}"


def watermarks_table(env: str) -> str:
    return f"watermarks_{env}"


def now_utc() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _dec(o: Any) -> Any:
    if isinstance(o, float):
        return Decimal(str(o))
    if isinstance(o, dict):
        return {k: _dec(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_dec(v) for v in o]
    return o


def _undec(o: Any) -> Any:
    if isinstance(o, Decimal):
        return int(o) if o == o.to_integral_value() else float(o)
    if isinstance(o, dict):
        return {k: _undec(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_undec(v) for v in o]
    return o


class Ledger:
    def __init__(self, s: Settings | None = None):
        self.s = s or get_settings()
        ddb = resource("dynamodb", self.s)
        self.runs = ddb.Table(runs_table(self.s.environment))
        self.wm = ddb.Table(watermarks_table(self.s.environment))

    # ---- pipeline_runs ----
    def start(self, script: str, sim_day: int, batch_id: str) -> str:
        run_id = f"{script.split('.')[0]}-{uuid.uuid4().hex[:10]}"
        self.runs.put_item(
            Item={
                "run_id": run_id,
                "script": script,
                "sim_day": sim_day,
                "batch_id": batch_id,
                "started_at": now_utc().isoformat(),
                "status": "running",
                "counts": {},
                "message": "",
            }
        )
        return run_id

    def finish(self, run_id: str, status: str, counts: dict[str, Any], message: str) -> None:
        self.runs.update_item(
            Key={"run_id": run_id},
            UpdateExpression="SET #s=:s, finished_at=:f, #c=:c, message=:m",
            ExpressionAttributeNames={"#s": "status", "#c": "counts"},
            ExpressionAttributeValues={":s": status, ":f": now_utc(
            ).isoformat(), ":c": _dec(counts), ":m": message},
        )

    def all_runs(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        kw: dict[str, Any] = {}
        while True:
            r = self.runs.scan(**kw)
            items += r["Items"]
            if "LastEvaluatedKey" not in r:
                break
            kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]
        return [_undec(i) for i in items]

    def runs_of(self, script: str, status: str | None = None, day: int | None = None) -> list[dict[str, Any]]:
        out = [r for r in self.all_runs() if r["script"] == script]
        if status:
            out = [r for r in out if r["status"] == status]
        if day is not None:
            out = [r for r in out if r["sim_day"] == day]
        return sorted(out, key=lambda r: r["started_at"])

    def last_applied_day(self) -> int:
        days = [r["sim_day"]
                for r in self.runs_of("03_simulate_day.py", "succeeded")]
        return max(days) if days else 0

    # ---- watermarks (conditional writes: the watermark moves only after files are written) ----
    def get_wm(self, key: str) -> dict[str, Any] | None:
        item = self.wm.get_item(Key={"source_table": key}).get("Item")
        return _undec(item) if item else None

    def put_wm(self, key: str, last_change_id: int, expected_prev: int | None, **extra: Any) -> None:
        item = {"source_table": key, "last_change_id": last_change_id,
                "updated_at": now_utc().isoformat(), **extra}
        cond = Attr("source_table").not_exists() if expected_prev is None else Attr(
            "last_change_id").eq(expected_prev)
        self.wm.put_item(Item=_dec(item), ConditionExpression=cond)

    def clear_all(self) -> None:
        for tbl, key in ((self.runs, "run_id"), (self.wm, "source_table")):
            for it in tbl.scan(ProjectionExpression=key)["Items"]:
                tbl.delete_item(Key={key: it[key]})


def record_lineage(run_id: str, script: str, rows: list[tuple[str, list[str], int]], s: Settings | None = None) -> None:
    s = s or get_settings()
    if not rows:
        return
    with olap(s) as c:
        for out, inputs, n in rows:
            c.execute(
                f"INSERT INTO {s.names.ops_db}.lineage (run_id, script, output_table, input_tables, rows_out, finished_at)"
                " VALUES (%s,%s,%s,%s,%s,%s)",
                (run_id, script, out, json.dumps(inputs), n, now_utc()),
            )
        c.commit()


def record_dq(results: list[dict[str, Any]], run_id: str, sim_day: int, s: Settings | None = None) -> None:
    s = s or get_settings()
    if not results:
        return
    with olap(s) as c:
        for r in results:
            c.execute(
                f"INSERT INTO {s.names.ops_db}.dq_results (run_id, check_id, layer, table_name, severity, status, observed,"
                " threshold, checked_at, sim_day) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    run_id,
                    r["check_id"],
                    r["layer"],
                    r["table"],
                    r["severity"],
                    r["status"],
                    str(r.get("observed", "")),
                    str(r.get("threshold", "")),
                    now_utc(),
                    sim_day,
                ),
            )
        c.commit()
