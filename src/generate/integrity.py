from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta
from typing import Any

from ..profiles import (
    BRANCH_WEIGHTS,
    COMPLETE_RATE,
    HOUR_WEIGHTS,
    LAB_PER_ENCOUNTER,
    RX_PER_ENCOUNTER
)
from ..settings import Settings
from . import defects, factory, vocab
from .rng import rng

import random

WEEKDAY_WEIGHT = [1, 1, 1, 1, 1, 0.5, 0.1]


def sched_time(r: random.Random, d: date, earliest: datetime | None = None) -> datetime:
    hours = list(HOUR_WEIGHTS)
    h = r.choices(hours, weights=[HOUR_WEIGHTS[x] for x in hours])[0]
    dt = datetime.combine(d, time(h, r.choice([0, 15, 30, 45])))
    if earliest and dt <= earliest:  # same-day appointment must be after creation
        nxt = (earliest + timedelta(minutes=60)
               ).replace(second=0, microsecond=0)
        nxt = nxt.replace(minute=(nxt.minute // 15) * 15)
        dt = nxt if nxt.hour <= 18 else datetime.combine(
            d + timedelta(days=1), time(8, 0))
    return dt


def duration_minutes(r: random.Random) -> int:
    return round(r.triangular(10, 45, 12))  # mean about 22


def pick_provider(r: random.Random, providers_by_branch: dict[int, list[int]], branch_id: int) -> int:
    return r.choice(providers_by_branch[branch_id])


def allocate_providers(total: int, branches: list[dict]) -> list[int]:
    w = [b["weight"] for b in branches]
    tot = sum(w)
    counts = [max(2, int(total * x / tot)) for x in w]
    i = 0
    while sum(counts) < total:
        counts[i % len(counts)] += 1
        i += 1
    return counts


def rx_status(r: random.Random) -> str:
    return r.choices(vocab.RX_STATUS, weights=[0.35, 0.60, 0.05])[0]


def build_initial(s: Settings) -> dict[str, Any]:
    """Returns {'tables': {name: [rows with ids]}, 'ledger': [...], 'canaries': [...]}."""
    sc, d0 = s.scale, s.start_date
    r = rng(s.seed, 0, "initial")
    t0 = datetime.combine(d0, time(0, 0))
    out: dict[str, list[dict]] = {k: [] for k in vocab_tables()}
    ledger: list[dict] = []
    canaries: list[dict] = []

    # ---- branches ----
    bs = factory.branch_rows(s)
    for i, b in enumerate(bs):
        opened = date(2012, 1, 1) + timedelta(days=r.randint(0, 365 * 12))
        out["branches"].append(
            {
                "branch_id": i + 1,
                "branch_name": b["branch_name"],
                "city": b["city"],
                "region": b["region"],
                "facility_type": vocab.FACILITY_TYPES[0] if i == 0 else vocab.FACILITY_TYPES[1 + (i % 2)],
                "opened_on": opened,
                "is_active": True,
                "created_at": datetime.combine(opened, time(8, 0)),
                "updated_at": datetime.combine(opened, time(8, 0)),
            }
        )
    branch_of_city = {b["city"]: b["branch_id"] for b in out["branches"]}

    # ---- providers ----
    counts = allocate_providers(sc.providers, bs)
    core = factory.provider_core(s, sum(counts))
    pid, k = 0, 0
    providers_by_branch: dict[int, list[int]] = defaultdict(list)
    for bi, n in enumerate(counts):
        for _ in range(n):
            pid += 1
            c = core[k]
            k += 1
            status = r.choices(vocab.PROVIDER_STATUS,
                               weights=[0.90, 0.06, 0.04])[0]
            hired = date(2010, 1, 1) + timedelta(days=r.randint(0, 365 * 15))
            out["providers"].append(
                {
                    "provider_id": pid,
                    "branch_id": bi + 1,
                    "full_name": c["full_name"],
                    "medical_specialty": c["medical_specialty"],
                    "license_code": c["license_code"],
                    "hired_on": hired,
                    "status": status,
                    "created_at": datetime.combine(hired, time(9, 0)),
                    "updated_at": datetime.combine(hired, time(9, 0)),
                }
            )
            if status == "active":
                providers_by_branch[bi + 1].append(pid)
    for bi in range(len(bs)):  # every branch needs at least one active provider
        if not providers_by_branch[bi + 1]:
            p = next(p for p in out["providers"] if p["branch_id"] == bi + 1)
            p["status"] = "active"
            providers_by_branch[bi + 1].append(p["provider_id"])

    # ---- patients (registered_on is fixed after appointments exist) ----
    pcore = factory.patient_core(s, sc.patients, d0, 0)
    patients = []
    for i, c in enumerate(pcore):
        c["patient_id"] = i + 1
        patients.append(c)

    # ---- appointments ----
    acore = factory.appointment_core(s, sc.appointments, 0)
    offsets = list(range(-30, 7))
    ow = [WEEKDAY_WEIGHT[(d0 + timedelta(days=o)).weekday()] for o in offsets]
    bw = [b["weight"] for b in bs]
    appts: list[dict] = []
    for i in range(sc.appointments):
        p = patients[r.randrange(len(patients))]
        home = branch_of_city[p["city"]]
        branch_id = home if r.random() < 0.85 else r.choices(
            range(1, len(bs) + 1), weights=bw)[0]
        sched = sched_time(
            r, d0 + timedelta(days=r.choices(offsets, weights=ow)[0]))
        if r.random() < 0.80:
            created = sched - \
                timedelta(days=r.randint(1, 14), hours=r.randint(0, 8))
        else:
            created = sched - timedelta(hours=r.randint(1, 30))
        if created >= t0:  # an appointment that already exists at 00:00 on day 1 was created before it
            created = t0 - timedelta(hours=r.randint(1, 72))
        past = sched < t0
        status = "scheduled"
        checked = None
        if past:
            status = "completed" if r.random() < COMPLETE_RATE else "no_show"
        if status == "completed":
            checked = max(created + timedelta(minutes=1),
                          sched - timedelta(minutes=r.randint(0, 10)))
        appts.append(
            {
                "appointment_id": i + 1,
                "patient_id": p["patient_id"],
                "provider_id": pick_provider(r, providers_by_branch, branch_id),
                "branch_id": branch_id,
                "scheduled_at": sched,
                "status": status,
                "triage_level": acore[i]["triage_level"],
                "reason": acore[i]["reason"],
                "checked_in_at": checked,
                "created_at": created,
                "updated_at": created,
            }
        )
    first_created: dict[int, datetime] = {}
    for a in appts:
        seen = first_created.get(a["patient_id"])
        if seen is None or a["created_at"] < seen:
            first_created[a["patient_id"]] = a["created_at"]
    for p in patients:
        fc = first_created.get(p["patient_id"])
        reg = (fc.date() - timedelta(days=r.randint(0, 400))
               ) if fc else d0 - timedelta(days=r.randint(1, 900))
        p["registered_on"] = reg
        p["created_at"] = datetime.combine(reg, time(9, r.randint(0, 59)))
        p["updated_at"] = p["created_at"]
    out["patients"] = patients

    # ---- encounters, prescriptions, lab orders, lab results (parents before children) ----
    completed = [a for a in appts if a["status"] == "completed"]
    ecore = factory.encounter_core(s, len(completed), 0)
    n_pii = defects.count(s, len(completed), 0.04,
                          rng(s.seed, 0, "defect:A-D10"))
    n_canary = 1 if (s.inject and completed) else 0
    pii_at = (
        set(
            rng(s.seed, 0, "defect:A-D10:pick").sample(range(len(completed)),
                                                       min(len(completed), n_pii + 2 * n_canary))
        )
        if completed
        else set()
    )
    pii_list = sorted(pii_at)
    eid = 0
    rxc = factory.rx_core(s, int(len(completed) * 1.2) + 5, 0)
    labc = factory.lab_core(s, int(len(completed) * 0.8) + 5, 0)
    resc = factory.result_core(s, int(len(completed) * 0.8) + 5, 0)
    rxi = labi = 0
    rid = loid = lrid = 0
    cn = 0
    for idx, a in enumerate(completed):
        eid += 1  # noqa: SIM113  (explicit id counter: ids are assigned in generation order)
        started = a["checked_in_at"] + timedelta(minutes=r.randint(5, 40))
        ended = started + timedelta(minutes=duration_minutes(r))
        e = {
            "encounter_id": eid,
            "appointment_id": a["appointment_id"],
            "patient_id": a["patient_id"],
            "provider_id": a["provider_id"],
            "started_at": started,
            "ended_at": ended,
            **ecore[idx],
            "created_at": started,
            "updated_at": ended,
        }
        if idx in pii_at:
            pos = pii_list.index(idx)
            if pos < n_canary * 2:
                cn += 1
                kind = "canary_email" if pos % 2 == 0 else "canary_phone"
                note, cid, val = defects.pii_note(kind, cn, r)
                canaries.append(
                    {
                        "canary": cid,
                        "kind": kind,
                        "value": val,
                        "table_name": "encounters",
                        "primary_key": str(eid),
                        "sim_day": 0,
                    }
                )
                ledger.append(
                    {
                        "defect_id": "A-D10",
                        "sim_day": 0,
                        "table_name": "encounters",
                        "primary_key": str(eid),
                        "kind": "recoverable",
                        "detail": {"canary": cid, "shape": kind},
                        "expected_outcome": "masked",
                    }
                )
            else:
                note, _, val = defects.pii_note(
                    r.choice(["phone", "email"]), 0, r)
                ledger.append(
                    {
                        "defect_id": "A-D10",
                        "sim_day": 0,
                        "table_name": "encounters",
                        "primary_key": str(eid),
                        "kind": "recoverable",
                        "detail": {"shape": "pii"},
                        "expected_outcome": "masked",
                    }
                )
            e["clinical_note"] = note
        out["encounters"].append(e)
        a["updated_at"] = ended
        for _ in range(r.choices(RX_PER_ENCOUNTER[0], weights=RX_PER_ENCOUNTER[1])[0]):
            rid += 1
            c = rxc[rxi % len(rxc)]
            rxi += 1
            iss = ended + timedelta(minutes=r.randint(0, 5))
            out["prescriptions"].append(
                {
                    "prescription_id": rid,
                    "encounter_id": eid,
                    **c,
                    "issued_at": iss,
                    "status": rx_status(r),
                    "created_at": iss,
                    "updated_at": iss,
                }
            )
        for _ in range(r.choices(LAB_PER_ENCOUNTER[0], weights=LAB_PER_ENCOUNTER[1])[0]):
            loid += 1
            c = labc[labi % len(labc)]
            labi += 1
            ordered = started + timedelta(minutes=r.randint(5, 20))
            ta = factory.lab_turnaround_hours(s, loid)
            due = ordered + timedelta(hours=ta)
            if factory.lab_cancelled(s, loid):
                status = "cancelled"
            elif due <= t0:
                status = "resulted"
            else:
                status = r.choice(["ordered", "collected"])
            out["lab_orders"].append(
                {
                    "lab_order_id": loid,
                    "encounter_id": eid,
                    **c,
                    "ordered_at": ordered,
                    "status": status,
                    "created_at": ordered,
                    "updated_at": due if status == "resulted" else ordered,
                }
            )
            if status == "resulted":
                lrid += 1
                out["lab_results"].append(
                    {
                        "lab_result_id": lrid,
                        "lab_order_id": loid,
                        "result_value": resc[(lrid - 1) % len(resc)]["result_value"],
                        "abnormal_flag": r.random() < 0.15,
                        "resulted_at": due,
                        "created_at": due,
                        "updated_at": due,
                    }
                )
    out["appointments"] = appts
    return {"tables": out, "ledger": ledger, "canaries": canaries}


def vocab_tables() -> list[str]:
    from ..schemas import SOURCE_ORDER

    return SOURCE_ORDER
