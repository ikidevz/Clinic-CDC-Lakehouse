# Common script harness: read settings, resolve the simulated day, write a run-ledger entry at start and end,
# flush lineage, print one plain sentence, and exit 0 / 1 (failed) / 2 (blocked by a gate).

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from .ledger import Ledger, record_lineage
from .log import configure
from .settings import Settings, get_settings

import logging
import sys
import traceback

log = logging.getLogger("clinic")


class GateFailure(Exception):
    """A quality gate failed on purpose: the stage stops, the run is marked `blocked`, exit code 2."""

    def __init__(self, message: str, code: int = 2):
        super().__init__(message)
        self.code = code


class SkipStage(Exception):
    """Nothing to do (for example every simulated day is already applied): recorded as `skipped`, exit code 0."""


@dataclass
class Ctx:
    s: Settings
    script: str
    run_id: str
    sim_day: int
    batch_id: str
    ledger: Ledger
    counts: dict[str, Any] = field(default_factory=dict)
    _lineage: list[tuple[str, list[str], int]] = field(default_factory=list)

    @property
    def sim_date(self) -> date:
        return self.s.sim_date(self.sim_day)

    def lineage(self, output_table: str, inputs: list[str], rows: int) -> None:
        self._lineage.append((output_table, inputs, rows))

    def say(self, msg: str) -> None:
        print(msg, flush=True)


def resolve_day(s: Settings, ledger: Ledger, mode: str) -> int:
    last = ledger.last_applied_day()
    if mode == "none":
        return 0
    if mode == "next":
        return last + 1
    if s.run_date != "auto":  # replay a specific day
        from datetime import date

        return s.day_of(date.fromisoformat(s.run_date))
    return last


def run_stage(script: str, fn: Callable[[Ctx], str], day_mode: str = "latest", ledger_required: bool = True) -> None:
    s = get_settings()
    configure(s.log_level)
    ledger = Ledger(s) if ledger_required else None
    day = resolve_day(s, ledger, day_mode) if ledger else 0
    seq = 1
    if ledger:
        seq = len(ledger.runs_of(script, "succeeded", day)) + 1
    batch_id = s.batch_id(day, seq)
    run_id = ledger.start(
        script, day, batch_id) if ledger else f"{script}-local"
    ctx = Ctx(s, script, run_id, day, batch_id,
              ledger)  # type: ignore[arg-type]
    try:
        msg = fn(ctx)
        record_lineage(run_id, script, ctx._lineage,
                       s) if ctx._lineage else None
        if ledger:
            ledger.finish(run_id, "succeeded", ctx.counts, msg)
        print(msg, flush=True)
        sys.exit(0)
    except SkipStage as e:
        if ledger:
            ledger.finish(run_id, "skipped", ctx.counts, str(e))
        print(str(e), flush=True)
        sys.exit(0)
    except GateFailure as e:
        if ledger:
            ledger.finish(run_id, "blocked", ctx.counts, str(e))
        print(f"BLOCKED: {e}", flush=True)
        sys.exit(e.code)
    except SystemExit:
        raise
    except Exception as e:
        if ledger:
            try:
                ledger.finish(run_id, "failed", ctx.counts,
                              f"{type(e).__name__}: {e}")
            except Exception:
                log.exception("could not record the failed run in the ledger")
        traceback.print_exc()
        print(f"FAILED: {script}: {e}", flush=True)
        sys.exit(1)
