"""Script 03: apply the next simulated business day to the source database (the run ledger prevents applying a day twice)."""

from src.runner import run_stage
from src.stages.simulate_day import main

if __name__ == "__main__":
    run_stage("03_simulate_day.py", main, day_mode="next")
