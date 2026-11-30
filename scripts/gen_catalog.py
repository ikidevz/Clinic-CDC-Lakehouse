"""Generate terraform/modules/catalog/tables.json (Glue table definitions for bronze, silver and gold) from the table specs in
src/clinic/schemas.py, so Terraform, the Parquet schemas and the PostgreSQL DDL come from one source. Run after changing a spec;
tests/unit/test_schemas.py fails if the committed file is stale."""

import json
import tomllib
from pathlib import Path

from src.schemas import GOLD, SILVER, SOURCE_ORDER, glue_type

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "terraform" / "modules" / "catalog" / "tables.json"


def _meta() -> dict[tuple[str, str, str], dict]:
    reg = tomllib.loads((ROOT / "config" / "registry" /
                        "table_registry.toml").read_text())["table"]
    return {
        (r["layer"], r["scope"], r["table"]): {
            "owner_role": r["owner_role"],
            "steward": r["steward"],
            "contains_pii": str(r["contains_pii"]).lower(),
            "grain": r["grain"],
        }
        for r in reg
    }


def build() -> list[dict]:
    tables = []
    meta = _meta()
    env_cols = [
        ("change_id", "bigint"),
        ("op", "string"),
        ("source_table", "string"),
        ("primary_key", "string"),
        ("before_image", "string"),
        ("after_image", "string"),
        ("changed_at", "string"),
        ("extracted_at", "string"),
        ("batch_id", "string"),
        ("source_file", "string"),
    ]
    for t in SOURCE_ORDER:
        tables.append(
            {
                "layer": "bronze",
                "scope": "clinic_ops",
                "table": t,
                "format": "json",
                "location": f"clinic_ops/{t}/",
                "columns": [{"name": n, "type": ty} for n, ty in env_cols],
                "partition_keys": [{"name": "ingest_date", "type": "string"}],
            }
        )
    for specs in (SILVER, GOLD):
        for n, sp in specs.items():
            part = sp.partition
            tables.append(
                {
                    "layer": sp.layer,
                    "scope": sp.schema_key,
                    "table": n,
                    "format": "parquet",
                    "location": f"{sp.schema_key}/{n}/",
                    "columns": [{"name": c.name, "type": glue_type(c.type)} for c in sp.cols if c.name != part],
                    "partition_keys": [{"name": part, "type": glue_type(sp.col(part).type)}] if part else [],
                }
            )
    for t in tables:
        t["parameters"] = meta[(t["layer"], t["scope"], t["table"])]
    return tables


if __name__ == "__main__":
    OUT.write_text(json.dumps(build(), indent=2) + "\n")
    print(f"wrote {OUT} ({len(build())} tables)")
