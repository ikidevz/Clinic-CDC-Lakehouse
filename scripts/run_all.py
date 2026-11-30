"""Run the whole pipeline (resumable). Same as the `clinic-run-all` console script."""

import sys

from src.cli import run_all

if __name__ == "__main__":
    sys.exit(run_all())
