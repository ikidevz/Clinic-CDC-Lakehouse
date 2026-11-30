"""Script 08: run G-01..G-05 and M-01."""

from __future__ import annotations

from ..quality.checks import finish, gold_checks
from ..runner import Ctx


def main(ctx: Ctx) -> str:
    return finish(ctx, gold_checks(ctx), "Gold checks")
