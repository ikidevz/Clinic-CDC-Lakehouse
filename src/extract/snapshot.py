from __future__ import annotations

from datetime import date, datetime, time

from ..db import Conn, olap, oltp, req
from ..errors import DataContractError
from ..lake import Lake, checksum_events
from ..ledger import Ledger, now_utc
from ..schemas import SOURCE_ORDER, SOURCE_PK
from ..settings import Settings

SOURCE_SYSTEM = "clinic_ops"


def bronze_key(table: str, ingest_date: date, file_name: str, source: str = SOURCE_SYSTEM) -> str:
    return f"{source}/{table}/ingest_date={ingest_date.isoformat()}/{file_name}"


def register_file(
    c: Conn,
    s: Settings,
    key: str,
    table: str,
    batch_id: str,
    day: int,
    rows: list[dict],
    snapshot: bool,
    source: str = SOURCE_SYSTEM,
) -> None:
    c.execute(
        f"INSERT INTO {s.names.ops_db}.bronze_files (file_key, bucket, source_system, source_table, batch_id, batch_day, rows,"
        " checksum, is_snapshot, landed_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
        (
            key,
            s.names.bucket("bronze"),
            source,
            table,
            batch_id,
            day,
            len(rows),
            checksum_events(rows),
            snapshot,
            now_utc(),
        ),
    )


def extract_snapshot(s: Settings, ledger: Ledger, batch_id: str) -> dict[str, int]:
    lake, bucket = Lake(s), s.names.bucket("bronze")
    with olap(s) as oc:
        done = req(
            oc.execute(
                f"SELECT count(*) AS n FROM {s.names.ops_db}.bronze_files WHERE is_snapshot AND source_system=%s",
                (SOURCE_SYSTEM,),
            ).fetchone()
        )["n"]
        if done:
            return {}
    when = datetime.combine(s.sim_date(0), time(23, 59))
    counts: dict[str, int] = {}
    with oltp(s) as c, olap(s) as oc:
        for t in SOURCE_ORDER:
            pk = SOURCE_PK[t]
            last, chunk, total = None, 0, 0
            while True:
                q = f"SELECT to_jsonb(t) AS j FROM clinic_ops.{t} t WHERE (%s::bigint IS NULL OR {pk} > %s) ORDER BY {pk} LIMIT %s"
                rows = c.execute(
                    q, (last, last, s.extractor_batch_max_rows)).fetchall()
                if not rows:
                    break
                chunk += 1
                key = bronze_key(t, s.sim_date(
                    0), f"{batch_id}.c{chunk:02d}.ndjson")
                events = [
                    {
                        "change_id": 0,
                        "op": "S",
                        "source_table": t,
                        "primary_key": str(r["j"][pk]),
                        "before_image": None,
                        "after_image": r["j"],
                        "changed_at": when.isoformat(),
                        "extracted_at": when.isoformat(),
                        "batch_id": batch_id,
                        "source_file": key,
                    }
                    for r in rows
                ]
                lake.put_ndjson(bucket, key, events)
                register_file(oc, s, key, t, batch_id, 0, events, True)
                last = rows[-1]["j"][pk]
                total += len(rows)
            counts[t] = total
            ledger.put_wm(f"extract#{t}", 0, None, deferred_ids=[])
        oc.commit()
        src = {t: req(c.execute(
            f"SELECT count(*) AS n FROM clinic_ops.{t}").fetchone())["n"] for t in SOURCE_ORDER}
    bad = {t: (counts[t], src[t]) for t in SOURCE_ORDER if counts[t] != src[t]}
    if bad:
        raise DataContractError(
            f"B-01 failed: snapshot counts differ from the source: {bad}")
    return counts
