"""Script 08: run G-01..G-05 and M-01."""

from src.runner import run_stage
from src.stages.check_gold import main

if __name__ == "__main__":
    run_stage("08_check_gold.py", main)
