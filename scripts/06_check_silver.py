"""Script 06: run S-01..S-07 and write dq_results."""

from src.runner import run_stage
from src.stages.check_silver import main

if __name__ == "__main__":
    run_stage("06_check_silver.py", main)
