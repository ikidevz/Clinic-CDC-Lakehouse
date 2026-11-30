from __future__ import annotations

import re
from typing import Any

HR_RANGE = (30, 220)
SYS_RANGE = (70, 250)
DIA_RANGE = (40, 150)
PAIN_RANGE = (0, 10)

R001 = "R001_IMPOSSIBLE_VALUE"
R002 = "R002_ORPHAN_PARENT"
R003 = "R003_TIME_ORDER"
R004 = "R004_NULL_REQUIRED"
R005 = "R005_UNKNOWN_CODE"


def parse_heart_rate(v: Any) -> int | None:
    m = re.match(r"\s*(-?\d+)", str(v)) if v is not None else None
    return int(m.group(1)) if m else None


def parse_bp(v: Any) -> tuple[int, int] | None:
    m = re.match(r"\s*(\d+)\s*/\s*(\d+)", str(v)) if v is not None else None
    return (int(m.group(1)), int(m.group(2))) if m else None


def encounter_impossible(hr: Any, bp: Any, pain: Any) -> bool:
    h = parse_heart_rate(hr)
    if hr is not None and (h is None or not HR_RANGE[0] <= h <= HR_RANGE[1]):
        return True
    p = parse_bp(bp)
    if bp is not None and (
        p is None or not (SYS_RANGE[0] <= p[0] <= SYS_RANGE[1]
                          and DIA_RANGE[0] <= p[1] <= DIA_RANGE[1] and p[0] > p[1])
    ):
        return True
    return pain is not None and not PAIN_RANGE[0] <= int(pain) <= PAIN_RANGE[1]
