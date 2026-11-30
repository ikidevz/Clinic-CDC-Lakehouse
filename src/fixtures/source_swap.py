from __future__ import annotations

from ..bootstrap import bootstrap_aws, ensure_olap
from ..db import olap
from ..lake import Lake
from ..ledger import Ledger, now_utc
from ..runner import Ctx
from ..schemas import GOLD, SILVER
from ..settings import Settings
from ..transform.gold import GoldBuilder
from ..transform.silver import SilverBuilder
from ..transform.sources import canonical_to_dms

import pandas as pd

DMS = "clinic_ops_dms"


def deliver_and_build(main: Settings, alt: Settings, last_day: int) -> None:
    bootstrap_aws(alt)
    ensure_olap(alt)
    lake_m, lake_a = Lake(main), Lake(alt)
    ledger = Ledger(alt)
    with olap(main) as c:
        files = c.execute(
            f"SELECT * FROM {main.names.ops_db}.bronze_files WHERE source_system='clinic_ops' ORDER BY batch_day, file_key"
        ).fetchall()
    with olap(alt) as c:
        for f in files:
            events = lake_m.get_ndjson(f["bucket"], f["file_key"])
            dms = [canonical_to_dms(e) for e in events]
            key = DMS + f["file_key"][len("clinic_ops"):]
            lake_a.put_ndjson(alt.names.bucket("bronze"), key, dms)
            c.execute(
                f"INSERT INTO {alt.names.ops_db}.bronze_files (file_key, bucket, source_system, source_table, batch_id, batch_day, rows,"
                " checksum, is_snapshot, landed_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                (
                    key,
                    alt.names.bucket("bronze"),
                    DMS,
                    f["source_table"],
                    f["batch_id"],
                    f["batch_day"],
                    f["rows"],
                    f["checksum"],
                    f["is_snapshot"],
                    now_utc(),
                ),
            )
        c.commit()
    for d in range(0, last_day + 1):
        ctx = Ctx(alt, "05_build_silver.py",
                  f"drill-{d}", d, alt.batch_id(d, 1), ledger)
        SilverBuilder(ctx, source=DMS).build()
        if d >= 1:
            GoldBuilder(Ctx(alt, "07_build_gold.py",
                        f"drill-g{d}", d, alt.batch_id(d, 1), ledger)).build()


def _norm(df: pd.DataFrame, key: list[str]) -> pd.DataFrame:
    drop = [c for c in df.columns if c in ("_batch_id",)]
    df = df.drop(columns=drop)
    return df.sort_values(key).reset_index(drop=True).astype(object).where(df.notna(), None)


def compare(main: Settings, alt: Settings) -> dict[str, str]:
    """Returns {table: difference} (empty when identical) for every silver and gold table."""
    out: dict[str, str] = {}
    lm, la = Lake(main), Lake(alt)
    for layer, specs in (("silver", SILVER), ("gold", GOLD)):
        for name, sp in specs.items():
            a = lm.read_table(main.names.bucket(layer),
                              f"{sp.schema_key}/{name}/")
            b = la.read_table(alt.names.bucket(layer),
                              f"{sp.schema_key}/{name}/")
            if a is None or b is None:
                if a is not b:
                    out[name] = "present in one environment only"
                continue
            da, db = _norm(a.to_pandas(), list(sp.key)), _norm(
                b.to_pandas(), list(sp.key))
            cols = [
                c for c in sp.colnames if c in da.columns and c in db.columns and c != "_batch_id"]
            if len(da) != len(db):
                out[name] = f"row counts differ: {len(da)} vs {len(db)}"
            elif not da[cols].equals(db[cols]):
                diff = (da[cols].astype(str) != db[cols].astype(str)).any()
                out[name] = f"values differ in {list(diff[diff].index)}"
    return out
