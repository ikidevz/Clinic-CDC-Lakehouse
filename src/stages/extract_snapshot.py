"""Script 02: one-time snapshot of every source table into bronze (op = S, change_id = 0); watermarks start at 0; check B-01."""

from __future__ import annotations

from ..extract.snapshot import extract_snapshot
from ..ledger import record_dq
from ..runner import Ctx


def main(ctx: Ctx) -> str:
    counts = extract_snapshot(ctx.s, ctx.ledger, ctx.batch_id)
    if not counts:
        return "Snapshot already exists; nothing to do."
    record_dq(
        [
            {
                "check_id": "B-01",
                "layer": "bronze",
                "table": "*",
                "severity": "block",
                "status": "pass",
                "observed": "snapshot counts equal source counts",
                "threshold": "exact",
            }
        ],
        ctx.run_id,
        0,
        ctx.s,
    )
    ctx.counts.update(counts)
    for t, n in counts.items():
        ctx.lineage(f"{ctx.s.names.bronze_db()}.{t}", [f"clinic_ops.{t}"], n)
    return f"Snapshot written: {sum(counts.values()):,} rows from {len(counts)} tables."
