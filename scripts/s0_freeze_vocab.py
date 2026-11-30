"""Spike S0: freeze generator vocabularies. Draws 1,000 values per field with IkiDataGenerator and writes the distinct
values to config/reference/<field>.csv, then checks that the mapping files cover 100% of triage_level, sex and the
appointment-status seed. Run it once (and again only when the generator version changes)."""

import csv
import sys

from ikidatagen import IkiDataGenerator

from src.generate.vocab import REF, mapping

FIELDS = [
    "first_name",
    "last_name",
    "gender_binary",
    "triage_level",
    "appointment_status",
    "blood_type",
    "health_insurance_plan",
    "icd10_diagnosis_code",
    "lab_test",
    "lab_test_type",
    "medical_specialty",
    "pharmacy_name",
    "medication_dosage",
    "drug_name_generic",
    "symptom",
]
SEED = 20260302


def main() -> int:
    frozen: dict[str, set[str]] = {}
    for f in FIELDS:
        vals = sorted({str(r[f]) for r in IkiDataGenerator(
            [f], seed=SEED).many(1000).data})
        frozen[f] = set(vals)
        with open(REF / f"{f}.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["value"])
            w.writerows([[v] for v in vals])
        print(f"{f}: {len(vals)} distinct values frozen")
    missing = []
    for field, mp in (
        ("triage_level", "triage_map"),
        ("gender_binary", "sex_map"),
        ("appointment_status", "status_map"),
    ):
        m = mapping(mp)
        missing += [(field, v)
                    for v in frozen[field] if v.strip().lower() not in m]
    if missing:
        print("S0 FAIL: mapping files do not cover:", missing)
        return 1
    print("S0 PASS: mapping files cover 100% of triage_level, sex and appointment_status values")
    return 0


if __name__ == "__main__":
    sys.exit(main())
