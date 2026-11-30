"""Script 09: run the eight standing questions through the serving engine and compare with answers computed from silver."""

from src.runner import run_stage
from src.stages.serve_check import main

if __name__ == "__main__":
    run_stage("09_serve_check.py", main)
