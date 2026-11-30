from __future__ import annotations

import csv
from functools import cache
from typing import Any

from ..settings import ROOT

REF = ROOT / "config" / "reference"
APPT_STATUS = ["scheduled", "checked_in", "completed", "no_show"]
FACILITY_TYPES = ["Main Clinic", "Satellite", "Diagnostic Center"]
PROVIDER_STATUS = ["active", "on_leave", "left"]
RX_STATUS = ["active", "dispensed", "cancelled"]
LAB_ORDER_STATUS = ["ordered", "collected", "resulted", "cancelled"]
SEX = ["Male", "Female"]
LANGUAGES = ["Filipino", "English", "Cebuano", "Ilocano", "Hiligaynon"]


def read_csv(name: str) -> list[dict[str, str]]:
    with open(REF / name, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


@cache
def branches() -> list[dict[str, Any]]:
    return [{**r, "weight": int(r["weight"])} for r in read_csv("branches.csv")]


@cache
def mapping(name: str) -> dict[str, str]:
    """name in {triage_map, sex_map, status_map}: raw generator value (lower-cased) -> canonical value."""
    return {r["raw"].strip().lower(): r["canonical"] for r in read_csv(f"{name}.csv")}


@cache
def frozen(field: str) -> list[str]:
    return [r["value"] for r in read_csv(f"{field}.csv")]
