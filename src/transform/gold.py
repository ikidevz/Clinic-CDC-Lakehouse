from __future__ import annotations

from datetime import date, timedelta
from string import Template
from typing import Any

from ..aws import client
from ..db import olap
from ..lake import Lake
from ..ledger import record_dq
from ..log import get_logger
from ..runner import Ctx
from ..schemas import GOLD, SILVER, arrow_schema
from ..settings import ROOT

import pyarrow as pa
import duckdb

ORDER = [
    "dim_date",
    "dim_branch",
    "dim_provider",
    "dim_patient",
    "fct_appointment",
    "fct_encounter",
    "fct_prescription",
    "fct_lab_result",
    "agg_branch_daily",
    "agg_diagnosis_monthly",
    "agg_lab_turnaround_weekly",
]
log = get_logger(__name__)
WM_KEY = "gold#silver"


def _scalar(row: tuple[Any, ...] | None) -> Any:
    if row is None:
        raise LookupError("expected one row")
    return row[0]


def _arrow(con: duckdb.DuckDBPyConnection, sql: str) -> pa.Table:
    return con.sql(sql).to_arrow_table()


class GoldBuilder:
    def __init__(self, ctx: Ctx, full: bool = False):
        self.ctx, self.s = ctx, ctx.s
        self.lake = Lake(self.s)
        self.silver_bucket, self.gold_bucket = self.s.names.bucket(
            "silver"), self.s.names.bucket("gold")
        self.con = duckdb.connect()
        self.today: date = ctx.sim_date
        self.ws: date = self.today - timedelta(days=self.s.lookback_days)
        self.full = full
        self.prev_hwm = -1

    # -------------------------------------------------------------------------------- inputs
    def load_silver(self) -> None:
        for name, spec in SILVER.items():
            t = self.lake.read_table(
                self.silver_bucket, f"{spec.schema_key}/{name}/")
            t = t.select(
                [c for c in spec.colnames if c in t.column_names]) if t is not None else None
            t = arrow_schema(spec).empty_table(
            ) if t is None or t.num_rows == 0 else t.cast(arrow_schema(spec))
            self.con.register(f"silver_{name}", t)

    def stored(self, name: str) -> pa.Table | None:
        spec = GOLD[name]
        t = self.lake.read_table(
            self.gold_bucket, f"{spec.schema_key}/{name}/")
        return t.cast(arrow_schema(spec)) if t is not None else None

    def _run(self, name: str) -> pa.Table:
        sql = Template((ROOT / "sql" / "gold" / f"{name}.sql").read_text()).safe_substitute(
            slots=self.s.slots_per_provider_day
        )
        return _arrow(self.con, sql)

    # -------------------------------------------------------------------------------- build
    def build(self) -> dict[str, Any]:
        self.load_silver()
        wm = self.ctx.ledger.get_wm(WM_KEY)
        self.prev_hwm = - \
            1 if (self.full or wm is None) else wm["last_change_id"]
        self.full = self.full or wm is None
        out: dict[str, pa.Table] = {}
        for name in ORDER:
            spec = GOLD[name]
            new = self._run(name)
            if not self.full and spec.partition and name in ("fct_appointment", "fct_encounter"):
                old = self.stored(name)
                cut = self.ws if spec.partition_unit == "value" else date(
                    self.ws.year, self.ws.month, 1)
                if old is not None and old.num_rows:
                    self.con.register(f"{name}_old", old)
                    self.con.register(f"{name}_new", new)
                    col = spec.partition
                    self.con.execute(
                        f"CREATE OR REPLACE TABLE {name} AS SELECT * FROM {name}_old WHERE {col} < DATE '{cut}' "
                        f"UNION ALL SELECT * FROM {name}_new WHERE {col} >= DATE '{cut}'"
                    )
                    new = _arrow(
                        self.con, f"SELECT * FROM {name}").cast(arrow_schema(spec))
                    self.con.unregister(f"{name}_old")
                    self.con.unregister(f"{name}_new")
            self.con.register(f"{name}__t", new.cast(arrow_schema(spec)))
            self.con.execute(
                f"CREATE OR REPLACE TABLE {name} AS SELECT * FROM {name}__t")
            self.con.unregister(f"{name}__t")
            out[name] = _arrow(self.con, f"SELECT * FROM {name} ORDER BY {', '.join(spec.key)}").cast(
                arrow_schema(spec)
            )
        warn = self.late_outside_window()
        counts = self.write(out)
        hi = int(
            _scalar(
                self.con.execute(
                    "SELECT coalesce(max(_cdc_change_id), 0) FROM (SELECT _cdc_change_id FROM silver_appointment "
                    "UNION ALL SELECT _cdc_change_id FROM silver_encounter)"
                ).fetchone()
            )
        )
        self.ctx.ledger.wm.put_item(
            Item={"source_table": WM_KEY, "last_change_id": hi, "updated_at": str(self.today)})
        counts["_late_outside_window"] = warn
        return counts

    def late_outside_window(self) -> int:
        """G-W01: silver rows changed since the last gold run whose business date is older than the restatement window."""
        if self.full:
            return 0
        q = (
            f"SELECT count(*) FROM silver_appointment WHERE _cdc_change_id > {self.prev_hwm} AND scheduled_date < DATE '{self.ws}' "
            f"AND NOT _is_deleted"
        )
        n = int(_scalar(self.con.execute(q).fetchone()))
        if n:
            record_dq(
                [
                    {
                        "check_id": "G-W01",
                        "layer": "gold",
                        "table": "fct_appointment",
                        "severity": "warn",
                        "status": "warn",
                        "observed": f"{n} changed rows older than {self.ws}",
                        "threshold": "0 (not restated; reported)",
                    }
                ],
                self.ctx.run_id,
                self.ctx.sim_day,
                self.s,
            )
        return n

    # -------------------------------------------------------------------------------- output
    def _partition_values(self, t: pa.Table, col: str) -> set:
        return set(t.column(col).to_pylist())

    def write(self, out: dict[str, pa.Table]) -> dict[str, Any]:
        counts: dict[str, Any] = {}
        n = self.s.names
        with olap(self.s) as c:
            for name in ORDER:
                spec, t = GOLD[name], out[name]
                schema = n.gold_db(spec.schema_key)
                base = f"{spec.schema_key}/{name}/"
                part = spec.partition
                if part:
                    cut = self.ws if spec.partition_unit == "value" else date(
                        self.ws.year, self.ws.month, 1)
                    rewrite = (
                        t
                        if self.full
                        else t.filter(pa.compute.greater_equal(t.column(part), pa.scalar(cut, pa.date32())))
                    )
                    vals = self._partition_values(rewrite, part)
                    existing = self.lake.list_keys(self.gold_bucket, base)
                    for k in existing:  # drop partitions in the window that are now empty
                        v = k.split(f"{part}=")[1].split(
                            "/")[0] if f"{part}=" in k else None
                        if v and (self.full or date.fromisoformat(v) >= cut) and date.fromisoformat(v) not in vals:
                            self.lake.delete_keys(self.gold_bucket, [k])
                    for v in vals:
                        sub = rewrite.filter(pa.compute.equal(
                            rewrite.column(part), pa.scalar(v, pa.date32())))
                        self.lake.put_parquet(
                            self.gold_bucket, f"{base}{part}={v}/part-0000.parquet", sub)
                    if self.full:
                        c.execute(f"DELETE FROM {schema}.{name}")
                    else:
                        c.execute(
                            f"DELETE FROM {schema}.{name} WHERE {part} >= %s", (cut,))
                    load = rewrite
                else:
                    self.lake.delete_prefix(self.gold_bucket, base)
                    if t.num_rows:
                        self.lake.put_parquet(
                            self.gold_bucket, f"{base}part-0000.parquet", t)
                    c.execute(f"DELETE FROM {schema}.{name}")
                    load = t
                cols = spec.colnames
                rows = load.select(cols).to_pylist()
                if rows:
                    with c.cursor() as cur, cur.copy(f"COPY {schema}.{name} ({', '.join(cols)}) FROM STDIN") as cp:
                        for r in rows:
                            cp.write_row([r[k] for k in cols])
                counts[name] = t.num_rows
                self.ctx.lineage(
                    f"{schema}.{name}",
                    [f"{self.s.names.silver_db(d)}.*" for d in (
                        "scheduling", "clinical", "patient")],
                    t.num_rows,
                )
            c.commit()
        if self.s.serving_engine == "athena":
            self.register_partitions(out)
        return counts

    def register_partitions(self, out: dict[str, pa.Table]) -> None:
        """Best effort: tell the Glue catalog about new Hive-style partitions so Athena can read them."""
        glue = client("glue", self.s)
        for name, spec in GOLD.items():
            if not spec.partition:
                continue
            db = self.s.names.gold_db(spec.schema_key)
            try:
                tbl = glue.get_table(DatabaseName=db, Name=name)["Table"]
                sd = tbl["StorageDescriptor"]
                vals = sorted(str(v) for v in self._partition_values(
                    out[name], spec.partition))
                parts = [
                    {
                        "Values": [v],
                        "StorageDescriptor": {**sd, "Location": f"{sd['Location'].rstrip('/')}/{spec.partition}={v}/"},
                    }
                    for v in vals
                ]
                for i in range(0, len(parts), 100):
                    glue.batch_create_partition(
                        DatabaseName=db, TableName=name, PartitionInputList=parts[i: i + 100])
            except Exception as e:
                log.warning(
                    "could not register partitions for %s.%s: %s", db, name, e)
