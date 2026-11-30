from __future__ import annotations

from collections import defaultdict
from datetime import datetime, time
from typing import Any

from ..db import olap, oltp, req
from ..errors import ExtractionError
from ..lake import Lake
from ..ledger import Ledger
from ..schemas import PARENTS, SOURCE_ORDER, SOURCE_TO_SILVER
from ..settings import Settings
from .snapshot import bronze_key, register_file

from ..generate import defects
from ..generate.rng import rng
from ..source.qa import write_ledger
from ..transform.rules import encounter_impossible

import random

# silver-table-name keyed FK map -> source-table-name keyed
_SILVER_TO_SRC = {v: k for k, v in SOURCE_TO_SILVER.items()}
# (child source table, fk column, parent source table)
FKS = [(_SILVER_TO_SRC[child], fk, _SILVER_TO_SRC[parent])
       for child, lst in PARENTS.items() for fk, parent, _ in lst]


def _envelope(row: dict[str, Any], batch_id: str, extracted: datetime) -> dict[str, Any]:
    return {
        "change_id": row["change_id"],
        "op": row["op"],
        "source_table": row["table_name"],
        "primary_key": row["pk_value"],
        "before_image": row["before_image"],
        "after_image": row["after_image"],
        "changed_at": row["changed_at"].isoformat(),
        "extracted_at": extracted.isoformat(),
        "batch_id": batch_id,
    }


def _descendants(events: list[dict], root: tuple[str, str]) -> set[tuple[str, str]]:
    """All (table, pk) below root in this batch, found through the FK values in insert after-images."""
    kids: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    for e in events:
        if e["op"] != "I":
            continue
        for child, fk, parent in FKS:
            if e["source_table"] == child and e["after_image"].get(fk) is not None:
                kids[(parent, str(e["after_image"][fk]))].add(
                    (child, e["primary_key"]))
    out: set[tuple[str, str]] = set()
    stack = [root]
    while stack:
        for k in kids.get(stack.pop(), ()):
            if k not in out:
                out.add(k)
                stack.append(k)
    return out


def _choose_deferrals(s: Settings, events: list[dict], r: random.Random) -> tuple[set[tuple[str, str]], list[dict]]:
    """A-D06: defer a few PATIENTS (all their events in this batch) so their appointments, and everything below them,
    arrive before their parent. Candidates whose subtree holds an impossible-vitals encounter are skipped (those rows are
    rejected for another reason and would break the ledger accounting)."""
    inserted = {(e["source_table"], e["primary_key"])
                for e in events if e["op"] == "I"}
    bad_enc = {
        x["primary_key"]
        for x in events
        if x["source_table"] == "encounters"
        and x["op"] == "I"
        and encounter_impossible(
            x["after_image"].get("heart_rate"),
            x["after_image"].get("blood_pressure"),
            x["after_image"].get("pain_level"),
        )
    }
    cands = []
    for pk in sorted({e["primary_key"] for e in events if e["source_table"] == "patients" and e["op"] == "I"}, key=int):
        desc = _descendants(events, ("patients", pk))
        if desc and not any(t == "encounters" and p in bad_enc for t, p in desc):
            cands.append((pk, desc))
    n_children = sum(
        1 for e in events if e["op"] == "I" and e["source_table"] != "patients")
    k = min(defects.count(s, n_children, 0.01, r), len(cands))
    chosen = r.sample(cands, k) if k else []
    deferred: set[tuple[str, str]] = set()
    ledger_rows: list[dict] = []
    for pk, desc in chosen:
        deferred.add(("patients", pk))
        for t, p in sorted(desc):
            if (t, p) in inserted:
                ledger_rows.append({"table_name": t, "primary_key": p, "detail": {
                                   "parent": f"patients:{pk}"}})
    return deferred, ledger_rows


def extract_changes(s: Settings, ledger: Ledger, day: int, batch_id: str) -> dict[str, Any]:
    lake, bucket = Lake(s), s.names.bucket("bronze")
    T = s.sim_date(day)
    extracted = datetime.combine(T, time(23, 59))
    found = {t: ledger.get_wm(f"extract#{t}") for t in SOURCE_ORDER}
    wms = {t: w for t, w in found.items() if w is not None}
    if len(wms) != len(SOURCE_ORDER):
        raise ExtractionError(
            "no watermark found: run 02_extract_snapshot.py first")
    deferred_prev = {
        t: set(map(int, wms[t].get("deferred_ids", []))) for t in SOURCE_ORDER}
    with oltp(s) as c:
        hi = req(c.execute(
            "SELECT COALESCE(max(change_id), 0) AS m FROM cdc.change_log").fetchone())["m"]
        lo = min(wms[t]["last_change_id"] for t in SOURCE_ORDER)
        rows = c.execute(
            "SELECT * FROM cdc.change_log WHERE change_id > %s AND change_id <= %s ORDER BY change_id", (
                lo, hi)
        ).fetchall()
        released_rows: list[dict] = []
        all_prev = sorted(set().union(*deferred_prev.values()))
        if all_prev:
            released_rows = c.execute(
                "SELECT * FROM cdc.change_log WHERE change_id = ANY(%s) ORDER BY change_id", (
                    all_prev,)
            ).fetchall()
    window = [r for r in rows if r["change_id"]
              > wms[r["table_name"]]["last_change_id"]]
    released = [r for r in released_rows if r["change_id"]
                in deferred_prev[r["table_name"]]]
    envelopes = [_envelope(r, batch_id, extracted) for r in window]

    qa_rows: list[dict[str, Any]] = []
    new_deferred: dict[str, list[int]] = {t: [] for t in SOURCE_ORDER}
    d6 = rng(s.seed, day, "defect:A-D06")
    # A-D06 needs a next day to release the parent in, so the last simulated day flushes instead of deferring
    if s.inject and envelopes and day < s.days_to_simulate:
        deferred, held_children = _choose_deferrals(
            s, [{**e, "op": e["op"]} for e in envelopes], d6)
        for e in list(envelopes):
            if (e["source_table"], e["primary_key"]) in deferred:
                new_deferred[e["source_table"]].append(e["change_id"])
                envelopes.remove(e)
        for h in held_children:
            qa_rows.append(
                {
                    "defect_id": "A-D06",
                    "sim_day": day,
                    "table_name": h["table_name"],
                    "primary_key": h["primary_key"],
                    "kind": "recoverable",
                    "detail": h["detail"],
                    "expected_outcome": "held_then_released",
                }
            )
    envelopes += [_envelope(r, batch_id, extracted) for r in released]
    envelopes.sort(key=lambda e: e["change_id"])
    n_deferred_new = sum(len(v) for v in new_deferred.values())

    by_table: dict[str, list[dict]] = defaultdict(list)
    for e in envelopes:
        by_table[e["source_table"]].append(e)

    d1, d2 = rng(s.seed, day, "defect:A-D01"), rng(s.seed, day, "defect:A-D02")
    split_table = None
    multi = [t for t in SOURCE_ORDER if len(by_table.get(t, [])) >= 2]
    if s.inject and multi and (d2.random() < 0.05 or s.defect_min_one):
        split_table = d2.choice(multi)
    dup_file_p = 0.02
    # (table, key, events) in landing order
    files: list[tuple[str, str, list[dict]]] = []
    n_events_duplicated = 0
    for t in SOURCE_ORDER:
        evs = by_table.get(t, [])
        if not evs:
            continue
        for ci in range(0, len(evs), s.extractor_batch_max_rows):
            chunk = evs[ci: ci + s.extractor_batch_max_rows]
            base = f"{batch_id}" if ci == 0 else f"{batch_id}.c{ci // s.extractor_batch_max_rows:02d}"
            if t == split_table and ci == 0:
                half = len(chunk) // 2
                a, b = chunk[:half], chunk[half:]
                ka, kb = bronze_key(t, T, f"{base}.a.ndjson"), bronze_key(
                    t, T, f"{base}.b.ndjson")
                # the second half lands FIRST
                files += [(t, kb, b), (t, ka, a)]
                qa_rows.append(
                    {
                        "defect_id": "A-D02",
                        "sim_day": day,
                        "table_name": t,
                        "primary_key": "*",
                        "kind": "recoverable",
                        "detail": {"files": [kb, ka], "first_a": a[0]["change_id"], "first_b": b[0]["change_id"]},
                        "expected_outcome": "ordered",
                    }
                )
            else:
                files.append((t, bronze_key(t, T, f"{base}.ndjson"), chunk))
    if s.inject and files:
        # A-D01: inside a batch (0.5% of events) and whole duplicate batches (2%); at least one of each in small profiles
        k_in = defects.count(s, sum(len(f[2]) for f in files), 0.005, d1)
        pool = [(i, j) for i, f in enumerate(files) for j in range(len(f[2]))]
        for i, j in d1.sample(pool, min(k_in, len(pool))):
            t, key, evs = files[i]
            evs.insert(j, dict(evs[j]))
            n_events_duplicated += 1
            qa_rows.append(
                {
                    "defect_id": "A-D01",
                    "sim_day": day,
                    "table_name": t,
                    "primary_key": evs[j]["primary_key"],
                    "kind": "removable",
                    "detail": {"mode": "in_batch", "file": key, "change_id": evs[j]["change_id"]},
                    "expected_outcome": "deduplicated",
                }
            )
        n_dupfiles = defects.count(s, len(files), dup_file_p, d1)
        for i in d1.sample(range(len(files)), min(n_dupfiles, len(files))):
            t, key, evs = files[i]
            rk = key.replace(".ndjson", ".retry.ndjson")
            files.append((t, rk, [dict(e) for e in evs]))
            qa_rows.append(
                {
                    "defect_id": "A-D01",
                    "sim_day": day,
                    "table_name": t,
                    "primary_key": "*",
                    "kind": "removable",
                    "detail": {"mode": "file", "file": rk, "of": key, "events": len(evs)},
                    "expected_outcome": "deduplicated",
                }
            )

    n_written = 0
    with olap(s) as oc:
        for t, key, evs in files:
            for e in evs:
                e["source_file"] = key
            lake.put_ndjson(bucket, key, evs)
            register_file(oc, s, key, t, batch_id, day, evs, False)
            n_written += len(evs)
        oc.commit()
    # the watermark moves only after every file is written (conditional write protects against concurrent runs)
    for t in SOURCE_ORDER:
        remaining = sorted(
            new_deferred[t] + [i for i in deferred_prev[t]
                               if i not in {r["change_id"] for r in released}]
        )
        ledger.put_wm(
            f"extract#{t}", hi, wms[t]["last_change_id"], deferred_ids=remaining, batch_id=batch_id)
    if qa_rows:
        with oltp(s) as c:
            write_ledger(c, qa_rows)
            c.commit()
    exp: dict[str, int] = defaultdict(int)
    for r in window:
        exp[r["table_name"]] += 1
    expected = {
        t: exp[t] - len(new_deferred[t]) + sum(1 for r in released if r["table_name"] == t) for t in SOURCE_ORDER
    }
    return {
        "envelopes": envelopes,
        "expected_by_table": expected,
        "changes": len(envelopes),
        "files": len(files),
        "watermark": hi,
        "deferred_new": n_deferred_new,
        "released": len(released),
        "events_duplicated": n_events_duplicated,
        "window_rows": len(window),
        "by_table": {t: len(v) for t, v in by_table.items()},
    }
