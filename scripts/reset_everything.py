"""Return to a clean slate (refuses prod). Same as the `clinic-reset` console script."""

import sys

from src.cli import reset_everything

if __name__ == "__main__":
    sys.exit(reset_everything())
