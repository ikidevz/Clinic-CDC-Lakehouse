from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta
from typing import Any

from ..db import Conn, req
from ..generate import defects, factory, vocab
from ..generate.integrity import duration_minutes, rx_status, sched_time
from ..generate.rng import rng
from ..profiles import COMPLETE_RATE, LAB_PER_ENCOUNTER, RX_PER_ENCOUNTER
from ..settings import Settings
from .qa import write_canaries, write_ledger

import random


def _at(c: Conn, ts: datetime) -> None:
    c.execute("SELECT set_config('clinic.sim_now', %s, true)",
              (ts.isoformat(sep=" "),))


def _insert(c: Conn, table: str, row: dict[str, Any], pk: str, ts: datetime) -> int:
    _at(c, ts)
    cols = list(row)
    sql = f"INSERT INTO clinic_ops.{table} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) RETURNING {pk}"
    return req(c.execute(sql, [row[k] for k in cols]).fetchone())[pk]


def _update(c: Conn, table: str, pk: str, pk_val: int, sets: dict[str, Any], ts: datetime) -> None:
    _at(c, ts)
    c.execute(
        f"UPDATE clinic_ops.{table} SET {', '.join(f'{k}=%s' for k in sets)} WHERE {
            pk}=%s", [*sets.values(), pk_val]
    )


def _rand_time(r: random.Random, d: date, lo: int = 8, hi: int = 17) -> datetime:
    return datetime.combine(d, time(r.randint(lo, hi), r.randint(0, 59), r.randint(0, 59)))


def _has_language(c: Conn) -> bool:
    return bool(
        c.execute(
            "SELECT 1 FROM information_schema.columns WHERE table_schema='clinic_ops' "
            "AND table_name='patients' AND column_name='language'"
        ).fetchone()
    )


def simulate_day(s: Settings, c: Conn, day: int) -> dict[str, int]:
    sc, T = s.scale, s.sim_date(day)
    day_start, day_end = datetime.combine(
        T, time(0)), datetime.combine(T + timedelta(days=1), time(0))
    ledger: list[dict[str, Any]] = []
    canaries: list[dict[str, Any]] = []
    counts: dict[str, int] = defaultdict(int)

    def led(defect: str, table: str, pk: Any, kind: str, outcome: str, **detail: Any) -> None:
        ledger.append(
            {
                "defect_id": defect,
                "sim_day": day,
                "table_name": table,
                "primary_key": pk,
                "kind": kind,
                "detail": detail,
                "expected_outcome": outcome,
            }
        )

    # ---- A-D05: schema evolution on day 4 (workload event, always on) ----
    if day == 4 and not _has_language(c):
        c.execute("ALTER TABLE clinic_ops.patients ADD COLUMN language text")
        c.commit()
        led("A-D05", "patients", "*", "recoverable",
            "drift_event", column="language", type="text")
        counts["schema_changes"] += 1
    with_lang = _has_language(c)

    # ---- 1. new patients (+ A-D08 duplicates) ----
    r = rng(s.seed, day, "sim:patients")
    rd = rng(s.seed, day, "defect:A-D08")
    n_new = sc.daily_new_patients
    n_dup = min(defects.count(s, n_new, 0.015, rd), n_new)
    core = factory.patient_core(s, n_new + n_dup, T, day)
    existing = [
        x["patient_id"]
        for x in c.execute(
            "SELECT patient_id FROM clinic_ops.patients WHERE phone IS NOT NULL ORDER BY patient_id"
        ).fetchall()
    ]
    dup_src = rd.sample(existing, min(
        n_dup, len(existing))) if existing else []
    new_patients: list[int] = []
    for i in range(n_new):
        row = dict(core[i])
        dup_of = None
        if i < len(dup_src):  # the first n_dup new rows are re-registrations of existing people
            base = req(c.execute(
                "SELECT * FROM clinic_ops.patients WHERE patient_id=%s", (dup_src[i],)).fetchone())
            fresh_row = core[n_new + i]
            v, variant = defects.duplicate_variant(base, rd)
            row.update(
                {
                    "first_name": v["first_name"],
                    "last_name": v["last_name"],
                    "birth_date": base["birth_date"],
                    "sex": base["sex"],
                    "phone": v["phone"],
                    "city": base["city"],
                    "postal_code": base["postal_code"],
                    "blood_type": base["blood_type"],
                    "insurance_plan": base["insurance_plan"],
                    "national_id": fresh_row["national_id"],
                    "email_address": fresh_row["email_address"],
                }
            )
            dup_of = (dup_src[i], variant)
        ts = _rand_time(r, T)
        row.update({"registered_on": T, "created_at": ts, "updated_at": ts})
        if with_lang:
            row["language"] = r.choice(vocab.LANGUAGES)
        pid = _insert(c, "patients", row, "patient_id", ts)
        new_patients.append(pid)
        if dup_of:
            led("A-D08", "patients", pid, "recoverable", "matched",
                duplicate_of=dup_of[0], variant=dup_of[1])
    c.commit()
    counts["new_patients"] = n_new

    # ---- 2. new appointments ----
    r = rng(s.seed, day, "sim:appts")
    pats = c.execute(
        "SELECT patient_id, city FROM clinic_ops.patients ORDER BY patient_id").fetchall()
    branches = c.execute(
        "SELECT branch_id, city, region FROM clinic_ops.branches ORDER BY branch_id").fetchall()
    branch_of_city = {b["city"]: b["branch_id"] for b in branches}
    bweights = [b["weight"] for b in factory.branch_rows(s)]
    provs: dict[int, list[int]] = defaultdict(list)
    for p in c.execute(
        "SELECT provider_id, branch_id FROM clinic_ops.providers WHERE status='active' ORDER BY provider_id"
    ):
        provs[p["branch_id"]].append(p["provider_id"])
    acore = factory.appointment_core(s, sc.daily_new_appointments, day)
    for i in range(sc.daily_new_appointments):
        p = pats[r.randrange(len(pats))]
        home = branch_of_city[p["city"]]
        bid = home if r.random() < 0.85 else r.choices(
            [b["branch_id"] for b in branches], weights=bweights)[0]
        created = _rand_time(r, T, 8, 16)
        if r.random() < 0.80:
            d = T + timedelta(days=r.randint(1, 14))
            sched = sched_time(r, d)
        else:
            d = T + timedelta(days=r.randint(0, 1))
            sched = sched_time(r, d, earliest=created if d == T else None)
        _insert(
            c,
            "appointments",
            {
                "patient_id": p["patient_id"],
                "provider_id": r.choice(provs[bid]),
                "branch_id": bid,
                "scheduled_at": sched,
                "status": "scheduled",
                "triage_level": acore[i]["triage_level"],
                "reason": acore[i]["reason"],
                "checked_in_at": None,
                "created_at": created,
                "updated_at": created,
            },
            "appointment_id",
            created,
        )
    c.commit()
    counts["new_appointments"] = sc.daily_new_appointments

    # ---- 3. the day's appointments: check-in, then completed (encounter, prescriptions, lab orders) or no-show ----
    r = rng(s.seed, day, "sim:status")
    todays = c.execute(
        "SELECT appointment_id, patient_id, provider_id, scheduled_at, created_at FROM clinic_ops.appointments "
        "WHERE scheduled_at >= %s AND scheduled_at < %s AND status='scheduled' ORDER BY appointment_id",
        (day_start, day_end),
    ).fetchall()
    outcomes = [r.random() < COMPLETE_RATE for _ in todays]
    n_done = sum(outcomes)
    ecore = factory.encounter_core(s, n_done, day)
    rx_pool = factory.rx_core(s, n_done * 2 + 3, day)
    lab_pool = factory.lab_core(s, n_done + 3, day)
    # defect selections (A-D07 impossible values, A-D10 PII in notes)
    d7 = rng(s.seed, day, "defect:A-D07")
    d10 = rng(s.seed, day, "defect:A-D10")
    bad_vitals = set(d7.sample(range(n_done), defects.count(
        s, n_done, 0.002, d7))) if n_done else set()
    n_pii = defects.count(s, n_done, 0.04, d10)
    pii_idx = d10.sample(range(n_done), min(
        n_done, n_pii + 2)) if n_done and s.inject else []
    ncan = req(
        c.execute("SELECT count(*) AS n FROM qa.canary_registry").fetchone())["n"]
    k = rxi = labi = 0
    n_updates = 0
    for a, done in zip(todays, outcomes):
        aid = a["appointment_id"]
        sched = a["scheduled_at"]
        if not done:
            ts = sched + timedelta(minutes=60)
            _update(c, "appointments", "appointment_id", aid, {
                    "status": "no_show", "updated_at": ts}, ts)
            n_updates += 1
            continue
        checked = max(a["created_at"] + timedelta(minutes=1),
                      sched - timedelta(minutes=r.randint(0, 10)))
        _update(
            c,
            "appointments",
            "appointment_id",
            aid,
            {"status": "checked_in", "checked_in_at": checked, "updated_at": checked},
            checked,
        )
        started = checked + timedelta(minutes=r.randint(5, 40))
        ended = started + timedelta(minutes=duration_minutes(r))
        e = {
            "appointment_id": aid,
            "patient_id": a["patient_id"],
            "provider_id": a["provider_id"],
            "started_at": started,
            "ended_at": ended,
            **ecore[k],
            "created_at": started,
            "updated_at": ended,
        }
        broken = k in bad_vitals
        if broken:
            mut = d7.choice(["hr0", "hr300", "pain"])
            if mut == "hr0":
                e["heart_rate"] = "0 bpm"
            elif mut == "hr300":
                e["heart_rate"] = f"{d7.randint(301, 400)} bpm"
            else:
                e["pain_level"] = d7.choice([11, 12, 15, -2])
        if k in pii_idx:
            pos = pii_idx.index(k)
            if pos < 2 and s.inject:
                ncan += 1
                kind = "canary_email" if pos == 0 else "canary_phone"
                note, cid, val = defects.pii_note(kind, ncan, d10)
                e["clinical_note"] = note
                canaries.append(
                    {
                        "canary": cid,
                        "kind": kind,
                        "value": val,
                        "table_name": "encounters",
                        "primary_key": "",
                        "sim_day": day,
                    }
                )
            else:
                note, _, _ = defects.pii_note(
                    d10.choice(["phone", "email"]), 0, d10)
                e["clinical_note"] = note
        eid = _insert(c, "encounters", e, "encounter_id", started)
        _update(c, "appointments", "appointment_id", aid, {
                "status": "completed", "updated_at": ended}, ended)
        n_updates += 2
        if k in pii_idx:
            kk = pii_idx.index(k)
            if kk < 2:
                canaries[-1]["primary_key"] = str(eid)
            led(
                "A-D10",
                "encounters",
                eid,
                "recoverable",
                "masked",
                canary=canaries[-1]["canary"] if (kk <
                                                  2 and canaries) else None,
            )
        if broken:
            led(
                "A-D07",
                "encounters",
                eid,
                "irrecoverable",
                "rejected:R001_IMPOSSIBLE_VALUE",
                heart_rate=e["heart_rate"],
                pain_level=e["pain_level"],
            )
            k += 1
            # no children for an impossible-vitals encounter (keeps the ledger accounting exact)
            continue
        k += 1
        for _ in range(r.choices(RX_PER_ENCOUNTER[0], weights=RX_PER_ENCOUNTER[1])[0]):
            iss = ended + timedelta(minutes=r.randint(0, 5))
            _insert(
                c,
                "prescriptions",
                {
                    "encounter_id": eid,
                    **rx_pool[rxi % len(rx_pool)],
                    "issued_at": iss,
                    "status": rx_status(r),
                    "created_at": iss,
                    "updated_at": iss,
                },
                "prescription_id",
                iss,
            )
            rxi += 1
        for _ in range(r.choices(LAB_PER_ENCOUNTER[0], weights=LAB_PER_ENCOUNTER[1])[0]):
            ordered = started + timedelta(minutes=r.randint(5, 20))
            loid = _insert(
                c,
                "lab_orders",
                {
                    "encounter_id": eid,
                    **lab_pool[labi % len(lab_pool)],
                    "ordered_at": ordered,
                    "status": "ordered",
                    "created_at": ordered,
                    "updated_at": ordered,
                },
                "lab_order_id",
                ordered,
            )
            labi += 1
            if factory.lab_cancelled(s, loid):
                _update(c, "lab_orders", "lab_order_id", loid, {
                        "status": "cancelled", "updated_at": ordered}, ordered)
    c.commit()
    write_canaries(c, [x for x in canaries if x["primary_key"]])
    c.commit()
    counts["status_updates"] = n_updates
    counts["encounters"] = n_done

    # ---- 4. lab results for orders whose turnaround ends today ----
    r = rng(s.seed, day, "sim:results")
    pending = c.execute(
        "SELECT lab_order_id, ordered_at FROM clinic_ops.lab_orders WHERE status IN ('ordered','collected') "
        "ORDER BY lab_order_id"
    ).fetchall()
    due = [(o, o["ordered_at"] + timedelta(hours=factory.lab_turnaround_hours(s,
            o["lab_order_id"]))) for o in pending]
    due = [(o, d) for o, d in due if d < day_end]
    rcore = factory.result_core(s, len(due), day)
    for i, (o, d) in enumerate(due):
        d = max(d, day_start)
        _insert(
            c,
            "lab_results",
            {
                "lab_order_id": o["lab_order_id"],
                "result_value": rcore[i]["result_value"],
                "abnormal_flag": r.random() < 0.15,
                "resulted_at": d,
                "created_at": d,
                "updated_at": d,
            },
            "lab_result_id",
            d,
        )
        _update(c, "lab_orders", "lab_order_id", o["lab_order_id"], {
                "status": "resulted", "updated_at": d}, d)
    c.commit()
    counts["lab_results"] = len(due)

    # ---- 5. cancellations (hard deletes of appointments that never had an encounter) ----
    r = rng(s.seed, day, "sim:cancel")
    cands = [
        x["appointment_id"]
        for x in c.execute(
            "SELECT appointment_id FROM clinic_ops.appointments WHERE status='scheduled' AND scheduled_at >= %s "
            "ORDER BY appointment_id",
            (day_end,),
        ).fetchall()
    ]
    for aid in r.sample(cands, min(sc.daily_cancellations, len(cands))):
        ts = _rand_time(r, T)
        _at(c, ts)
        c.execute(
            "DELETE FROM clinic_ops.appointments WHERE appointment_id=%s", (aid,))
        led("A-D04", "appointments", aid, "removable", "soft_deleted")
        counts["cancellations"] += 1
    c.commit()

    # ---- 6. contact updates ----
    r = rng(s.seed, day, "sim:contact")
    allp = [
        x["patient_id"] for x in c.execute("SELECT patient_id FROM clinic_ops.patients ORDER BY patient_id").fetchall()
    ]
    chosen = r.sample(allp, min(sc.daily_contact_updates, len(allp)))
    cities, w = factory.city_weights(s)
    updated: list[tuple[str, int]] = []
    fresh = factory.patient_core(s, len(chosen) + 1, T, day + 1000)
    plans = [x["plan"] for x in [{"plan": v}
                                 for v in vocab.frozen("health_insurance_plan")]]
    for i, pid in enumerate(chosen):
        ts = _rand_time(r, T)
        what = r.choices(["phone", "street", "city", "insurance"], weights=[
                         0.4, 0.2, 0.2, 0.2])[0]
        if what == "phone":
            sets = {"phone": fresh[i]["phone"]}
        elif what == "street":
            sets = {"street_address": fresh[i]["street_address"]}
        elif what == "city":
            cty = r.choices(cities, weights=w)[0]
            sets = {
                "city": cty,
                "postal_code": next(b["postal_code"] for b in factory.branch_rows(s) if b["city"] == cty),
            }
        else:
            sets = {"insurance_plan": r.choice([*plans, None])}
        _update(c, "patients", "patient_id", pid,
                {**sets, "updated_at": ts}, ts)
        updated.append(("patients", pid))
        counts["contact_updates"] += 1
    c.commit()

    # ---- 7. A-D03 late updates on rows 10 to 14 days old (workload event; always on) ----
    r = rng(s.seed, day, "sim:late")
    lo, hi = datetime.combine(
        T - timedelta(days=14), time(0)), datetime.combine(T - timedelta(days=9), time(0))
    appt_c = c.execute(
        "SELECT a.appointment_id, a.checked_in_at, a.created_at, a.reason, e.started_at FROM clinic_ops.appointments a "
        "JOIN clinic_ops.encounters e USING (appointment_id) WHERE a.scheduled_at >= %s AND a.scheduled_at < %s "
        "AND a.status='completed' ORDER BY a.appointment_id",
        (lo, hi),
    ).fetchall()
    pat_c = c.execute(
        "SELECT patient_id FROM clinic_ops.patients WHERE registered_on >= %s AND registered_on < %s "
        "ORDER BY patient_id",
        (lo.date(), hi.date()),
    ).fetchall()
    for i in range(sc.daily_late_updates):
        ts = _rand_time(r, T)
        if i % 2 == 0 and appt_c:
            a = appt_c.pop(r.randrange(len(appt_c)))
            for _ in range(20):  # keep check-in 5..40 minutes before the encounter started
                new = a["checked_in_at"] + \
                    timedelta(minutes=r.choice([-4, -3, -2, 2, 3, 4]))
                gap = (a["started_at"] - new).total_seconds() / 60
                if 5 <= gap <= 40 and new > a["created_at"]:
                    break
            else:
                new = a["checked_in_at"]
            _update(
                c,
                "appointments",
                "appointment_id",
                a["appointment_id"],
                {"checked_in_at": new,
                    "reason": f"{a['reason']} [corrected]", "updated_at": ts},
                ts,
            )
            led("A-D03", "appointments", a["appointment_id"],
                "recoverable", "restated", gold_table="fct_appointment")
            updated.append(("appointments", a["appointment_id"]))
            counts["late_updates"] += 1
        elif pat_c:
            p = pat_c.pop(r.randrange(len(pat_c)))
            _update(c, "patients", "patient_id", p["patient_id"], {
                    "phone": fresh[-1]["phone"], "updated_at": ts}, ts)
            led("A-D03", "patients", p["patient_id"],
                "recoverable", "restated")
            updated.append(("patients", p["patient_id"]))
            counts["late_updates"] += 1
    c.commit()

    # ---- 8. A-D09 clock skew: 3% of today's updates get an updated_at that is off by 5 min to 2 h ----
    d9 = rng(s.seed, day, "defect:A-D09")
    skew_pool = updated + [("appointments", a["appointment_id"])
                           for a in todays[: max(1, len(todays) // 2)]]
    for table, pk in d9.sample(skew_pool, min(len(skew_pool), defects.count(s, n_updates + len(updated), 0.03, d9))):
        col = "patient_id" if table == "patients" else "appointment_id"
        # after the day's other events: changed_at stays monotone per row
        ts = datetime.combine(T, time(23, 30))
        off = timedelta(minutes=d9.choice([-1, 1]) * d9.randint(5, 120))
        _at(c, ts)
        c.execute(
            f"UPDATE clinic_ops.{table} SET updated_at = updated_at + %s WHERE {col}=%s", (off, pk))
        led("A-D09", table, pk, "recoverable", "ordered",
            skew_minutes=off.total_seconds() / 60)
    c.commit()

    write_ledger(c, ledger)
    c.commit()
    return dict(counts)


def describe(day: int, T: date, counts: dict[str, int]) -> str:
    return (
        f"Day {day} ({T}): {counts.get('new_patients', 0)} new patients, {counts.get('new_appointments', 0)} new "
        f"appointments, {counts.get('status_updates', 0)} status updates, {counts.get('cancellations', 0)} "
        f"cancellations, {counts.get('late_updates', 0)} late updates."
    )
