"""Script 10: save the emulator state (floci snapshot save) and dumps of both PostgreSQL databases under .state/snapshots/."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from ..runner import Ctx, GateFailure
from ..settings import ROOT, STATE_DIR


def _dump(dsn: str, out: Path) -> bool:
    if shutil.which("pg_dump"):
        return subprocess.run(["pg_dump", "--no-owner", "-f", str(out), dsn]).returncode == 0
    svc = "oltp" if dsn.endswith("/clinic") else "olap"
    db = "clinic" if svc == "oltp" else "clinic_dw"
    r = subprocess.run(
        ["docker", "compose", "exec", "-T", svc,
            "pg_dump", "-U", "clinic", "--no-owner", db],
        cwd=ROOT,
        capture_output=True,
    )
    if r.returncode == 0:
        out.write_bytes(r.stdout)
    return r.returncode == 0


def main(ctx: Ctx) -> str:
    name = f"clinic-{ctx.s.environment}-day{ctx.sim_day}"
    d = STATE_DIR / "snapshots" / name
    d.mkdir(parents=True, exist_ok=True)
    saved = []
    if shutil.which("floci") and subprocess.run(["floci", "snapshot", "save", name]).returncode == 0:
        saved.append("emulator")
    if _dump(ctx.s.oltp_dsn.get_secret_value(), d / "oltp.sql"):
        saved.append("oltp")
    if _dump(ctx.s.olap_dsn.get_secret_value(), d / "olap.sql"):
        saved.append("olap")
    if not saved:
        raise GateFailure(
            "Nothing could be saved: install floci-cli (floci snapshot save) and pg_dump or run `docker compose up`."
        )
    return f"State saved as {name} ({', '.join(saved)})."
