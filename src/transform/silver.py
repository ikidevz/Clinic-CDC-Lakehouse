from __future__ import annotations


from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from ..db import olap
from ..generate import vocab
from ..generate.defects import normalize_name
from ..lake import Lake
from ..ledger import now_utc, record_dq
from ..runner import Ctx, GateFailure
from ..schemas import (
    PARENTS,
    REQUIRED,
    SILVER,
    SILVER_ORDER,
    SILVER_PK,
    SOURCE_COLUMNS,
    SOURCE_TO_SILVER,
    TableSpec,
    arrow_schema,
)
from ..settings import ROOT
from . import rules
from .masking import Masker, hmac_value
from .sources import normalize

import pandas as pd
import pyarrow as pa
import hashlib
import json
import duckdb

SRC_OF = {v: k for k, v in SOURCE_TO_SILVER.items()}
LINEAGE_COLS = ["_cdc_change_id", "_cdc_op",
                "_source_changed_at", "_is_deleted", "_row_hash", "_batch_id"]
MASKED = {
    "patient": {"first_name", "last_name", "national_id_hash", "email_hash", "phone_masked", "person_key"},
    "provider": {"full_name", "license_code_hash"},
    "encounter": {"clinical_note_masked"},
}


# ---------------------------------------------------------------------------------------------- dtype helpers
def coerce(df: pd.DataFrame, spec: TableSpec) -> pd.DataFrame:
    out = pd.DataFrame(index=df.index)
    for c in spec.cols:
        s = df[c.name] if c.name in df.columns else pd.Series(
            [None] * len(df), index=df.index, dtype=object)
        if c.type in ("bigint", "integer"):
            out[c.name] = pd.to_numeric(s, errors="coerce").astype("Int64")
        elif c.type == "boolean":
            out[c.name] = s.astype("boolean")
        elif c.type == "date":
            out[c.name] = s.map(lambda v: None if v is None or pd.isna(
                v) else pd.Timestamp(v).date()).astype(object)
        elif c.type == "timestamp":
            out[c.name] = (
                pd.to_datetime(s, format="ISO8601", errors="coerce")
                if s.map(lambda v: isinstance(v, str)).any()
                else pd.to_datetime(s, errors="coerce")
            ).astype("datetime64[us]")
        else:
            out[c.name] = s.astype(object).where(s.notna(), None)
    return out.reset_index(drop=True)


def to_arrow(df: pd.DataFrame, spec: TableSpec) -> pa.Table:
    return pa.Table.from_pandas(coerce(df, spec), schema=arrow_schema(spec), preserve_index=False)


def row_hash(df: pd.DataFrame, cols: list[str]) -> pd.Series:
    if df.empty:
        return pd.Series([], dtype=object)
    joined = df[cols].astype(object).where(
        df[cols].notna(), "").astype(str).agg("\x1f".join, axis=1)
    return joined.map(lambda t: hashlib.sha256(t.encode()).hexdigest())


def json_safe(v: Any) -> Any:
    if v is None or (not isinstance(v, (list, dict)) and pd.isna(v)):
        return None
    if isinstance(v, (pd.Timestamp, datetime)):
        return v.isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if hasattr(v, "item"):
        return v.item()
    return v


def day_of_batch(batch_id: str) -> int:
    return int(batch_id[1:4])


def make_match_key(first: Any, last: Any, birth: Any, phone: Any, email: Any, salt: str) -> str | None:
    """Identity match key: normalized first name, last name, birth date and phone digits (e-mail local part when there is
    no phone), HMAC-ed so the key itself holds no readable PII."""
    if not isinstance(first, str) or not isinstance(last, str) or birth is None or pd.isna(birth):
        return None
    digits = "".join(ch for ch in phone if ch.isdigit()
                     ) if isinstance(phone, str) else ""
    local = email.split("@")[0] if isinstance(email, str) else ""
    return hmac_value(
        "|".join(
            [normalize_name(first), normalize_name(last), pd.Timestamp(
                birth).date().isoformat(), digits or local]
        ),
        salt,
    )


@dataclass
class Stats:
    written: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    rejected: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    held: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    released: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    duplicates: int = 0
    events: int = 0
    files: int = 0
    max_change_id: int = 0
    archived: int = 0


class SilverBuilder:
    def __init__(self, ctx: Ctx, source: str = "clinic_ops"):
        self.ctx, self.s, self.source = ctx, ctx.s, source
        self.lake = Lake(self.s)
        self.bucket = self.s.names.bucket("silver")
        self.masker = Masker(self.s)
        self.tables: dict[str, pd.DataFrame] = {}
        self.dirty: dict[str, set] = defaultdict(set)
        self.match_keys: dict[int, str] = {}
        # every version seen in a batch, not just the latest
        self.event_keys: dict[int, set[str]] = defaultdict(set)
        self.rej_new: list[tuple] = []
        self.rej_upd: list[tuple] = []
        self.stats = Stats()

    # ------------------------------------------------------------------------------- state I/O
    def prefix(self, name: str) -> str:
        return f"{SILVER[name].schema_key}/{name}/"

    def table(self, name: str) -> pd.DataFrame:
        if name not in self.tables:
            t = self.lake.read_table(self.bucket, self.prefix(name))
            spec = SILVER[name]
            self.tables[name] = coerce(
                t.to_pandas() if t is not None else pd.DataFrame(columns=spec.colnames), spec)
        return self.tables[name]

    def merge(self, name: str, new: pd.DataFrame) -> None:
        spec, keys = SILVER[name], list(SILVER[name].key)
        cur = self.table(name)
        if new.empty:
            return
        new = coerce(new, spec)
        idx = pd.MultiIndex.from_frame(new[keys]) if len(
            keys) > 1 else pd.Index(new[keys[0]])
        cidx = pd.MultiIndex.from_frame(cur[keys]) if len(
            keys) > 1 else pd.Index(cur[keys[0]])
        hit = cidx.isin(idx)
        if spec.partition:
            self.dirty[name] |= set(
                cur.loc[hit, spec.partition]) | set(new[spec.partition])
        else:
            self.dirty[name].add("*")
        merged = pd.concat([cur[~hit], new], ignore_index=True).sort_values(
            keys).reset_index(drop=True)
        self.tables[name] = coerce(merged, spec)

    def flush_tables(self) -> None:
        for name, parts in self.dirty.items():
            spec, df = SILVER[name], self.table(name)
            if spec.partition:
                for v in parts:
                    key = f"{self.prefix(name)}{spec.partition}={v}/part-0000.parquet"
                    sub = df[df[spec.partition] == v]
                    if sub.empty:
                        self.lake.delete_keys(self.bucket, [key])
                    else:
                        self.lake.put_parquet(
                            self.bucket, key, to_arrow(sub, spec))
            elif not df.empty:
                self.lake.put_parquet(
                    self.bucket, f"{self.prefix(name)}part-0000.parquet", to_arrow(df, spec))
        self.dirty.clear()

    # ------------------------------------------------------------------------------- events
    def load_events(self, files: list[dict[str, Any]]) -> pd.DataFrame:
        rows: list[dict[str, Any]] = []
        for f in files:
            rows += normalize(self.source, self.lake.get_ndjson(
                f["bucket"], f["file_key"]), f["file_key"])
        df = pd.DataFrame(
            {
                "change_id": [int(r["change_id"]) for r in rows],
                "op": [r["op"] for r in rows],
                "source_table": [r["source_table"] for r in rows],
                "primary_key": [str(r["primary_key"]) for r in rows],
                "before_json": [json.dumps(r["before_image"]) if r["before_image"] is not None else None for r in rows],
                "after_json": [json.dumps(r["after_image"]) if r["after_image"] is not None else None for r in rows],
                "changed_at": pd.to_datetime([r["changed_at"] for r in rows], format="ISO8601").astype(
                    "datetime64[us]"
                ),
                "source_file": [r["source_file"] for r in rows],
            }
        )
        self.stats.events += len(df)
        n = len(df)
        df = df.drop_duplicates(
            ["source_table", "change_id", "primary_key"], keep="first")
        self.stats.duplicates += n - len(df)
        return df.sort_values(["change_id", "source_table"]).reset_index(drop=True)

    def drift_gate(self, ev: pd.DataFrame, run_id: str) -> None:
        """B-05: a column the contract does not know is a blocking decision until someone approves it in settings."""
        found: dict[tuple[str, str], int] = {}
        for t, known in SOURCE_COLUMNS.items():
            sub = ev[ev.source_table == t]
            for r in sub.itertuples():
                img = (
                    r.after_json
                    if isinstance(r.after_json, str)
                    else (r.before_json if isinstance(r.before_json, str) else None)
                )
                for k in json.loads(img) if img else {}:
                    if k not in known and (t, k) not in found:
                        # type: ignore[arg-type]
                        found[(t, k)] = int(r.change_id)
        if not found:
            return
        pending = []
        with olap(self.s) as c:
            for (t, col), cid in sorted(found.items()):
                approved = f"{t}.{col}" in self.s.approve_drift
                c.execute(
                    f"INSERT INTO {self.s.names.ops_db}.schema_drift_events (table_name, column_name, kind, "
                    "first_seen_change_id, decision, approved_by, decided_at) VALUES (%s,%s,'added_column',%s,%s,%s,%s) "
                    "ON CONFLICT (table_name, column_name) DO UPDATE SET decision = CASE WHEN "
                    f"{self.s.names.ops_db}.schema_drift_events.decision = 'approved' THEN 'approved' ELSE EXCLUDED.decision END, "
                    "approved_by = COALESCE(EXCLUDED.approved_by, "
                    f"{self.s.names.ops_db}.schema_drift_events.approved_by), decided_at = COALESCE(EXCLUDED.decided_at, "
                    f"{self.s.names.ops_db}.schema_drift_events.decided_at)",
                    (
                        t,
                        col,
                        cid,
                        "approved" if approved else "pending",
                        "settings.approve_drift" if approved else None,
                        now_utc() if approved else None,
                    ),
                )
                if not approved:
                    pending.append(f"{t}.{col}")
            c.commit()
        if pending:
            record_dq(
                [
                    {
                        "check_id": "B-05",
                        "layer": "bronze",
                        "table": ",".join(pending),
                        "severity": "block",
                        "status": "fail",
                        "observed": f"unknown columns {pending}",
                        "threshold": "none unapproved",
                    }
                ],
                run_id,
                self.ctx.sim_day,
                self.s,
            )
            raise GateFailure(
                f"B-05 schema drift: new column(s) {', '.join(pending)} in the source. Review them, then add "
                f'them to approve_drift in config/settings.toml (for example approve_drift = ["{pending[0]}"]) and re-run.'
            )

    # ------------------------------------------------------------------------------- entity processing
    def _latest(self, ev: pd.DataFrame, src_table: str) -> pd.DataFrame:
        sub = ev[ev.source_table == src_table]
        if sub.empty:
            return sub
        last = sub.sort_values("change_id").groupby(
            "primary_key", sort=False).tail(1)
        return pd.DataFrame(
            {
                "change_id": last.change_id.values,
                "op": last.op.values,
                "primary_key": last.primary_key.values,
                "changed_at": last.changed_at.values,
                "row_json": [b if o == "D" else a for o, a, b in zip(last.op, last.after_json, last.before_json)],
                "is_deleted": (last.op == "D").values,
            }
        )

    def _sql(
        self, name: str, view: str, df: pd.DataFrame, extra: dict[str, pd.DataFrame] | None = None
    ) -> pd.DataFrame:
        con = duckdb.connect()
        con.register("src_df", df)
        con.execute(f"CREATE VIEW {view} AS SELECT * FROM src_df")
        for k, v in (extra or {}).items():
            con.register(k, v)
        return con.execute((ROOT / "sql" / "silver" / f"{name}.sql").read_text()).df()

    def _prep(self, name: str, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        df["_reject"] = pd.Series(
            [None] * len(df), index=df.index, dtype=object)
        live = ~df["_is_deleted"].astype(bool)

        def flag(mask: pd.Series, code: str) -> None:
            m = mask & live & df["_reject"].isna()
            df.loc[m, "_reject"] = code

        if name == "patient":
            sm = vocab.mapping("sex_map")
            df["sex"] = df["sex_raw"].map(lambda v: sm.get(
                str(v).strip().lower()) if isinstance(v, str) else None)
            flag(df["sex"].isna(), rules.R005)
            df["match_key"] = [
                make_match_key(fn, ln, b, p, e, self.masker.salt)
                for fn, ln, b, p, e in zip(df.first_name, df.last_name, df.birth_date, df.phone, df.email_address)
            ]
            df = self.masker.mask_patient(df.drop(columns=["sex_raw"]))
        elif name == "appointment":
            sm, tm = vocab.mapping("status_map"), vocab.mapping("triage_map")
            df["status"] = df["status_raw"].map(
                lambda v: (sm.get(str(v).strip().lower())
                           or None) if isinstance(v, str) else None
            )
            df["triage_level"] = df["triage_raw"].map(
                lambda v: int(tm[v.strip().lower()]) if isinstance(
                    v, str) and v.strip().lower() in tm else None
            )
            flag(~df["status"].isin(vocab.APPT_STATUS), rules.R005)
        elif name == "provider":
            flag(~df["status"].isin(vocab.PROVIDER_STATUS), rules.R005)
            df = self.masker.mask_provider(df)
        elif name == "branch":
            flag(~df["facility_type"].isin(vocab.FACILITY_TYPES), rules.R005)
        elif name == "encounter":
            bad = [
                rules.encounter_impossible(h, b, p if pd.notna(p) else None)
                for h, b, p in zip(df.heart_rate_raw, df.blood_pressure_raw, df.pain_level)
            ]
            flag(pd.Series(bad, index=df.index), rules.R001)
            flag(df["ended_at"] < df["started_at"], rules.R003)
            df["clinical_note_masked"] = self.masker.mask_note(
                df["clinical_note"])
        elif name == "prescription":
            flag(~df["status"].isin(vocab.RX_STATUS), rules.R005)
        elif name == "lab_order":
            flag(~df["status"].isin(vocab.LAB_ORDER_STATUS), rules.R005)
        for col in REQUIRED.get(name, []):
            if col in df.columns:
                m = df[col].isna() & df["_reject"].isna()
                # null required column: reported even for deleted rows
                df.loc[m, "_reject"] = rules.R004
        return df

    def _payload(self, name: str, row: pd.Series) -> dict[str, Any]:
        cols = SILVER[name].colnames
        return {c: json_safe(row[c]) for c in cols if c in row.index}

    def _from_payloads(self, name: str, payloads: list[dict[str, Any]]) -> pd.DataFrame:
        return coerce(pd.DataFrame(payloads), SILVER[name])

    def _held(self, src: str) -> list[dict[str, Any]]:
        with olap(self.s) as c:
            return c.execute(
                f"SELECT reject_id, primary_key, change_id, first_seen_batch, payload FROM "
                f"{self.s.names.ops_db}.silver_reject WHERE source_table=%s AND status='held'",
                (src,),
            ).fetchall()

    def process_entity(self, name: str, ev: pd.DataFrame, batch_id: str, day: int) -> None:
        spec, pk, src = SILVER[name], SILVER_PK[name], SRC_OF[name]
        cur = self.table(name)
        latest = self._latest(ev, src)
        held = self._held(src)
        new_pks = set(latest.primary_key) if not latest.empty else set()
        if not latest.empty:
            have = dict(zip(cur[pk].astype(int),
                        cur["_cdc_change_id"].astype(int)))
            keep = [int(c) > have.get(int(p), -1)
                    for p, c in zip(latest.primary_key, latest.change_id)]
            latest = latest[keep]
        valid = pd.DataFrame()
        if not latest.empty:
            raw = self._sql(name, "latest", latest)
            df = self._prep(name, raw)
            df["_batch_id"] = batch_id
            bad = df[df["_reject"].notna()]
            for _, r in bad.iterrows():
                self.stats.rejected[name] += 1
                self.rej_new.append(
                    (
                        src,
                        str(r[pk]),
                        int(r["_cdc_change_id"]),
                        r["_reject"],
                        "rejected",
                        batch_id,
                        batch_id,
                        json.dumps(self._payload(name, r), default=str),
                    )
                )
            valid = df[df["_reject"].isna()].drop(columns=["_reject"])
            if name == "patient" and not valid.empty:
                self.match_keys.update(
                    {int(p): m for p, m in zip(valid.patient_id, valid.match_key)})
        # held rows: superseded by a newer event, still waiting, or expired
        cands = [valid] if not valid.empty else []
        held_df = []
        for h in held:
            if h["primary_key"] in new_pks:
                self.rej_upd.append((h["reject_id"], "superseded", batch_id))
            elif day - day_of_batch(h["first_seen_batch"]) > self.s.grace_days:
                self.rej_upd.append((h["reject_id"], "rejected", batch_id))
                self.stats.rejected[name] += 1
            else:
                held_df.append(h)
        if held_df:
            hf = self._from_payloads(name, [h["payload"] for h in held_df])
            hf["_batch_id"] = batch_id
            hf["_held_id"] = [h["reject_id"] for h in held_df]
            hf["_first_seen"] = [h["first_seen_batch"] for h in held_df]
            cands.append(hf)
        if not cands:
            return
        allc = pd.concat(cands, ignore_index=True)
        ok_mask = pd.Series(True, index=allc.index)
        for fk, parent, ppk in PARENTS.get(name, []):
            ids = set(self.table(parent)[ppk].astype(int))
            ok_mask &= allc[fk].astype(int).isin(ids)
        ok, orphan = allc[ok_mask].copy(), allc[~ok_mask]
        if name == "lab_result" and not ok.empty:  # R003 needs the parent order
            ordered = dict(zip(self.table("lab_order").lab_order_id.astype(
                int), self.table("lab_order").ordered_at))
            late = ok.apply(
                lambda r: (
                    pd.notna(ordered.get(int(r.lab_order_id)))
                    and r.resulted_at < ordered[int(r.lab_order_id)]
                    and not r._is_deleted
                ),
                axis=1,
            )
            for _, r in ok[late].iterrows():
                self.stats.rejected[name] += 1
                self.rej_new.append(
                    (
                        src,
                        str(r[pk]),
                        int(r["_cdc_change_id"]),
                        rules.R003,
                        "rejected",
                        batch_id,
                        batch_id,
                        json.dumps(self._payload(name, r), default=str),
                    )
                )
                if "_held_id" in r and pd.notna(r["_held_id"]):
                    self.rej_upd.append(
                        (int(r["_held_id"]), "rejected", batch_id))
            ok = ok[~late]
        for _, r in orphan.iterrows():
            if "_held_id" in orphan.columns and pd.notna(r.get("_held_id")):
                self.rej_upd.append((int(r["_held_id"]), "held", batch_id))
            else:
                self.rej_new.append(
                    (
                        src,
                        str(r[pk]),
                        int(r["_cdc_change_id"]),
                        rules.R002,
                        "held",
                        batch_id,
                        batch_id,
                        json.dumps(self._payload(name, r), default=str),
                    )
                )
            self.stats.held[name] += 1
        if "_held_id" in ok.columns:
            for hid in ok["_held_id"].dropna():
                self.rej_upd.append((int(hid), "released", batch_id))
                self.stats.released[name] += 1
        if ok.empty:
            return
        ok["_row_hash"] = row_hash(
            ok,
            [
                c
                for c in spec.colnames
                if not c.startswith("_") and c not in MASKED.get(name, set()) and c in ok.columns
            ],
        )
        self.stats.written[name] += len(ok)
        self.stats.max_change_id = max(
            self.stats.max_change_id, int(ok["_cdc_change_id"].max()))
        self.merge(name, ok)

    # ------------------------------------------------------------------------------- history / derived tables
    def history(self, name: str, view_sql: str, ev: pd.DataFrame, src: str, batch_id: str) -> None:
        sub = ev[ev.source_table == src]
        spec, cur = SILVER[name], self.table(name)
        if sub.empty:
            return
        e = pd.DataFrame(
            {
                "change_id": sub.change_id.values,
                "op": sub.op.values,
                "primary_key": sub.primary_key.values,
                "changed_at": sub.changed_at.values,
                "row_json": [b if o == "D" else a for o, a, b in zip(sub.op, sub.after_json, sub.before_json)],
                "after_json": sub.after_json.values,
            }
        )
        new = self._sql(view_sql, "events", e)
        if name == "appointment_status_history":
            sm = vocab.mapping("status_map")
            new["status"] = new["status_raw"].map(
                lambda v: (sm.get(str(v).strip().lower())
                           or None) if isinstance(v, str) else None
            )
        keycol = "appointment_id" if name == "appointment_status_history" else "patient_id"
        have = set(zip(cur[keycol].astype(int), cur["change_id"].astype(int)))
        new = new[[(int(a), int(c)) not in have for a,
                   c in zip(new[keycol], new["change_id"])]]
        if new.empty:
            return
        comb = pd.concat([cur.drop(
            columns=["_valid_from", "_valid_to"], errors="ignore"), new], ignore_index=True)
        comb = comb.sort_values([keycol, "change_id"]).reset_index(drop=True)
        comb["_valid_from"] = comb["changed_at"]
        comb["_valid_to"] = comb.groupby(keycol)["changed_at"].shift(-1)
        if name == "appointment_status_history":
            comb["previous_status"] = comb.groupby(keycol)["status"].shift(1)
        comb["_cdc_change_id"], comb["_source_changed_at"] = comb["change_id"], comb["changed_at"]
        comb["_is_deleted"] = comb["is_delete_event"]
        comb["_cdc_op"] = comb["_cdc_op"].fillna("U")
        comb["_batch_id"] = comb["_batch_id"].where(
            comb["_batch_id"].notna(), batch_id)
        comb["_row_hash"] = row_hash(
            comb, [keycol, "change_id"] +
            (["status"] if "status" in comb.columns else ["city", "insurance_plan"])
        )
        self.tables[name] = coerce(comb, spec)
        self.dirty[name].add("*")
        self.stats.written[name] += len(new)

    def identity(self, batch_id: str) -> None:
        spec = SILVER["patient_identity_map"]
        pat = self.table("patient")
        if pat.empty:
            return
        cur = self.table("patient_identity_map")
        known = dict(zip(cur.patient_id.astype(int), cur.match_key))
        known.update(self.match_keys)
        ids = set(pat.patient_id.astype(int))
        known = {k: v for k, v in known.items() if k in ids}
        # Links are STICKY: a pair matched once stays one person even if a later phone change alters one match key
        # (union-find over earlier person_key links and today's shared match keys; person_key = lowest patient_id).
        parent = {pid: pid for pid in known}

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a: int, b: int) -> None:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[max(ra, rb)] = min(ra, rb)

        for pid, pk_old in zip(cur.patient_id.astype(int), cur.person_key.astype("Int64")):
            if pid in parent and pd.notna(pk_old) and int(pk_old) in parent:
                union(pid, int(pk_old))
        first_by_key: dict[str, int] = {}
        for pid, mk in sorted(known.items()):
            if mk in first_by_key:
                union(pid, first_by_key[mk])
            else:
                first_by_key[mk] = pid
        for pid, keys in sorted(self.event_keys.items()):
            for mk in keys:
                if pid in parent:
                    if mk in first_by_key:
                        union(pid, first_by_key[mk])
                    else:
                        first_by_key[mk] = pid
        meta = pat.set_index("patient_id")
        m = pd.DataFrame({"patient_id": list(known),
                         "match_key": list(known.values())})
        m["person_key"] = [find(p) for p in m.patient_id]
        m["is_duplicate"] = m.patient_id != m.person_key
        m["_cdc_change_id"] = m.patient_id.map(meta["_cdc_change_id"])
        m["_cdc_op"] = m.patient_id.map(meta["_cdc_op"])
        m["_source_changed_at"] = m.patient_id.map(meta["_source_changed_at"])
        m["_is_deleted"] = m.patient_id.map(meta["_is_deleted"])
        m["_batch_id"] = batch_id
        m["_row_hash"] = row_hash(m, ["patient_id", "match_key", "person_key"])
        self.tables["patient_identity_map"] = coerce(m, spec)
        self.dirty["patient_identity_map"].add("*")
        self.stats.written["patient_identity_map"] += len(m)
        pk_of = dict(zip(m.patient_id, m.person_key))
        newkeys = pat.patient_id.map(pk_of)
        changed = pat["person_key"].astype("Int64").ne(
            newkeys.astype("Int64")) | pat["person_key"].isna()
        if changed.any():
            pat = pat.copy()
            pat["person_key"] = newkeys
            self.tables["patient"] = coerce(pat, SILVER["patient"])
            self.dirty["patient"].add("*")
        self.match_keys.clear()
        self.event_keys.clear()

    def reference_codes(self, batch_id: str, day: int) -> None:
        enc = self.table("encounter")
        cur = self.table("diagnosis_code")
        live = enc[(~enc["_is_deleted"].astype(bool))
                   & enc.diagnosis_code.notna()]
        if live.empty:
            return
        have = set(cur.code)
        g = (
            live.sort_values("_cdc_change_id")
            .groupby("diagnosis_code")
            .agg(
                description=("diagnosis_desc", "last"),
                chapter=("diagnosis_chapter", "last"),
                cid=("_cdc_change_id", "min"),
                at=("_source_changed_at", "min"),
            )
            .reset_index()
        )
        g = g[~g.diagnosis_code.isin(have)]
        if g.empty:
            return
        new = pd.DataFrame(
            {
                "code": g.diagnosis_code,
                "description": g.description,
                "chapter": g.chapter,
                "first_seen_on": self.s.sim_date(day),
                "_cdc_change_id": g.cid,
                "_cdc_op": "I",
                "_source_changed_at": g.at,
                "_is_deleted": False,
                "_batch_id": batch_id,
            }
        )
        new["_row_hash"] = row_hash(new, ["code", "description", "chapter"])
        self.merge("diagnosis_code", new)
        self.stats.written["diagnosis_code"] += len(new)

    # ------------------------------------------------------------------------------- orchestration
    def flush_ops(self, files: list[dict[str, Any]], batch_id: str) -> None:
        ops = self.s.names.ops_db
        with olap(self.s) as c:
            for r in self.rej_new:
                c.execute(
                    f"INSERT INTO {ops}.silver_reject (source_table, primary_key, change_id, reason_code, status, "
                    "first_seen_batch, last_seen_batch, payload) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) "
                    "ON CONFLICT (source_table, primary_key, change_id, reason_code) DO UPDATE SET "
                    "last_seen_batch = EXCLUDED.last_seen_batch",
                    r,
                )
            for rid, status, b in self.rej_upd:
                c.execute(
                    f"UPDATE {ops}.silver_reject SET status=%s, last_seen_batch=%s WHERE reject_id=%s", (
                        status, b, rid)
                )
            for f in files:
                c.execute(
                    f"UPDATE {ops}.bronze_files SET status='processed', processed_batch=%s, processed_at=%s "
                    "WHERE bucket=%s AND file_key=%s",
                    (batch_id, now_utc(), f["bucket"], f["file_key"]),
                )
            c.commit()
        self.rej_new.clear()
        self.rej_upd.clear()

    def process_group(self, files: list[dict[str, Any]], day: int, batch_id: str) -> None:
        ev = self.load_events(files)
        self.stats.files += len(files)
        self.drift_gate(ev, self.ctx.run_id)
        # every observed version counts
        for r in ev[(ev.source_table == "patients") & (ev.op != "D")].itertuples():
            img = json.loads(str(r.after_json))
            k = make_match_key(
                img.get("first_name"),
                img.get("last_name"),
                img.get("birth_date"),
                img.get("phone"),
                img.get("email_address"),
                self.masker.salt,
            )
            if k:
                self.event_keys[int(str(r.primary_key))].add(k)
        for name in SILVER_ORDER:
            self.process_entity(name, ev, batch_id, day)
            if name == "patient":
                self.identity(batch_id)
        self.history("appointment_status_history",
                     "appointment_status_history", ev, "appointments", batch_id)
        self.history("patient_version", "patient_version",
                     ev, "patients", batch_id)
        self.reference_codes(batch_id, day)
        self.flush_tables()
        self.flush_ops(files, batch_id)

    def unprocessed(self, upto_day: int) -> dict[int, list[dict[str, Any]]]:
        with olap(self.s) as c:
            rows = c.execute(
                f"SELECT * FROM {self.s.names.ops_db}.bronze_files WHERE source_system=%s AND status='landed' "
                "AND batch_day <= %s ORDER BY batch_day, batch_id, file_key",
                (self.source, upto_day),
            ).fetchall()
        out: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for r in rows:
            out[r["batch_day"]].append(r)
        return out

    def archive_processed(self, day: int) -> int:
        """Disposition for bronze (6.3): files folded into silver and older than bronze_retention_days move to _archive/.
        Unprocessed files are never touched. (S3 lifecycle then expires _archive/ objects; see infra/terraform/modules/storage.)"""
        cutoff = day - self.s.bronze_retention_days
        with olap(self.s) as c:
            rows = c.execute(
                f"SELECT bucket, file_key FROM {self.s.names.ops_db}.bronze_files WHERE source_system=%s AND "
                "status='processed' AND batch_day < %s",
                (self.source, cutoff),
            ).fetchall()
            for r in rows:
                self.lake.s3.copy_object(
                    Bucket=r["bucket"],
                    Key=f"_archive/{r['file_key']}",
                    CopySource={"Bucket": r["bucket"], "Key": r["file_key"]},
                )
                self.lake.delete_keys(r["bucket"], [r["file_key"]])
                c.execute(
                    f"UPDATE {self.s.names.ops_db}.bronze_files SET status='archived' WHERE bucket=%s AND file_key=%s",
                    (r["bucket"], r["file_key"]),
                )
            c.commit()
        return len(rows)

    def reset(self, upto_day: int) -> None:
        """Replay: forget silver and the reject history and mark EVERY processed bronze file as unprocessed again.
        Only files up to `upto_day` are rebuilt now; later days stay pending, so a normal run (run_date = auto)
        catches up afterwards. Archived files cannot be replayed and are left alone."""
        self.lake.delete_prefix(self.bucket, "")
        with olap(self.s) as c:
            c.execute(f"DELETE FROM {self.s.names.ops_db}.silver_reject")
            c.execute(
                f"UPDATE {self.s.names.ops_db}.bronze_files SET status='landed', processed_batch=NULL, processed_at=NULL "
                "WHERE source_system=%s AND status='processed'",
                (self.source,),
            )
            c.commit()
        self.tables.clear()

    def build(self, replay: bool = False) -> Stats:
        self.masker.validate_profile()
        day = self.ctx.sim_day
        if replay:
            self.reset(day)
        groups = self.unprocessed(day)
        for d, files in sorted(groups.items()):
            bid = self.ctx.batch_id if d == day else f"B{d:03d}-R1"
            self.process_group(files, d, bid)
        self.stats.archived = self.archive_processed(day)
        return self.stats
