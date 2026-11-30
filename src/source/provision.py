from __future__ import annotations
from ..db import oltp, read_sql, req
from ..errors import DataContractError
from ..generate.integrity import build_initial
from ..schemas import SOURCE_COLUMNS, SOURCE_ORDER, SOURCE_PK
from ..settings import Settings
from .qa import write_canaries, write_ledger


def provision_source(s: Settings) -> dict[str, int]:
    data = build_initial(s)
    tables = data["tables"]
    sc = s.scale
    with oltp(s) as c:
        c.execute(read_sql("sql/oltp/01_schema.sql"))
        c.execute(read_sql("sql/oltp/02_cdc.sql"))
        for t in SOURCE_ORDER:
            c.execute(f"ALTER TABLE clinic_ops.{t} DISABLE TRIGGER USER")
        for t in SOURCE_ORDER:
            cols = SOURCE_COLUMNS[t]
            with c.cursor() as cur, cur.copy(f"COPY clinic_ops.{t} ({', '.join(cols)}) FROM STDIN") as cp:
                for row in tables[t]:
                    cp.write_row([row.get(k) for k in cols])
            c.execute(
                f"SELECT setval(pg_get_serial_sequence('clinic_ops.{t}','{SOURCE_PK[t]}'), "
                f"GREATEST((SELECT COALESCE(max({SOURCE_PK[t]}),0) FROM clinic_ops.{t}),1))"
            )
        counts = {t: req(c.execute(
            f"SELECT count(*) AS n FROM clinic_ops.{t}").fetchone())["n"] for t in SOURCE_ORDER}
        expect = {
            "branches": sc.branches,
            "providers": sc.providers,
            "patients": sc.patients,
            "appointments": sc.appointments,
        }
        bad = {k: (counts[k], v) for k, v in expect.items() if counts[k] != v}
        if bad:
            raise DataContractError(
                f"row counts differ from the {s.scale_profile} volume table: {bad}")
        c.execute("TRUNCATE cdc.change_log RESTART IDENTITY")
        for t in SOURCE_ORDER:
            c.execute(f"ALTER TABLE clinic_ops.{t} ENABLE TRIGGER USER")
        write_ledger(c, data["ledger"])
        write_canaries(c, data["canaries"])
        c.commit()
    return counts
