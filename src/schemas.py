"""Table specifications for silver and gold (blueprint section 8). ONE source of truth: Arrow schemas for Parquet,
PostgreSQL DDL for the OLAP warehouse, and the Glue catalog definitions (infra/terraform/modules/catalog/tables.json) all derive
from these specs, so they cannot drift apart. Types are the portable names of section 8.0."""

from __future__ import annotations
from dataclasses import dataclass, field

import pyarrow as pa
import re

LINEAGE = (
    "_cdc_change_id bigint; _cdc_op string; _source_changed_at timestamp; _is_deleted boolean; "
    "_row_hash string; _batch_id string"
)
HISTORY = "_valid_from timestamp; _valid_to timestamp?"


@dataclass(frozen=True)
class Col:
    name: str
    type: str
    null: bool = False


@dataclass(frozen=True)
class TableSpec:
    layer: str  # silver | gold
    schema_key: str  # domain (silver) or subject (gold)
    name: str
    kind: str
    key: tuple[str, ...]
    cols: tuple[Col, ...]
    partition: str | None = None
    partition_unit: str = "value"  # value | month
    lineage: bool = False

    @property
    def colnames(self) -> list[str]:
        return [c.name for c in self.cols]

    def col(self, name: str) -> Col:
        return next(c for c in self.cols if c.name == name)


def _cols(spec: str) -> tuple[Col, ...]:
    out = []
    for part in spec.split(";"):
        part = part.strip()
        if not part:
            continue
        name, typ = part.split(None, 1)
        typ = typ.strip()
        nullable = typ.endswith("?")
        out.append(Col(name, typ.rstrip("?"), nullable))
    return tuple(out)


def _t(
    layer: str,
    schema_key: str,
    name: str,
    kind: str,
    key: str,
    cols: str,
    partition: str | None = None,
    partition_unit: str = "value",
    lineage: bool = False,
    history: bool = False,
) -> TableSpec:
    c = cols + ("; " + LINEAGE if lineage else "") + \
        ("; " + HISTORY if history else "")
    return TableSpec(layer, schema_key, name, kind, tuple(key.split(",")), _cols(c), partition, partition_unit, lineage)


_TS = "created_at timestamp; updated_at timestamp"

SILVER: dict[str, TableSpec] = {
    t.name: t
    for t in [
        _t(
            "silver",
            "patient",
            "patient",
            "entity",
            "patient_id",
            "patient_id bigint; person_key bigint; first_name string; last_name string; birth_date date; sex string; "
            "phone_masked string?; email_hash string?; city string; postal_code string; national_id_hash string; "
            "blood_type string?; insurance_plan string?; registered_on date; language string?; " + _TS,
            lineage=True,
        ),
        _t(
            "silver",
            "patient",
            "patient_identity_map",
            "reference",
            "patient_id",
            "patient_id bigint; person_key bigint; match_key string; is_duplicate boolean",
            lineage=True,
        ),
        _t(
            "silver",
            "patient",
            "patient_version",
            "history",
            "patient_id,change_id",
            "patient_id bigint; change_id bigint; city string?; insurance_plan string?; changed_at timestamp; "
            "is_delete_event boolean",
            lineage=True,
            history=True,
        ),
        _t(
            "silver",
            "scheduling",
            "appointment",
            "entity",
            "appointment_id",
            "appointment_id bigint; patient_id bigint; provider_id bigint; branch_id bigint; scheduled_at timestamp; "
            "scheduled_date date; status string; triage_level integer?; reason string?; checked_in_at timestamp?; "
            + _TS,
            partition="scheduled_date",
            lineage=True,
        ),
        _t(
            "silver",
            "scheduling",
            "appointment_status_history",
            "history",
            "appointment_id,change_id",
            "appointment_id bigint; change_id bigint; status string?; previous_status string?; changed_at timestamp; "
            "is_delete_event boolean",
            lineage=True,
            history=True,
        ),
        _t(
            "silver",
            "scheduling",
            "provider",
            "entity",
            "provider_id",
            "provider_id bigint; branch_id bigint; full_name string; medical_specialty string; license_code_hash string; "
            "hired_on date; status string; " + _TS,
            lineage=True,
        ),
        _t(
            "silver",
            "scheduling",
            "branch",
            "entity",
            "branch_id",
            "branch_id bigint; branch_name string; city string; region string; facility_type string; opened_on date; "
            "is_active boolean; " + _TS,
            lineage=True,
        ),
        _t(
            "silver",
            "clinical",
            "encounter",
            "entity",
            "encounter_id",
            "encounter_id bigint; appointment_id bigint; patient_id bigint; provider_id bigint; started_at timestamp; "
            "ended_at timestamp; started_date date; duration_minutes integer; diagnosis_code string?; diagnosis_desc string?; "
            "diagnosis_chapter string?; pain_level integer?; heart_rate_bpm integer?; systolic_mmhg integer?; "
            "diastolic_mmhg integer?; clinical_note_masked string?; " + _TS,
            partition="started_date",
            lineage=True,
        ),
        _t(
            "silver",
            "clinical",
            "prescription",
            "entity",
            "prescription_id",
            "prescription_id bigint; encounter_id bigint; drug_name_generic string; drug_name_brand string; "
            "dosage_text string?; pharmacy_name string?; ndc_code string?; issued_at timestamp; status string; " + _TS,
            lineage=True,
        ),
        _t(
            "silver",
            "clinical",
            "lab_order",
            "entity",
            "lab_order_id",
            "lab_order_id bigint; encounter_id bigint; lab_test string; lab_test_type string; ordered_at timestamp; "
            "status string; " + _TS,
            lineage=True,
        ),
        _t(
            "silver",
            "clinical",
            "lab_result",
            "entity",
            "lab_result_id",
            "lab_result_id bigint; lab_order_id bigint; result_value string; abnormal_flag boolean; resulted_at timestamp; "
            + _TS,
            lineage=True,
        ),
        _t(
            "silver",
            "reference",
            "diagnosis_code",
            "reference",
            "code",
            "code string; description string?; chapter string; first_seen_on date",
            lineage=True,
        ),
    ]
}

GOLD: dict[str, TableSpec] = {
    t.name: t
    for t in [
        _t(
            "gold",
            "operations",
            "dim_date",
            "dim",
            "date_key",
            "date_key integer; date date; year integer; quarter integer; month integer; month_name string; "
            "day_of_month integer; day_of_week integer; is_weekend boolean; week_start_date date",
        ),
        _t(
            "gold",
            "operations",
            "dim_branch",
            "dim",
            "branch_key",
            "branch_key bigint; branch_id bigint; branch_name string; city string; region string; facility_type string; "
            "opened_on date; is_active boolean",
        ),
        _t(
            "gold",
            "operations",
            "dim_provider",
            "dim",
            "provider_key",
            "provider_key bigint; provider_id bigint; branch_key bigint; full_name string; medical_specialty string; "
            "hired_on date; status string",
        ),
        _t(
            "gold",
            "operations",
            "dim_patient",
            "dim",
            "patient_key",
            "patient_key bigint; patient_id bigint; person_key bigint; sex string; age_band string; city string; "
            "insurance_plan string?; blood_type string?; registered_on date; valid_from timestamp; valid_to timestamp?; "
            "is_current boolean",
        ),
        _t(
            "gold",
            "operations",
            "fct_appointment",
            "fct",
            "appointment_id",
            "appointment_id bigint; patient_key bigint; provider_key bigint; branch_key bigint; scheduled_date_key integer; "
            "scheduled_at timestamp; created_at timestamp; checked_in_at timestamp?; started_at timestamp?; "
            "completed_at timestamp?; outcome string; lead_time_days decimal(6,2); wait_minutes integer?; "
            "duration_minutes integer?; is_no_show boolean; scheduled_date date",
            partition="scheduled_date",
        ),
        _t(
            "gold",
            "operations",
            "agg_branch_daily",
            "agg",
            "branch_key,date_key",
            "branch_key bigint; date_key integer; appointments_scheduled integer; appointments_completed integer; "
            "no_shows integer; avg_wait_minutes decimal(6,2)?; utilization_pct decimal(5,2); date date",
            partition="date",
        ),
        _t(
            "gold",
            "clinical",
            "fct_encounter",
            "fct",
            "encounter_id",
            "encounter_id bigint; appointment_id bigint; patient_key bigint; provider_key bigint; branch_key bigint; "
            "date_key integer; started_at timestamp; ended_at timestamp; duration_minutes integer; diagnosis_code string?; "
            "diagnosis_chapter string?; pain_level integer?; heart_rate_bpm integer?; systolic_mmhg integer?; "
            "diastolic_mmhg integer?; bp_band string?; month_start_date date",
            partition="month_start_date",
            partition_unit="month",
        ),
        _t(
            "gold",
            "clinical",
            "fct_prescription",
            "fct",
            "prescription_id",
            "prescription_id bigint; encounter_id bigint; patient_key bigint; provider_key bigint; branch_key bigint; "
            "date_key integer; drug_name_generic string; drug_name_brand string; pharmacy_name string?; status string",
        ),
        _t(
            "gold",
            "clinical",
            "fct_lab_result",
            "fct",
            "lab_result_id",
            "lab_result_id bigint; lab_order_id bigint; encounter_id bigint; patient_key bigint; branch_key bigint; "
            "date_key integer; lab_test string; lab_test_type string; ordered_at timestamp; resulted_at timestamp; "
            "turnaround_hours decimal(7,2); abnormal_flag boolean",
        ),
        _t(
            "gold",
            "clinical",
            "agg_diagnosis_monthly",
            "agg",
            "branch_key,month_start_date,diagnosis_code",
            "branch_key bigint; month_start_date date; diagnosis_chapter string; diagnosis_code string; encounter_count integer",
        ),
        _t(
            "gold",
            "clinical",
            "agg_lab_turnaround_weekly",
            "agg",
            "lab_test_type,week_start_date",
            "lab_test_type string; week_start_date date; results_count integer; avg_turnaround_hours decimal(7,2); "
            "max_turnaround_hours decimal(7,2)",
        ),
    ]
}

# Source (bronze) tables and the columns that exist at contract version 1 (schema drift is measured against this).
SOURCE_PK = {
    "branches": "branch_id",
    "providers": "provider_id",
    "patients": "patient_id",
    "appointments": "appointment_id",
    "encounters": "encounter_id",
    "prescriptions": "prescription_id",
    "lab_orders": "lab_order_id",
    "lab_results": "lab_result_id",
}
SOURCE_ORDER = list(SOURCE_PK)  # parent-before-child
SOURCE_COLUMNS: dict[str, list[str]] = {
    "branches": [
        "branch_id",
        "branch_name",
        "city",
        "region",
        "facility_type",
        "opened_on",
        "is_active",
        "created_at",
        "updated_at",
    ],
    "providers": [
        "provider_id",
        "branch_id",
        "full_name",
        "medical_specialty",
        "license_code",
        "hired_on",
        "status",
        "created_at",
        "updated_at",
    ],
    "patients": [
        "patient_id",
        "first_name",
        "last_name",
        "birth_date",
        "sex",
        "phone",
        "email_address",
        "street_address",
        "city",
        "postal_code",
        "national_id",
        "blood_type",
        "insurance_plan",
        "registered_on",
        "created_at",
        "updated_at",
    ],
    "appointments": [
        "appointment_id",
        "patient_id",
        "provider_id",
        "branch_id",
        "scheduled_at",
        "status",
        "triage_level",
        "reason",
        "checked_in_at",
        "created_at",
        "updated_at",
    ],
    "encounters": [
        "encounter_id",
        "appointment_id",
        "patient_id",
        "provider_id",
        "started_at",
        "ended_at",
        "diagnosis_code",
        "diagnosis_desc",
        "pain_level",
        "heart_rate",
        "blood_pressure",
        "clinical_note",
        "created_at",
        "updated_at",
    ],
    "prescriptions": [
        "prescription_id",
        "encounter_id",
        "drug_name_generic",
        "drug_name_brand",
        "dosage",
        "pharmacy_name",
        "ndc_code",
        "issued_at",
        "status",
        "created_at",
        "updated_at",
    ],
    "lab_orders": [
        "lab_order_id",
        "encounter_id",
        "lab_test",
        "lab_test_type",
        "ordered_at",
        "status",
        "created_at",
        "updated_at",
    ],
    "lab_results": [
        "lab_result_id",
        "lab_order_id",
        "result_value",
        "abnormal_flag",
        "resulted_at",
        "created_at",
        "updated_at",
    ],
}
# bronze source table -> silver entity table
SOURCE_TO_SILVER = {
    "branches": "branch",
    "providers": "provider",
    "patients": "patient",
    "appointments": "appointment",
    "encounters": "encounter",
    "prescriptions": "prescription",
    "lab_orders": "lab_order",
    "lab_results": "lab_result",
}
# child -> [(fk column in the silver child, silver parent table, parent key)]
PARENTS = {
    "provider": [("branch_id", "branch", "branch_id")],
    "appointment": [
        ("patient_id", "patient", "patient_id"),
        ("provider_id", "provider", "provider_id"),
        ("branch_id", "branch", "branch_id"),
    ],
    "encounter": [("appointment_id", "appointment", "appointment_id")],
    "prescription": [("encounter_id", "encounter", "encounter_id")],
    "lab_order": [("encounter_id", "encounter", "encounter_id")],
    "lab_result": [("lab_order_id", "lab_order", "lab_order_id")],
}
SILVER_ORDER = ["branch", "provider", "patient", "appointment",
                "encounter", "prescription", "lab_order", "lab_result"]
# Required (NOT NULL) columns per silver entity: R004 when null.
REQUIRED = {
    "patient": [
        "patient_id",
        "first_name",
        "last_name",
        "birth_date",
        "sex",
        "city",
        "postal_code",
        "national_id_hash",
        "registered_on",
    ],
    "appointment": ["appointment_id", "patient_id", "provider_id", "branch_id", "scheduled_at", "status"],
    "provider": [
        "provider_id",
        "branch_id",
        "full_name",
        "medical_specialty",
        "license_code_hash",
        "hired_on",
        "status",
    ],
    "branch": ["branch_id", "branch_name", "city", "region", "facility_type", "opened_on", "is_active"],
    "encounter": ["encounter_id", "appointment_id", "patient_id", "provider_id", "started_at", "ended_at"],
    "prescription": ["prescription_id", "encounter_id", "drug_name_generic", "drug_name_brand", "issued_at", "status"],
    "lab_order": ["lab_order_id", "encounter_id", "lab_test", "lab_test_type", "ordered_at", "status"],
    "lab_result": ["lab_result_id", "lab_order_id", "result_value", "abnormal_flag", "resulted_at"],
}
SILVER_PK = {
    "branch": "branch_id",
    "provider": "provider_id",
    "patient": "patient_id",
    "appointment": "appointment_id",
    "encounter": "encounter_id",
    "prescription": "prescription_id",
    "lab_order": "lab_order_id",
    "lab_result": "lab_result_id",
}

ENVELOPE_COLS = [
    "change_id",
    "op",
    "source_table",
    "primary_key",
    "before_image",
    "after_image",
    "changed_at",
    "extracted_at",
    "batch_id",
    "source_file",
]


# ---------- type mappings ----------
def arrow_type(t: str) -> pa.DataType:
    m = re.fullmatch(r"decimal\((\d+),(\d+)\)", t)
    if m:
        return pa.decimal128(int(m[1]), int(m[2]))
    return {
        "string": pa.string(),
        "integer": pa.int32(),
        "bigint": pa.int64(),
        "boolean": pa.bool_(),
        "date": pa.date32(),
        "timestamp": pa.timestamp("us"),
        "json": pa.string(),
    }[t]


def arrow_schema(spec: TableSpec) -> pa.Schema:
    return pa.schema([pa.field(c.name, arrow_type(c.type), nullable=True) for c in spec.cols])


def pg_type(t: str) -> str:
    m = re.fullmatch(r"decimal\((\d+),(\d+)\)", t)
    if m:
        return f"numeric({m[1]},{m[2]})"
    return {
        "string": "text",
        "integer": "integer",
        "bigint": "bigint",
        "boolean": "boolean",
        "date": "date",
        "timestamp": "timestamp",
        "json": "jsonb",
    }[t]


def glue_type(t: str) -> str:
    return {"integer": "int", "json": "string"}.get(t, t)


def pg_ddl(spec: TableSpec, schema: str) -> str:
    cols = ",\n  ".join(
        f"{c.name} {pg_type(c.type)}{'' if c.null else ' NOT NULL'}" for c in spec.cols)
    pk = ", ".join(spec.key)
    return f"CREATE TABLE IF NOT EXISTS {schema}.{spec.name} (\n  {cols},\n  PRIMARY KEY ({pk})\n);"


def specs(layer: str) -> dict[str, TableSpec]:
    return SILVER if layer == "silver" else GOLD


@dataclass
class SpecIndex:
    by_layer: dict[str, dict[str, TableSpec]] = field(
        default_factory=lambda: {"silver": SILVER, "gold": GOLD})
