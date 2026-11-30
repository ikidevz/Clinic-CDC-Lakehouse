from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..quality.checks import certification_gaps, registry
from ..settings import ROOT, Settings, standard_cfg

import json
import re

MEDALLION_RE = r"^(?:(bronze|silver|gold|semantic|sandbox)_({env})_[a-z0-9_]+|ops_({env}))$"


@dataclass
class LintInput:
    s: Settings
    registry: list[dict[str, Any]]
    live: set[tuple[str, str]]
    access: dict[str, Any]
    lineage: list[dict[str, Any]]  # ops.lineage rows
    bronze_files: list[dict[str, Any]]  # ops.bronze_files rows
    current_day: int
    masking_columns: set[str]
    view_defs: dict[tuple[str, str], str]  # (schema, view) -> definition text
    adr_text: str = ""
    std: dict[str, Any] = field(default_factory=standard_cfg)


@dataclass
class RuleResult:
    rule: str
    violations: list[str]

    @property
    def status(self) -> str:
        return "pass" if not self.violations else "fail"


def _schema_of(r: dict, s: Settings) -> str:
    n = s.names
    return n.ops_db if r["layer"] == "ops" else n.db(r["layer"], r["scope"])


def m1(i: LintInput) -> RuleResult:
    v = []
    if i.s.bronze_retention_days < i.s.lookback_days:
        v.append("bronze retention is shorter than lookback_days")
    for r in i.registry:
        if r["layer"] == "bronze" and (r.get("retention_days") or 0) < i.s.lookback_days:
            v.append(
                f"bronze.{r['table']}: retention_days {r.get('retention_days')} < lookback_days {i.s.lookback_days}"
            )
    for f in i.bronze_files:
        age = i.current_day - f["batch_day"]
        if f["status"] == "processed" and age > i.s.bronze_retention_days:
            v.append(
                f"processed bronze file kept past retention: {f['file_key']}")
        if f["status"] == "landed" and age > i.s.unresolved_alert_days:
            v.append(
                f"unresolved bronze file older than {i.s.unresolved_alert_days} days: {f['file_key']}")
    return RuleResult("M1", v)


def m2(i: LintInput) -> RuleResult:
    declared = set(i.std["sources"]["declared"])
    v = []
    for schema, _ in sorted(i.live):
        m = re.match(rf"^bronze_{i.s.environment}_(.+)$", schema)
        if m and m.group(1) not in declared:
            v.append(
                f"bronze database {schema} is not a declared source system")
    return RuleResult("M2", sorted(set(v)))


def m3(i: LintInput) -> RuleResult:
    src = i.std["sources"]["declared"]
    v = []
    for schema, table in sorted(i.live):
        if schema.startswith(("silver_", "gold_", "semantic_")) and any(x in schema or x in table for x in src):
            v.append(f"{schema}.{table} carries a source-system name")
    for row in i.lineage:
        if row["output_table"].startswith("gold_") and any(str(x).startswith("bronze_") for x in row["input_tables"]):
            v.append(f"{row['output_table']} reads bronze (lineage)")
    return RuleResult("M3", sorted(set(v)))


def m4(i: LintInput) -> RuleResult:
    v = []
    for r in i.registry:
        if r["layer"] == "silver":
            if r["kind"] not in ("entity", "history", "reference", "reject"):
                v.append(f"silver.{r['table']} has kind {r['kind']}")
            if r["table"].startswith(("agg_", "fct_", "dim_")):
                v.append(f"silver.{r['table']} looks like a gold object")
    for schema, table in i.live:
        if schema.startswith("silver_") and table.startswith(("agg_", "fct_", "dim_")):
            v.append(
                f"{schema}.{table} is an aggregate/fact/dimension in silver")
    return RuleResult("M4", sorted(set(v)))


def m5(i: LintInput) -> RuleResult:
    v = []
    for r in i.registry:
        if r["layer"] == "gold":
            gaps = certification_gaps(r)
            if gaps:
                v.append(f"gold.{r['table']} not certified: {', '.join(gaps)}")
    return RuleResult("M5", v)


def m6(i: LintInput) -> RuleResult:
    roles = i.access["roles"]
    v = []
    for role in ("analyst", "business_user", "data_scientist"):
        if roles[role]["bronze"] != "none":
            v.append(f"{role} has {roles[role]['bronze']} on bronze")
    for role in ("analyst", "business_user"):
        if roles[role]["silver"] != "none":
            v.append(f"{role} has {roles[role]['silver']} on silver")
    return RuleResult("M6", v)


def m7(i: LintInput) -> RuleResult:
    pat = re.compile(MEDALLION_RE.format(env="|".join(i.std["environments"])))
    v = []
    for schema, _ in sorted(i.live):
        if not pat.match(schema):
            v.append(
                f"database name {schema} does not follow layer_environment_name")
    return RuleResult("M7", sorted(set(v)))


def m8(i: LintInput) -> RuleResult:
    from .catalog import registry_names

    v = []
    for r in i.registry:
        if not str(r.get("owner_role", "")).strip() or not str(r.get("steward", "")).strip():
            v.append(f"{r['layer']}.{r['table']} has no owner_role or steward")
    reg = registry_names(i.registry, i.s)
    for t in sorted(i.live - reg):
        v.append(f"catalog table {t[0]}.{t[1]} is missing from the registry")
    for t in sorted(reg - i.live):
        v.append(f"registry table {t[0]}.{t[1]} does not exist in the catalog")
    return RuleResult("M8", v)


def m9(i: LintInput) -> RuleResult:
    v = []
    for r in i.registry:
        if r.get("contains_pii"):
            cols = r.get("pii_columns", [])
            if not cols:
                v.append(
                    f"{r['layer']}.{r['table']} contains_pii but lists no pii_columns")
            for c in cols:
                if c not in i.masking_columns:
                    v.append(
                        f"PII column {r['table']}.{c} has no masking entry")
    produced = {row["output_table"] for row in i.lineage}
    for r in i.registry:
        if r["layer"] in ("silver", "gold") and f"{_schema_of(r, i.s)}.{r['table']}" not in produced and i.lineage:
            v.append(f"{_schema_of(r, i.s)}.{r['table']} has no lineage row")
        if r.get("contract_version", 1) > 1 and r["table"] not in i.adr_text:
            v.append(
                f"{r['table']} changed contract (v{r['contract_version']}) without an ADR reference")
    return RuleResult("M9", v)


def m10(i: LintInput) -> RuleResult:
    v = []
    cert = {(_schema_of(r, i.s), r["table"]): r.get(
        "certification") for r in i.registry if r["layer"] == "gold"}
    for (schema, view), text in i.view_defs.items():
        if not schema.startswith("semantic_"):
            continue
        refs = set(re.findall(
            r"\b((?:bronze|silver|gold|semantic|sandbox)_[a-z]+_[a-z0-9_]+)\.([a-z0-9_]+)", text))
        for sch, tbl in refs:
            if not sch.startswith("gold_"):
                v.append(
                    f"semantic view {schema}.{view} reads {sch}.{tbl} (not gold)")
            elif cert.get((sch, tbl)) != "certified":
                v.append(
                    f"semantic view {schema}.{view} reads uncertified {sch}.{tbl}")
        if not refs:
            v.append(
                f"semantic view {schema}.{view} has no traceable gold source")
    return RuleResult("M10", sorted(set(v)))


RULES = [m1, m2, m3, m4, m5, m6, m7, m8, m9, m10]


def run_rules(i: LintInput) -> list[RuleResult]:
    return [r(i) for r in RULES]


def gather(s: Settings, current_day: int) -> LintInput:
    import yaml

    from ..db import olap
    from .catalog import live_catalog

    n = s.names
    with olap(s) as c:
        lineage = c.execute(
            f"SELECT output_table, input_tables FROM {n.ops_db}.lineage").fetchall()
        files = c.execute(
            f"SELECT file_key, batch_day, status FROM {n.ops_db}.bronze_files").fetchall()
        views = c.execute(
            "SELECT schemaname, viewname, definition FROM pg_views WHERE schemaname LIKE %s",
            (f"semantic_{s.environment}_%",),
        ).fetchall()
    prof = yaml.safe_load(
        (ROOT / "config" / "masking_profile.yaml").read_text())
    adr = "\n".join(p.read_text()
                    for p in (ROOT / "docs" / "adr").glob("*.md"))
    return LintInput(
        s=s,
        registry=registry(),
        live=live_catalog(s),
        access=json.loads((ROOT / "config" / "access_model.json").read_text()),
        lineage=lineage,
        bronze_files=files,
        current_day=current_day,
        masking_columns=set(prof["columns"]),
        view_defs={(v["schemaname"], v["viewname"]): v["definition"]
                   for v in views},
        adr_text=adr,
    )
