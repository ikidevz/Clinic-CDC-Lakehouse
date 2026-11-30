"""Script 07: build gold for the restated date window, load it into Parquet and the OLAP warehouse, refresh the semantic views."""

from src.runner import run_stage
from src.stages.build_gold import main

if __name__ == "__main__":
    run_stage("07_build_gold.py", main)
