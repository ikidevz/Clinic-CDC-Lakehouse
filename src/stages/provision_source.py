"""Script 01: recreate the source schemas (clinic_ops, cdc, qa) in the OLTP PostgreSQL, load the initial data with triggers disabled, create the OLAP schemas (ops, gold, semantic) in the OLAP PostgreSQL."""

from __future__ import annotations

from ..bootstrap import ensure_olap
from ..runner import Ctx
from ..source.provision import provision_source


def main(ctx: Ctx) -> str:
    later = [r for r in ctx.ledger.all_runs() if r["script"] !=
             "01_provision_source.py" and r["status"] == "succeeded"]
    if later:
        print(
            "WARNING: the pipeline has already run. Re-provisioning restarts change ids; run reset_everything.py first "
            "so the lake, the warehouse and the run ledger start clean."
        )
    counts = provision_source(ctx.s)
    ensure_olap(ctx.s)
    ctx.counts.update(counts)
    ctx.lineage(f"{ctx.s.names.ops_db}.table_registry", [
                "config/registry/table_registry.toml"], 0)
    return (
        f"Source ready ({ctx.s.scale_profile} profile): {counts['patients']:,} patients, {counts['appointments']:,} appointments, "
        f"{counts['encounters']:,} encounters, {counts['prescriptions']:,} prescriptions, {counts['lab_orders']:,} lab orders, "
        f"{counts['lab_results']:,} lab results."
    )
