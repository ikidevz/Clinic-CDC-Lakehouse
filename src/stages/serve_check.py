"""Script 09: run the eight standing questions through the serving engine and compare with answers computed from silver."""

from __future__ import annotations

from ..ledger import record_dq
from ..runner import Ctx, GateFailure
from ..serve.questions import run


def main(ctx: Ctx) -> str:
    results = run(ctx.s, ctx.sim_date)
    for name, ok, detail in results:
        print(f"  {'ok  ' if ok else 'FAIL'} {name}: {detail}")
    record_dq(
        [
            {
                "check_id": f"Q-{i + 1:02d}",
                "layer": "gold",
                "table": name,
                "severity": "block",
                "status": "pass" if ok else "fail",
                "observed": detail,
                "threshold": "matches silver",
            }
            for i, (name, ok, detail) in enumerate(results)
        ],
        ctx.run_id,
        ctx.sim_day,
        ctx.s,
    )
    good = sum(1 for _, ok, _ in results if ok)
    ctx.counts.update({"matched": good, "asked": len(results)})
    if good != len(results):
        raise GateFailure(
            f"Serve check: {good} of {len(results)} answers match.")
    return f"Serve check: {good} of {len(results)} answers match."
