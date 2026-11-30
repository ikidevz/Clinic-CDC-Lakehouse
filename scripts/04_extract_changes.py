"""Script 04: extract new change-log rows into bronze files, apply extractor-side defects, move the watermark, run B-01..B-04."""

from src.runner import run_stage
from src.stages.extract_changes import main

if __name__ == "__main__":
    run_stage("04_extract_changes.py", main)
