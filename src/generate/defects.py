from __future__ import annotations
from typing import Any

from ..settings import Settings

import random
import unicodedata


def count(s: Settings, n: int, rate: float, r: random.Random) -> int:
    """How many of n rows get a defect. Fractional expectation is rounded stochastically; with defect_min_one every
    defect fires at least once per day even when rate x volume is below 1 (small profiles)."""
    if not s.inject or n <= 0:
        return 0
    k = int(n * rate + r.random())
    if s.defect_min_one and k == 0:
        k = 1
    return min(k, n)


def pii_note(kind: str, n: int, r: random.Random) -> tuple[str, str, str]:
    """Template-built free text embedding PII. Returns (note, canary_id or '', embedded_value)."""
    if kind == "canary_email":
        v = f"CANARY-EMAIL-{n:04d}@mail.example"
        return f"Patient asked to be contacted via {v} for results.", f"CANARY-EMAIL-{n:04d}", v
    if kind == "canary_phone":
        v = f"+63 917 777 {n:04d}"
        return f"Call back on {v} after the visit.", f"CANARY-PHONE-{n:04d}", v
    if kind == "phone":
        v = f"+63 9{r.randint(10, 99)} {r.randint(100, 999)} {r.randint(1000, 9999)}"
        return f"Family member reachable at {v}.", "", v
    v = f"follow.up{r.randint(100, 999)}@example.org"
    return f"Send the visit summary to {v}.", "", v


def _accent(s: str, r: random.Random) -> str:
    table = {"a": "á", "e": "é", "i": "í", "o": "ó", "u": "ú", "n": "ñ"}
    idx = [i for i, ch in enumerate(s) if ch.lower() in table]
    if not idx:
        return s
    i = r.choice(idx)
    ch = s[i]
    rep = table[ch.lower()]
    return s[:i] + (rep.upper() if ch.isupper() else rep) + s[i + 1:]


def duplicate_variant(row: dict[str, Any], r: random.Random) -> tuple[dict[str, Any], str]:
    """A re-registration of the same person: case change, double spaces, punctuation, phone written with spaces or
    dashes, accents added. Typo-level variants are NOT generated here: they are a documented limit (A-D08)."""
    new = dict(row)
    variant = r.choice(["case", "spaces", "punct", "phone", "accent"])
    if variant == "case":
        new["first_name"], new["last_name"] = row["first_name"].upper(
        ), row["last_name"].lower()
    elif variant == "spaces":
        new["first_name"] = (
            row["first_name"].replace(
                " ", "  ") if " " in row["first_name"] else row["first_name"] + "  "
        )
        new["last_name"] = " " + row["last_name"]
    elif variant == "punct":
        new["first_name"] = row["first_name"] + "."
        new["last_name"] = row["last_name"].replace("'", "") + "-"
    elif variant == "phone":
        p = row["phone"]  # +639XXXXXXXXX
        new["phone"] = f"{p[:3]} {p[3:6]}-{p[6:9]}-{p[9:]}"
    else:
        new["last_name"] = _accent(row["last_name"], r)
    return new, variant


def normalize_name(v: str) -> str:
    """Shared by silver identity resolution and tests: NFKD, strip accents, lower-case, drop punctuation, collapse spaces."""
    d = unicodedata.normalize("NFKD", v or "")
    d = "".join(ch for ch in d if not unicodedata.combining(ch)).lower()
    d = "".join(ch if (ch.isalnum() or ch.isspace()) else "" for ch in d)
    return " ".join(d.split())
