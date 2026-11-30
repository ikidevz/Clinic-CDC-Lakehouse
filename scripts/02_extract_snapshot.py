"""Script 02: one-time snapshot of every source table into bronze (op = S, change_id = 0); watermarks start at 0; check B-01."""

from src.runner import run_stage
from src.stages.extract_snapshot import main

if __name__ == "__main__":
    run_stage("02_extract_snapshot.py", main, day_mode="none")
