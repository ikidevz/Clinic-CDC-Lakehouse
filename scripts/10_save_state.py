"""Script 10: save the emulator state (floci snapshot save) and dumps of both PostgreSQL databases under .state/snapshots/."""

from src.runner import run_stage
from src.stages.save_state import main

if __name__ == "__main__":
    run_stage("10_save_state.py", main)
