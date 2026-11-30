"""Command-line entry points (also installed as console scripts: `clinic-run-all`, `clinic-reset`)."""

from __future__ import annotations

import shutil
import sys

from .bootstrap import bootstrap_aws, drop_olap
from .db import oltp
from .lake import Lake
from .ledger import Ledger
from .runtime import run_script
from .settings import STATE_DIR, Settings, get_settings

DAY_STAGES = [
    "04_extract_changes.py",
    "05_build_silver.py",
    "06_check_silver.py",
    "07_build_gold.py",
    "08_check_gold.py",
    "09_serve_check.py",
]
HINTS = {
    "05_build_silver.py": "If this is the schema-drift gate (B-05): review the new column, then approve it with "
    "`python3 cli.py run --approve patients.language` (or add it to approve_drift in config/settings.toml) and run again.",
}


def _step(s: Settings, script: str) -> bool:
    print(f"\n=== {script} ===", flush=True)
    rc = run_script(s, script)
    if rc != 0:
        print(
            f"\nStopped: {script} exited with code {rc} ({'blocked by a quality gate' if rc == 2 else 'failed'}).")
        if script in HINTS and rc == 2:
            print(HINTS[script])
        return False
    return True


def run_all() -> int:
    """Provision (once), snapshot (once), then every simulated day through scripts 03..09, then lint (11) and state save (10).
    Resumable: after fixing a blocked stage, run it again and it finishes the interrupted day first."""
    s = get_settings()
    try:
        ledger = Ledger(s)
        ledger.runs.table_status  # noqa: B018  (raises if the DynamoDB table does not exist)
    except Exception:
        print(
            "Control tables not found: creating buckets and tables directly (run `python3 cli.py tf apply` for the full setup)."
        )
        bootstrap_aws(s)
        ledger = Ledger(s)

    def done(script: str, day: int | None = None) -> bool:
        return bool(ledger.runs_of(script, "succeeded", day))

    if not done("01_provision_source.py") and not _step(s, "01_provision_source.py"):
        return 1
    if not done("02_extract_snapshot.py") and not _step(s, "02_extract_snapshot.py"):
        return 1
    while True:
        last = ledger.last_applied_day()
        # finish an interrupted day first
        if last >= 1 and not done("09_serve_check.py", last):
            print(f"\nResuming simulated day {last}.")
            if not all(_step(s, script) for script in DAY_STAGES):
                return 1
            continue
        if last >= s.days_to_simulate:
            break
        if not _step(s, "03_simulate_day.py"):
            return 1
        if not all(_step(s, script) for script in DAY_STAGES):
            return 1
    if not _step(s, "11_check_standard.py"):
        return 1
    _step(s, "10_save_state.py")  # best effort: needs floci-cli / pg_dump
    print("\nPipeline complete.")
    return 0


def reset_everything() -> int:
    """Return to a clean slate: empty the lake buckets, clear the control tables, drop OLAP and source schemas. Refuses prod."""
    s = get_settings()
    if s.environment == "prod":
        print("Refusing to reset the prod environment.")
        return 1
    bootstrap_aws(s)  # make sure buckets/tables exist so they can be emptied
    lake = Lake(s)
    for layer in s.names.std["bucket_layers"]:
        n = lake.delete_prefix(s.names.bucket(layer), "")
        print(f"emptied {s.names.bucket(layer)} ({n} objects)")
    Ledger(s).clear_all()
    print("cleared run ledger and watermarks")
    drop_olap(s)
    print("dropped OLAP schemas")
    with oltp(s, autocommit=True) as c:
        for schema in ("clinic_ops", "cdc", "qa"):
            c.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
    print("dropped source schemas")
    shutil.rmtree(STATE_DIR / "snapshots", ignore_errors=True)
    print("Clean slate. Next: python3 cli.py run")
    return 0


if __name__ == "__main__":
    sys.exit(run_all())
