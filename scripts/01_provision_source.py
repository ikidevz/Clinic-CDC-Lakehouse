"""Script 01: recreate the source schemas (clinic_ops, cdc, qa) in the OLTP PostgreSQL, load the initial data with triggers disabled, create the OLAP schemas (ops, gold, semantic) in the OLAP PostgreSQL."""

from src.runner import run_stage
from src.stages.provision_source import main

if __name__ == "__main__":
    run_stage("01_provision_source.py", main, day_mode="none")
