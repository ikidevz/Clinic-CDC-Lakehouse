"""Script 07: build gold for the restated date window, load it into Parquet and the OLAP warehouse, refresh the semantic views."""

from __future__ import annotations

import re

from ..db import olap, render_sql
from ..runner import Ctx
from ..transform.gold import GoldBuilder


def main(ctx: Ctx) -> str:
    replay = ctx.s.run_date != "auto"
    g = GoldBuilder(ctx, full=replay)
    counts = g.build()
    sql = render_sql("sql/olap/20_semantic.sql", ctx.s)
    with olap(ctx.s) as c:
        c.execute(sql)
        c.commit()
    for view, body in re.findall(r"CREATE OR REPLACE VIEW (\S+) AS(.*?);", sql, flags=re.S):
        srcs = sorted(set(re.findall(r"FROM (\S+)", body)))
        ctx.lineage(view, srcs, 0)
    ctx.counts.update(
        {k: v for k, v in counts.items() if not k.startswith("_")})
    warn = counts.get("_late_outside_window", 0)
    extra = f" Warning: {warn} late change(s) older than the window were reported, not restated." if warn else ""
    return f"Gold built for {g.ws} to {ctx.sim_date}; 5 semantic views refreshed.{extra}"
