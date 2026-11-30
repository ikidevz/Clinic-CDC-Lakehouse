"""Script 05: build silver from unprocessed bronze files (dedupe, drift gate, rules, masking, parent check, identity resolution). Stops with exit code 2 when B-05 finds an unapproved column."""

from src.runner import run_stage
from src.stages.build_silver import main

if __name__ == "__main__":
    run_stage("05_build_silver.py", main)
