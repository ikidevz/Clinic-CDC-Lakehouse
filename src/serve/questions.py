from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from ..aws import client
from ..db import olap
from ..lake import Lake
from ..schemas import SILVER, arrow_schema
from ..settings import Settings

import time
import duckdb


class Engine:
    def __init__(self, s: Settings):
        self.s = s

    def query(self, sql: str) -> list[tuple]:
        if self.s.serving_engine == "postgres":
            with olap(self.s) as c:
                return [tuple(r.values()) for r in c.execute(sql).fetchall()]
        athena = client("athena", self.s)
        out = f"s3://{self.s.names.bucket('sandbox')}/athena-results/"
        qid = athena.start_query_execution(QueryString=sql, ResultConfiguration={"OutputLocation": out})[
            "QueryExecutionId"
        ]
        for _ in range(120):
            st = athena.get_query_execution(QueryExecutionId=qid)[
                "QueryExecution"]["Status"]
            if st["State"] in ("SUCCEEDED", "FAILED", "CANCELLED"):
                break
            time.sleep(1)
        if st["State"] != "SUCCEEDED":
            raise RuntimeError(
                f"Athena query failed: {st.get('StateChangeReason', st['State'])}")
        rows = athena.get_query_results(QueryExecutionId=qid)[
            "ResultSet"]["Rows"][1:]
        return [tuple(d.get("VarCharValue") for d in r["Data"]) for r in rows]


def silver_con(s: Settings) -> duckdb.DuckDBPyConnection:
    lake, con = Lake(s), duckdb.connect()
    for name, spec in SILVER.items():
        t = lake.read_table(s.names.bucket("silver"),
                            f"{spec.schema_key}/{name}/")
        t = (
            arrow_schema(spec).empty_table()
            if t is None or t.num_rows == 0
            else t.select([c for c in spec.colnames if c in t.column_names]).cast(arrow_schema(spec))
        )
        con.register(f"silver_{name}", t)
    return con


@dataclass
class Question:
    name: str
    serve_sql: str
    expected_sql: str
    compare: Callable[[list[tuple], list[tuple]], tuple[bool, str]]


def _f(x: Any) -> float | None:
    return None if x is None else float(x)


def same_rows(tol: float = 0.0001) -> Callable[[list[tuple], list[tuple]], tuple[bool, str]]:
    def cmp(got: list[tuple], exp: list[tuple]) -> tuple[bool, str]:
        g = sorted(got, key=lambda r: tuple(str(x) for x in r[:1]))
        e = sorted(exp, key=lambda r: tuple(str(x) for x in r[:1]))
        if len(g) != len(e):
            return False, f"{len(g)} rows vs expected {len(e)}"
        for a, b in zip(g, e):
            for x, y in zip(a, b):
                try:
                    if (x is None) != (y is None) or (x is not None and abs(float(x) - float(y)) > tol):
                        return False, f"{a} vs expected {b}"
                except (TypeError, ValueError):
                    if str(x) != str(y):
                        return False, f"{a} vs expected {b}"
        return True, f"{len(g)} row(s) equal"

    return cmp


def build_questions(s: Settings, T: date) -> list[Question]:
    n = s.names
    ops, clin, sem = n.gold_db("operations"), n.gold_db(
        "clinical"), n.semantic_db("operations")
    y, d0 = T - timedelta(days=1), T - timedelta(days=6)
    m = date(T.year, T.month, 1)
    last_month = date(
        m.year - 1, 12, 1) if m.month == 1 else date(m.year, m.month - 1, 1)
    yk = int(y.strftime("%Y%m%d"))
    return [
        Question(
            "busiest branch by completed visits, last 7 days",
            f"SELECT b.branch_name, SUM(a.appointments_completed) FROM {ops}.agg_branch_daily a JOIN {ops}.dim_branch b "
            f"ON a.branch_key = b.branch_key WHERE a.date BETWEEN DATE '{d0}' AND DATE '{T}' GROUP BY b.branch_name "
            "ORDER BY 2 DESC, 1 LIMIT 1",
            f"SELECT b.branch_name, COUNT(*) FROM silver_appointment a JOIN silver_encounter e USING (appointment_id) "
            f"JOIN silver_branch b ON a.branch_id = b.branch_id WHERE NOT a._is_deleted AND NOT e._is_deleted AND "
            f"a.scheduled_date BETWEEN DATE '{d0}' AND DATE '{T}' GROUP BY b.branch_name ORDER BY 2 DESC, 1 LIMIT 1",
            same_rows(0),
        ),
        Question(
            "no-show rate by branch, yesterday",
            f"SELECT b.branch_name, CAST(a.no_shows AS DECIMAL(18,6)) / NULLIF(a.appointments_completed + a.no_shows, 0) "
            f"FROM {ops}.agg_branch_daily a JOIN {ops}.dim_branch b ON a.branch_key = b.branch_key WHERE a.date = DATE '{y}' "
            "AND a.appointments_completed + a.no_shows > 0",
            f"SELECT b.branch_name, CAST(COUNT(*) FILTER (WHERE e.encounter_id IS NULL AND a.status = 'no_show') AS DECIMAL(18,6)) "
            f"/ COUNT(*) FILTER (WHERE e.encounter_id IS NOT NULL OR a.status = 'no_show') FROM silver_appointment a "
            f"LEFT JOIN (SELECT * FROM silver_encounter WHERE NOT _is_deleted) e USING (appointment_id) JOIN silver_branch b "
            f"ON a.branch_id = b.branch_id WHERE NOT a._is_deleted AND a.scheduled_date = DATE '{y}' GROUP BY b.branch_name "
            "HAVING COUNT(*) FILTER (WHERE e.encounter_id IS NOT NULL OR a.status = 'no_show') > 0",
            same_rows(),
        ),
        Question(
            "overall average wait (minutes)",
            f"SELECT ROUND(AVG(wait_minutes), 2) FROM {ops}.fct_appointment WHERE outcome = 'completed'",
            "SELECT ROUND(AVG(date_diff('minute', a.checked_in_at, e.started_at)), 2) FROM silver_appointment a JOIN silver_encounter e "
            "USING (appointment_id) WHERE NOT a._is_deleted AND NOT e._is_deleted AND a.checked_in_at IS NOT NULL",
            same_rows(0.011),
        ),
        Question(
            "top five diagnosis chapters last month",
            f"SELECT diagnosis_chapter, SUM(encounter_count) FROM {clin}.agg_diagnosis_monthly WHERE month_start_date = DATE '{last_month}' "
            "GROUP BY diagnosis_chapter ORDER BY 2 DESC, 1 LIMIT 5",
            f"SELECT diagnosis_chapter, COUNT(*) FROM silver_encounter WHERE NOT _is_deleted AND diagnosis_code IS NOT NULL AND "
            f"started_date >= DATE '{last_month}' AND started_date < DATE '{m}' GROUP BY diagnosis_chapter ORDER BY 2 DESC, 1 LIMIT 5",
            same_rows(0),
        ),
        Question(
            "slowest lab test type (hours)",
            f"SELECT lab_test_type, ROUND(AVG(turnaround_hours), 2) FROM {clin}.fct_lab_result GROUP BY lab_test_type ORDER BY 2 DESC, 1 LIMIT 1",
            "SELECT o.lab_test_type, ROUND(AVG(date_diff('second', o.ordered_at, r.resulted_at) / 3600.0), 2) FROM silver_lab_result r "
            "JOIN silver_lab_order o USING (lab_order_id) WHERE NOT r._is_deleted AND NOT o._is_deleted GROUP BY o.lab_test_type "
            "ORDER BY 2 DESC, 1 LIMIT 1",
            same_rows(0.011),
        ),
        Question(
            "number of current patients (people, not registrations)",
            f"SELECT COUNT(DISTINCT person_key) FROM {ops}.dim_patient WHERE is_current",
            "SELECT COUNT(DISTINCT person_key) FROM silver_patient WHERE NOT _is_deleted",
            same_rows(0),
        ),
        Question(
            "appointments still open",
            f"SELECT COUNT(*) FROM {ops}.fct_appointment WHERE outcome = 'open'",
            "SELECT COUNT(*) FROM silver_appointment a WHERE NOT a._is_deleted AND a.status <> 'no_show' AND NOT EXISTS "
            "(SELECT 1 FROM silver_encounter e WHERE e.appointment_id = a.appointment_id AND NOT e._is_deleted)",
            same_rows(0),
        ),
        Question(
            "semantic view v_no_show_rate versus gold, yesterday",
            f"SELECT ROUND(AVG(no_show_rate), 6) FROM {sem}.v_no_show_rate WHERE date_key = {yk}",
            f"SELECT ROUND(AVG(CAST(no_shows AS DECIMAL(18,6)) / NULLIF(appointments_completed + no_shows, 0)), 6) "
            f"FROM {ops}.agg_branch_daily WHERE date_key = {yk}",
            same_rows(),
        ),
    ]


def run(s: Settings, T: date) -> list[tuple[str, bool, str]]:
    eng, con = Engine(s), silver_con(s)
    out = []
    for q in build_questions(s, T):
        got = eng.query(q.serve_sql)
        if "silver_" in q.expected_sql:
            exp = [tuple(r) for r in con.execute(q.expected_sql).fetchall()]
        else:  # question 8: the expected value is read from gold itself, through the same engine
            exp = eng.query(q.expected_sql)
        ok, detail = q.compare(got, exp)
        out.append((q.name, ok, detail))
    return out
