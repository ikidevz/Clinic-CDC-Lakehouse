"""How `python3 cli.py run` launches a stage: as a separate local Python process."""
from __future__ import annotations

import subprocess
import sys

from .settings import ROOT, Settings


def run_script(s: Settings, script: str) -> int:
    """Run one stage through the project CLI so the repository root is on the import path."""
    return subprocess.run(['python3', str(ROOT / "cdc.py"), "stage", script], cwd=ROOT).returncode
