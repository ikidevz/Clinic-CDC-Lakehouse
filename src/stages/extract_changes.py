"""Script 04: extract new change-log rows into bronze files, apply extractor-side defects, move the watermark, run B-01..B-04."""

from __future__ import annotations

from ..extract.changes import extract_changes
from ..quality.checks import bronze_checks, finish
from ..runner import Ctx, SkipStage


def main(ctx: Ctx) -> str:
    if ctx.sim_day < 1:
        raise SkipStage("No simulated day yet: run 03_simulate_day.py first.")
    r = extract_changes(ctx.s, ctx.ledger, ctx.sim_day, ctx.batch_id)
    for t, n in r["by_table"].items():
        ctx.lineage(f"{ctx.s.names.bronze_db()}.{t}",
                    [f"cdc.change_log:{t}"], n)
    finish(ctx, bronze_checks(ctx, r), "Bronze checks")
    ctx.counts.update({k: r[k] for k in (
        "changes", "files", "watermark", "deferred_new", "released")})
    return f"Extracted {r['changes']:,} changes into {r['files']} files; watermark moved to {r['watermark']:,}."
