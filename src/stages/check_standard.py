"""Script 11: run rules M1..M10 against the registry, the live catalog, declared policies, lineage and settings; write the lint report and regenerate docs/data-catalog.md."""

from __future__ import annotations

from ..db import olap
from ..ledger import now_utc
from ..runner import Ctx, GateFailure
from ..standard.catalog_page import write_catalog_page
from ..standard.rules import gather, run_rules


def main(ctx: Ctx) -> str:
    n = ctx.s.names
    inp = gather(ctx.s, ctx.sim_day)
    with olap(ctx.s) as c:  # load the registry into ops (the file in version control stays the source of truth)
        c.execute(f"DELETE FROM {n.ops_db}.table_registry")
        for r in inp.registry:
            schema = n.ops_db if r["layer"] == "ops" else n.db(
                r["layer"], r["scope"])
            c.execute(
                f"INSERT INTO {n.ops_db}.table_registry VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    r["layer"],
                    schema,
                    r["table"],
                    r["kind"],
                    r["owner_role"],
                    r["steward"],
                    r["grain"],
                    r["description"],
                    r["contains_pii"],
                    r["certification"],
                    r["caveats"],
                    r["freshness_sla_hours"],
                    ", ".join(r["consumers"]),
                    r.get("retention_days"),
                    r["contract_version"],
                ),
            )
        results = run_rules(inp)
        import json

        for rr in results:
            c.execute(
                f"INSERT INTO {n.ops_db}.standard_lint_results (run_id, rule_id, status, violation_count, details, checked_at) "
                "VALUES (%s,%s,%s,%s,%s,%s)",
                (ctx.run_id, rr.rule, rr.status, len(rr.violations),
                 json.dumps(rr.violations), now_utc()),
            )
        c.commit()
    page = write_catalog_page(inp, results)
    bad = [r for r in results if r.violations]
    ctx.counts.update(
        {"rules": len(results), "violations": sum(len(r.violations) for r in bad)})
    if bad:
        detail = "; ".join(
            f"{r.rule}: {v}" for r in bad for v in r.violations[:2])
        raise GateFailure(
            f"{len(results)} rules checked, {sum(len(r.violations) for r in bad)} violations. {detail}")
    return f"{len(results)} rules checked, 0 violations. Catalog page written ({page.name})."
