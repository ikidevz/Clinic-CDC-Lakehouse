"""Script 03: apply the next simulated business day to the source database (the run ledger prevents applying a day twice)."""

from __future__ import annotations

from ..db import oltp
from ..runner import Ctx, SkipStage
from ..source.simulator import describe, simulate_day


def main(ctx: Ctx) -> str:
    if ctx.sim_day > ctx.s.days_to_simulate:
        raise SkipStage(
            f"All {ctx.s.days_to_simulate} simulated days are already applied. Raise days_to_simulate to continue."
        )
    with oltp(ctx.s) as c:
        counts = simulate_day(ctx.s, c, ctx.sim_day)
    ctx.counts.update(counts)
    return describe(ctx.sim_day, ctx.sim_date, counts)
