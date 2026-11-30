from __future__ import annotations

from typing import Any

from ..schemas import SOURCE_PK

DMS_OPS = {"load": "S", "insert": "I", "update": "U", "delete": "D"}
CANON_OPS = {v: k for k, v in DMS_OPS.items()}


def dms_to_canonical(r: dict[str, Any]) -> dict[str, Any]:
    md, data = r["metadata"], r["data"]
    op = DMS_OPS[md["operation"]]
    table = md["table-name"]
    return {
        "change_id": int(md["stream-position"]),
        "op": op,
        "source_table": table,
        "primary_key": str(data[SOURCE_PK[table]]),
        "before_image": data if op == "D" else None,
        "after_image": None if op == "D" else data,
        "changed_at": md["timestamp"],
        "extracted_at": md["extraction-time"],
        "batch_id": md["batch"],
        "source_file": r.get("_file", ""),
    }


def canonical_to_dms(e: dict[str, Any]) -> dict[str, Any]:
    """Render a canonical bronze event in the second source shape (used by the drill fixture)."""
    data = e["before_image"] if e["op"] == "D" else e["after_image"]
    return {
        "data": data,
        "metadata": {
            "timestamp": e["changed_at"],
            "record-type": "data",
            "operation": CANON_OPS[e["op"]],
            "schema-name": "clinic_ops",
            "table-name": e["source_table"],
            "stream-position": str(e["change_id"]),
            "extraction-time": e["extracted_at"],
            "batch": e["batch_id"],
        },
    }


def normalize(source: str, rows: list[dict[str, Any]], file_key: str) -> list[dict[str, Any]]:
    if source == "clinic_ops":
        out = rows
    elif source == "clinic_ops_dms":
        out = [dms_to_canonical(r) for r in rows]
    else:
        raise ValueError(f"no adapter for source system {source}")
    for r in out:
        r["source_file"] = file_key
    return out
