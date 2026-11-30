"""Script 11: run rules M1..M10 against the registry, the live catalog, declared policies, lineage and settings; write the lint report and regenerate docs/data-catalog.md."""

from src.runner import run_stage
from src.stages.check_standard import main

if __name__ == "__main__":
    run_stage("11_check_standard.py", main)
