"""Script 06: run S-01..S-07 and write dq_results."""

from __future__ import annotations

from ..quality.checks import finish, silver_checks
from ..runner import Ctx


def main(ctx: Ctx) -> str:
    return finish(ctx, silver_checks(ctx), "Silver checks")
