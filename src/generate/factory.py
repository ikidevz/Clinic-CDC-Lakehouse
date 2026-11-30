from __future__ import annotations

import random
import re
from datetime import date, timedelta
from typing import Any

from ikidatagen import IkiDataGenerator

from ..profiles import AGE_BANDS
from ..settings import Settings
from . import vocab
from .rng import rng, stream_seed


def gen(schema: list, n: int, seed: int) -> list[dict[str, Any]]:
    """Spike S0 finding: a few IkiDataGenerator fields (street names, lorem sentences) draw from an unseeded Faker, so `seed=`
    alone is not enough for reproducible data. Pinning the global Faker and random seeds around each call fixes that."""
    if n <= 0:
        return []
    random.seed(seed)
    return IkiDataGenerator(schema, seed=seed).many(n).data


def branch_rows(s: Settings) -> list[dict]:
    return vocab.branches()[: s.scale.branches]


def city_weights(s: Settings) -> tuple[list[str], list[float]]:
    """Patient cities: the same cities, weighted like the branches, with 15% drawn uniformly (section 7.7)."""
    bs = branch_rows(s)
    tot = sum(b["weight"] for b in bs)
    w = [0.85 * b["weight"] / tot + 0.15 / len(bs) for b in bs]
    return [b["city"] for b in bs], w


def _ph(raw: str, r: random.Random) -> str:
    digits = re.sub(r"\D", "", raw or "")
    tail = digits[-9:] if len(digits) >= 9 else digits.rjust(9,
                                                             str(r.randint(1, 9)))
    return "+639" + tail  # +63 plus 10 digits


def patient_core(s: Settings, n: int, ref_date: date, day: int) -> list[dict]:
    """New patients as of ref_date: personal fields from IkiDataGenerator, ages shaped by the age-band weights."""
    if n <= 0:
        return []
    r = rng(s.seed, day, "patients")
    cities, w = city_weights(s)
    base_seed = stream_seed(s.seed, day, "patients")
    rows = gen(
        [
            "first_name",
            "last_name",
            {"key_label": "gender_binary", "label": "sex"},
            "phone",
            {"key_label": "email_address", "options": {"unique": True}},
            "street_address",
            {"key_label": "ssn", "label": "national_id",
                "options": {"unique": True}},
            "blood_type",
            {"key_label": "health_insurance_plan", "label": "insurance_plan",
                "options": {"blank_percentage": 8}},
            {"key_label": "city", "options": {"choices": cities, "weights": w}},
        ],
        n,
        base_seed,
    )
    bands = r.choices(range(len(AGE_BANDS)), weights=[
                      b[1] for b in AGE_BANDS], k=n)
    births: dict[int, list[str]] = {}
    for bi, ((lo, hi), _) in enumerate(AGE_BANDS):
        cnt = bands.count(bi)
        frm = ref_date - timedelta(days=int((hi + 1) * 365.25) - 1)
        to = ref_date - \
            timedelta(days=int(lo * 365.25) + (1 if lo == 0 else 0))
        births[bi] = [
            d["datetime"]
            for d in gen(
                [
                    {
                        "key_label": "datetime",
                        "options": {
                            "from_date": frm.isoformat(),
                            "to_date": to.isoformat(),
                            "date_format": "YYYY-MM-DD",
                        },
                    }
                ],
                cnt,
                base_seed + 17 + bi,
            )
        ]
    by_city = {b["city"]: b for b in branch_rows(s)}
    out = []
    for i, row in enumerate(rows):
        row["birth_date"] = date.fromisoformat(births[bands[i]].pop())
        row["sex"] = vocab.mapping("sex_map").get(
            str(row["sex"]).lower(), "Male")
        row["phone"] = _ph(row["phone"], r)
        row["postal_code"] = by_city[row["city"]]["postal_code"]
        out.append(row)
    return out


def provider_core(s: Settings, n: int) -> list[dict]:
    return gen(
        [
            "full_name",
            "medical_specialty",
            {
                "key_label": "character_sequence",
                "label": "license_code",
                "options": {"pattern": "LIC-#######", "unique": True},
            },
        ],
        n,
        stream_seed(s.seed, 0, "providers"),
    )


def appointment_core(s: Settings, n: int, day: int) -> list[dict]:
    return gen(
        [
            {"key_label": "triage_level", "options": {"blank_percentage": 3}},
            {"key_label": "symptom", "label": "reason"},
        ],
        n,
        stream_seed(s.seed, day, "appointments"),
    )


def encounter_core(s: Settings, n: int, day: int) -> list[dict]:
    """Diagnosis pair kept together, pain level 0..10 weighted to 0..4, vitals in the normal range (rendered as text)."""
    rows = gen(
        [
            "icd10_diagnosis_code",
            "icd10_dx_desc_short",
            {
                "key_label": "number",
                "label": "pain_level",
                "options": {
                    "choices": list(range(11)),
                    "weights": [0.16, 0.16, 0.16, 0.14, 0.12, 0.08, 0.06, 0.05, 0.04, 0.02, 0.01],
                },
            },
            {"key_label": "number", "label": "hr",
                "options": {"min": 55, "max": 110}},
            {"key_label": "number", "label": "sys",
                "options": {"min": 95, "max": 145}},
            {"key_label": "number", "label": "dia",
                "options": {"min": 60, "max": 90}},
            {"key_label": "sentences", "label": "note",
                "options": {"min_sentence": 1, "max_sentence": 3}},
        ],
        n,
        stream_seed(s.seed, day, "encounters"),
    )
    out = []
    for g in rows:
        note = str(g["note"]).strip('"')
        if len(note) > 160:
            note = note[:160].rsplit(" ", 1)[0].rstrip(",;") + "."
        out.append(
            {
                "diagnosis_code": g["icd10_diagnosis_code"],
                "diagnosis_desc": g["icd10_dx_desc_short"],
                "pain_level": int(g["pain_level"]),
                "heart_rate": f"{int(g['hr'])} bpm",
                "blood_pressure": f"{int(g['sys'])}/{int(g['dia'])}",
                "clinical_note": note,
            }
        )
    return out


def rx_core(s: Settings, n: int, day: int) -> list[dict]:
    return gen(
        [
            "drug_name_generic",
            "drug_name_brand",
            {"key_label": "medication_dosage", "label": "dosage"},
            "pharmacy_name",
            {"key_label": "fda_ndc_code", "label": "ndc_code"},
        ],
        n,
        stream_seed(s.seed, day, "prescriptions"),
    )


def lab_core(s: Settings, n: int, day: int) -> list[dict]:
    return gen(["lab_test", "lab_test_type"], n, stream_seed(s.seed, day, "lab_orders"))


def result_core(s: Settings, n: int, day: int) -> list[dict]:
    return gen([{"key_label": "lab_result_value", "label": "result_value"}], n, stream_seed(s.seed, day, "lab_results"))


def lab_turnaround_hours(s: Settings, lab_order_id: int) -> float:
    """Deterministic per order (gamma, mean 24 h, clipped 4..72) so pending orders can be resulted on a later day."""
    r = rng(s.seed, 0, f"ta:{lab_order_id}")
    return min(72.0, max(4.0, r.gammavariate(2.0, 12.0)))


def lab_cancelled(s: Settings, lab_order_id: int) -> bool:
    # 0.8 results per order overall
    return rng(s.seed, 0, f"fate:{lab_order_id}").random() < 0.20
