from __future__ import annotations

from typing import Any

import pandas as pd
import pandera.pandas as pa

from ..db import olap, oltp, req
from ..generate import vocab
from ..lake import Lake
from ..ledger import record_dq
from ..runner import Ctx, GateFailure
from ..schemas import GOLD, SILVER, SILVER_PK, SOURCE_ORDER, SOURCE_TO_SILVER
from ..settings import ROOT, Settings
from ..transform.masking import Masker

import tomllib


def res(
    check_id: str, layer: str, table: str, severity: str, ok: bool, observed: Any, threshold: Any
) -> dict[str, Any]:
    return {
        "check_id": check_id,
        "layer": layer,
        "table": table,
        "severity": severity,
        "status": "pass" if ok else ("warn" if severity == "warn" else "fail"),
        "observed": observed,
        "threshold": threshold,
    }


def finish(ctx: Ctx, results: list[dict[str, Any]], label: str) -> str:
    record_dq(results, ctx.run_id, ctx.sim_day, ctx.s)
    failed = [r for r in results if r["status"] == "fail"]
    passed = sum(1 for r in results if r["status"] == "pass")
    warned = [r for r in results if r["status"] == "warn"]
    ctx.counts.update(
        {"passed": passed, "failed": len(failed), "warnings": len(warned)})
    if failed:
        detail = "; ".join(
            f"{r['check_id']} {r['table']}: {r['observed']} (needs {r['threshold']})" for r in failed)
        raise GateFailure(
            f"{label}: {passed} passed, {len(failed)} failed. {detail}")
    w = f" ({len(warned)} warning{'s' if len(warned) != 1 else ''})" if warned else ""
    return f"{label}: {passed} passed, 0 failed{w}."


# ------------------------------------------------------------------------------------------------ bronze
BRONZE_ENVELOPE = pa.DataFrameSchema(
    {
        "change_id": pa.Column(int, pa.Check.ge(0)),
        "op": pa.Column(str, pa.Check.isin(["S", "I", "U", "D"])),
        "source_table": pa.Column(str, pa.Check.isin(SOURCE_ORDER)),
        "primary_key": pa.Column(str),
        "changed_at": pa.Column(str),
        "extracted_at": pa.Column(str),
        "batch_id": pa.Column(str),
    },
    strict=False,
)


def bronze_checks(ctx: Ctx, result: dict[str, Any]) -> list[dict[str, Any]]:
    s, out = ctx.s, []
    envs = result["envelopes"]
    got: dict[str, set] = {t: set() for t in SOURCE_ORDER}
    for e in envs:
        got[e["source_table"]].add(e["change_id"])
    exp = result["expected_by_table"]
    bad = {t: (len(got[t]), exp[t])
           for t in SOURCE_ORDER if len(got[t]) != exp[t]}
    out.append(res("B-01", "bronze", "*", "block", not bad,
               f"mismatch {bad}" if bad else "all tables equal", "exact"))
    try:
        df = pd.DataFrame(
            [
                {
                    k: e[k]
                    for k in (
                        "change_id",
                        "op",
                        "source_table",
                        "primary_key",
                        "changed_at",
                        "extracted_at",
                        "batch_id",
                    )
                }
                for e in envs
            ]
        )
        if len(df):
            BRONZE_ENVELOPE.validate(df)
        ok, obs = True, f"{len(df)} events typed"
    except pa.errors.SchemaError as ex:
        ok, obs = False, str(ex)[:200]
    out.append(res("B-02", "bronze", "*", "block", ok, obs, "exact"))
    with olap(s) as c:
        dup = req(
            c.execute(
                f"SELECT count(*) AS n FROM (SELECT source_table, checksum FROM {s.names.ops_db}.bronze_files "
                "WHERE batch_id=%s AND NOT is_snapshot GROUP BY 1,2 HAVING count(*) > 1) x",
                (ctx.batch_id,),
            ).fetchone()
        )["n"]
        prev = req(
            c.execute(
                f"SELECT max(batch_day) AS d FROM {s.names.ops_db}.bronze_files WHERE batch_day < %s", (
                    ctx.sim_day,)
            ).fetchone()
        )["d"]
    out.append(res("B-03", "bronze", "*", "warn", dup == 0,
               f"{dup} duplicate file checksum(s)", "0"))
    gap = ctx.sim_day - (prev if prev is not None else ctx.sim_day)
    out.append(res("B-04", "bronze", "*", "warn", gap <= 1,
               f"{gap} simulated day(s) since last extract", "<= 1"))
    return out


# ------------------------------------------------------------------------------------------------ silver
def load_silver(s: Settings) -> dict[str, pd.DataFrame]:
    lake, b = Lake(s), s.names.bucket("silver")
    out = {}
    for name, spec in SILVER.items():
        t = lake.read_table(b, f"{spec.schema_key}/{name}/")
        out[name] = t.to_pandas() if t is not None else pd.DataFrame(
            columns=spec.colnames)
    return out


def registry() -> list[dict[str, Any]]:
    with open(ROOT / "config" / "registry" / "table_registry.toml", "rb") as f:
        return tomllib.load(f)["table"]


def _has(entry: dict[str, Any], *fields: str) -> bool:
    return all(str(entry.get(f, "")).strip() not in ("", "[]") for f in fields)


def bronze_max_ids(s: Settings, source: str = "clinic_ops") -> dict[tuple[str, str], int]:
    """Highest change_id per (source_table, pk) over every processed bronze file (for S-02)."""
    from ..transform.sources import normalize

    lake = Lake(s)
    with olap(s) as c:
        files = c.execute(
            f"SELECT bucket, file_key FROM {s.names.ops_db}.bronze_files WHERE status='processed' AND source_system=%s",
            (source,),
        ).fetchall()
    best: dict[tuple[str, str], int] = {}
    for f in files:
        for e in normalize(source, lake.get_ndjson(f["bucket"], f["file_key"]), f["file_key"]):
            k = (e["source_table"], str(e["primary_key"]))
            if int(e["change_id"]) > best.get(k, -1):
                best[k] = int(e["change_id"])
    return best


def silver_checks(ctx: Ctx) -> list[dict[str, Any]]:
    s, out = ctx.s, []
    frames = load_silver(s)

    # S-01
    dups = {}
    for name, spec in SILVER.items():
        df = frames[name]
        n = int(df.duplicated(list(spec.key)).sum()) if len(df) else 0
        if n:
            dups[name] = n
    out.append(
        res("S-01", "silver", "*", "block", not dups,
            f"duplicate keys {dups}" if dups else "all keys unique", "exact")
    )

    # S-02
    best = bronze_max_ids(s)
    with olap(s) as c:
        rej = {
            (r["source_table"], r["primary_key"], r["change_id"])
            for r in c.execute(
                f"SELECT source_table, primary_key, change_id FROM {s.names.ops_db}.silver_reject"
            ).fetchall()
        }
    stale = 0
    for src, name in SOURCE_TO_SILVER.items():
        df = frames[name]
        pk = SILVER_PK[name]
        for p, cid in zip(df[pk], df["_cdc_change_id"]):
            top = best.get((src, str(int(p))), -1)
            if int(cid) < top and (src, str(int(p)), top) not in rej:
                stale += 1
    out.append(res("S-02", "silver", "*", "block", stale == 0,
               f"{stale} rows behind their newest event", "0"))

    # S-03 (test environments only: reads the QA ledger)
    if s.environment in ("dev", "test"):
        with oltp(s) as oc, olap(s) as c:
            led = {
                (r["table_name"], r["primary_key"])
                for r in oc.execute(
                    "SELECT table_name, primary_key FROM qa.defect_ledger WHERE kind='irrecoverable'"
                ).fetchall()
            }
            perm = c.execute(
                f"SELECT source_table, primary_key FROM {s.names.ops_db}.silver_reject WHERE status='rejected'"
            ).fetchall()
        unexplained = [
            (r["source_table"], r["primary_key"]) for r in perm if (r["source_table"], r["primary_key"]) not in led
        ]
        out.append(
            res(
                "S-03",
                "silver",
                "*",
                "block",
                not unexplained,
                f"{len(unexplained)} unexplained rejects {unexplained[:3]}",
                "0",
            )
        )
    # S-04
    bad = 0
    a, p, pr, lo = frames["appointment"], frames["provider"], frames["prescription"], frames["lab_order"]
    bad += int(
        (~a.status.isin(vocab.APPT_STATUS)).sum()
        + (~p.status.isin(vocab.PROVIDER_STATUS)).sum()
        + (~pr.status.isin(vocab.RX_STATUS)).sum()
        + (~lo.status.isin(vocab.LAB_ORDER_STATUS)).sum()
        + (~frames["branch"].facility_type.isin(vocab.FACILITY_TYPES)).sum()
        + (~frames["patient"].sex.isin(vocab.SEX)).sum()
    )
    e = frames["encounter"]
    bad += int(((e.heart_rate_bpm < 30) | (e.heart_rate_bpm > 220)
               | (e.pain_level < 0) | (e.pain_level > 10)).sum())
    out.append(
        res(
            "S-04",
            "silver",
            "*",
            "block",
            bad == 0,
            f"{bad} silver rows outside accepted vocabularies",
            "0 (routed to rejects)",
        )
    )
    # S-05
    with olap(s) as c:
        old = c.execute(
            f"SELECT first_seen_batch FROM {s.names.ops_db}.silver_reject WHERE status='held'").fetchall()
    stuck = sum(1 for r in old if ctx.sim_day -
                int(r["first_seen_batch"][1:4]) > s.grace_days)
    out.append(res("S-05", "silver", "silver_reject", "block",
               stuck == 0, f"{stuck} held rows past grace_days", "0"))
    # S-06
    canaries: list[str] = []
    if s.environment in ("dev", "test"):
        with oltp(s) as oc:
            canaries = [r["canary"] for r in oc.execute(
                "SELECT canary FROM qa.canary_registry").fetchall()]
            canaries += [r["value"]
                         for r in oc.execute("SELECT value FROM qa.canary_registry").fetchall()]
    scope = {
        "patient": ["first_name", "last_name", "phone_masked", "email_hash", "national_id_hash"],
        "provider": ["full_name", "license_code_hash"],
        "encounter": ["clinical_note_masked"],
    }
    findings = Masker(s).verify(
        {k: frames[k][cols] for k, cols in scope.items()}, canaries)
    out.append(
        res(
            "S-06",
            "silver",
            "patient,provider,encounter",
            "block",
            not findings,
            f"{len(findings)} findings {findings[:2]}",
            "0 findings",
        )
    )
    # S-07
    reg = {(r["layer"], r["table"]): r for r in registry()}
    miss = [n for n in SILVER if not _has(
        reg.get(("silver", n), {}), "owner_role", "steward", "grain", "description")]
    out.append(
        res(
            "S-07",
            "silver",
            "*",
            "block",
            not miss,
            f"incomplete registry entries {miss}" if miss else "all complete",
            "exact",
        )
    )
    return out


# ------------------------------------------------------------------------------------------------ gold
def certification_gaps(entry: dict[str, Any]) -> list[str]:
    gaps = [f for f in ("owner_role", "steward", "grain",
                        "description", "how_to_use") if not _has(entry, f)]
    if entry.get("certification") != "certified":
        gaps.append("certification")
    if entry.get("contains_pii"):
        gaps.append("contains_pii")
    if not entry.get("consumers"):
        gaps.append("consumers")
    if not entry.get("freshness_sla_hours"):
        gaps.append("freshness_sla_hours")
    if str(entry.get("caveats", "")).strip():
        gaps.append("caveats")
    return gaps


def gold_checks(ctx: Ctx) -> list[dict[str, Any]]:
    s, out, n = ctx.s, [], ctx.s.names
    ops = n.gold_db("operations")
    silver = Lake(s)
    t = silver.read_table(n.bucket("silver"), "scheduling/appointment/")
    sa = t.to_pandas() if t is not None else pd.DataFrame({"_is_deleted": []})
    n_silver = int((~sa["_is_deleted"].astype(bool)).sum())
    with olap(s) as c:
        n_gold = req(
            c.execute(f"SELECT count(*) AS n FROM {ops}.fct_appointment").fetchone())["n"]
        out.append(
            res(
                "G-01",
                "gold",
                "fct_appointment",
                "block",
                n_gold == n_silver,
                f"gold {n_gold} vs silver {n_silver}",
                "exact",
            )
        )
        b = req(
            c.execute(
                f"SELECT (SELECT count(*) FROM {ops}.agg_branch_daily WHERE no_shows::numeric / NULLIF(appointments_completed + no_shows, 0) NOT BETWEEN 0 AND 1) "
                f"+ (SELECT count(*) FROM {ops}.fct_appointment WHERE wait_minutes IS NOT NULL AND wait_minutes NOT BETWEEN 0 AND 480) "
                f"+ (SELECT count(*) FROM {ops}.agg_branch_daily WHERE utilization_pct NOT BETWEEN 0 AND 100) AS n"
            ).fetchone()
        )["n"]
        out.append(
            res("G-02", "gold", "fct_appointment,agg_branch_daily",
                "block", b == 0, f"{b} values out of bounds", "0")
        )
        latest = req(
            c.execute(
                f"SELECT max(scheduled_date) AS d FROM {ops}.fct_appointment WHERE outcome <> 'open'").fetchone()
        )["d"]
        out.append(
            res(
                "G-03",
                "gold",
                "fct_appointment",
                "block",
                latest == ctx.sim_date,
                f"latest finished date {latest}",
                str(ctx.sim_date),
            )
        )
        ov = req(
            c.execute(
                f"SELECT count(*) AS n FROM {ops}.dim_patient a JOIN {ops}.dim_patient b ON a.patient_id=b.patient_id "
                "AND a.patient_key < b.patient_key AND a.valid_from < COALESCE(b.valid_to, 'infinity') "
                "AND b.valid_from < COALESCE(a.valid_to, 'infinity')"
            ).fetchone()
        )["n"]
        cur = req(
            c.execute(
                f"SELECT count(*) AS n FROM (SELECT patient_id FROM {ops}.dim_patient GROUP BY 1 HAVING "
                "count(*) FILTER (WHERE is_current) <> 1) x"
            ).fetchone()
        )["n"]
        out.append(
            res(
                "G-04",
                "gold",
                "dim_patient",
                "block",
                ov == 0 and cur == 0,
                f"{ov} overlaps, {cur} patients without exactly one current row",
                "0",
            )
        )
    reg = {(r["layer"], r["table"]): r for r in registry()}
    gaps = {name: certification_gaps(
        reg.get(("gold", name), {})) for name in GOLD}
    gaps = {k: v for k, v in gaps.items() if v}
    out.append(res("G-05", "gold", "*", "block", not gaps,
               f"gaps {gaps}" if gaps else "all certified", "exact"))
    out += metric_checks(ctx)
    return out


def metric_checks(ctx: Ctx) -> list[dict[str, Any]]:
    s = ctx.s
    with open(ROOT / "config" / "registry" / "metric_dictionary.toml", "rb") as f:
        metrics = tomllib.load(f)["metric"]
    from string import Template

    sv = s.names.sql_vars()
    bad, checked = [], 0
    with olap(s) as c:
        for m in metrics:
            samples = c.execute(
                Template(m["sample_sql"]).safe_substitute(sv)).fetchall()
            for smp in samples:
                prm = {**smp, "slots": s.slots_per_provider_day}
                got_view = c.execute(
                    Template(m["view_sql"]).safe_substitute(sv), prm).fetchone()
                got_fact = c.execute(
                    Template(m["fact_sql"]).safe_substitute(sv), prm).fetchone()
                va = next(iter(got_view.values())) if got_view else None
                fa = next(iter(got_fact.values())) if got_fact else None
                checked += 1
                same = (va is None and fa is None) or (
                    va is not None and fa is not None and abs(
                        float(va) - float(fa)) <= m["tolerance"]
                )
                if not same:
                    bad.append(f"{m['name']}{smp}: view {va} vs facts {fa}")
    return [
        res(
            "M-01",
            "semantic",
            "*",
            "block",
            not bad,
            f"{len(bad)} of {checked} samples differ {bad[:2]}" if bad else f"{checked} samples equal",
            "exact",
        )
    ]
