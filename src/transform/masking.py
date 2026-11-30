from __future__ import annotations

import hashlib
import hmac
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import pandas as pd
import yaml
from faker import Faker
from Iki_PII_Masker.config.enums import FileFormat
from Iki_PII_Masker.facade import Strategy, create_adapter, detect_pii_by_value, make_context, mask_dataframe

from ..errors import ConfigError
from ..settings import ROOT, Settings

PROFILE = ROOT / "config" / "masking_profile.yaml"
_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("[EMAIL]", re.compile(r"[A-Za-z0-9_.+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}")),
    ("[CARD]", re.compile(r"(?<!\d)(?:\d[ -]?){13,16}(?!\d)")),
    ("[ID]", re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")),
    ("[PHONE]", re.compile(
        r"(?<![\d])(?:\+?63|0)?[\s-]?9\d{2}[\s-]?\d{3}[\s-]?\d{4}(?!\d)")),
    ("[PHONE]", re.compile(
        r"(?<!\d)\+?\d{1,3}[\s-]\d{2,4}[\s-]\d{3,4}[\s-]\d{3,4}(?!\d)")),
]
HASH_RE = re.compile(r"^HMAC:[0-9a-f]{16}$")


def redact_text(text: Any) -> Any:
    if text is None or (isinstance(text, float) and pd.isna(text)):
        return None
    out = str(text)
    for placeholder, pat in _PATTERNS:
        out = pat.sub(placeholder, out)
    return out


def hmac_value(value: str, salt: str) -> str:
    """Exactly what Iki_PII_Masker's hmac strategy produces (HMAC-SHA256 keyed with the salt, first 16 hex chars)."""
    return "HMAC:" + hmac.new(salt.encode(), value.encode(), hashlib.sha256).hexdigest()[:16]


class Masker:
    def __init__(self, s: Settings):
        self.s = s
        self.profile = yaml.safe_load(PROFILE.read_text())
        self.salt = s.masking_salt.get_secret_value()
        self._faker = Faker()
        self._cache: dict[tuple[str, str], str] = {}

    def validate_profile(self) -> None:
        """`pii_masker validate-profile` before every silver build; an invalid profile blocks the stage."""
        r = subprocess.run(
            [sys.executable, "-m", "Iki_PII_Masker.cli",
                "validate-profile", str(PROFILE)],
            capture_output=True,
            text=True,
        )
        if r.returncode != 0:
            # fall back to the console script name used by the package
            r = subprocess.run(
                ["pii_masker", "validate-profile", str(PROFILE)], capture_output=True, text=True)
        if r.returncode != 0:
            raise ConfigError(
                f"masking profile invalid: {(r.stderr or r.stdout).strip()}")

    # ---- Iki-backed column strategies (null-safe) ----
    def _iki(self, series: pd.Series, strategy: Strategy, **ctx_kw: Any) -> pd.Series:
        mask = series.notna()
        if not mask.any():
            return series
        df = pd.DataFrame({"v": series[mask].astype(str).values})
        with tempfile.TemporaryDirectory() as d:
            p = str(Path(d) / "in.parquet")
            df.to_parquet(p, index=False)
            ad = create_adapter("pandas")
            ad.load(p, FileFormat.parquet)
            mask_dataframe(ad, "v", strategy, make_context(**ctx_kw))
            q = str(Path(d) / "out.parquet")
            ad.save(q, FileFormat.parquet)
            res = pd.read_parquet(q)["v"].values
        out = pd.Series([None] * len(series), index=series.index, dtype=object)
        out[mask] = res
        return out

    def hash_col(self, series: pd.Series) -> pd.Series:
        return self._iki(series, Strategy.hmac, salt=self.salt, key=self.salt)

    def partial_phone(self, series: pd.Series) -> pd.Series:
        keep = int(self.profile.get("partial_keep", 3))
        out = self._iki(
            series, Strategy.partial, partial_keep=keep, partial_side=self.profile.get(
                "partial_side", "right")
        )
        out = out.map(lambda v: v.replace("*", "X")
                      if isinstance(v, str) else None)
        return out.astype(object).where(out.notna(), None)

    def fake_name(self, value: Any, kind: str) -> Any:
        if value is None or (isinstance(value, float) and pd.isna(value)):
            return None
        key = (kind, str(value))
        if key not in self._cache:
            seed = int(hashlib.sha256(
                f"{self.s.seed}:{kind}:{value}".encode()).hexdigest()[:12], 16)
            self._faker.seed_instance(seed)
            self._cache[key] = (
                self._faker.first_name()
                if kind == "first"
                else (self._faker.last_name() if kind == "last" else self._faker.name())
            )
        return self._cache[key]

    # ---- table level ----
    def mask_patient(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        df["first_name"] = df["first_name"].map(
            lambda v: self.fake_name(v, "first"))
        df["last_name"] = df["last_name"].map(
            lambda v: self.fake_name(v, "last"))
        df["national_id_hash"] = self.hash_col(df.pop("national_id"))
        df["email_hash"] = self.hash_col(df.pop("email_address"))
        df["phone_masked"] = self.partial_phone(df.pop("phone"))
        # strategy `null`, and the column is not part of the silver contract
        df.pop("street_address")
        return df

    def mask_provider(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        df["full_name"] = df["full_name"].map(
            lambda v: self.fake_name(v, "full"))
        df["license_code_hash"] = self.hash_col(df.pop("license_code"))
        return df

    def mask_note(self, series: pd.Series) -> pd.Series:
        return series.map(redact_text)

    # ---- verify (S-06) ----
    def verify(self, frames: dict[str, pd.DataFrame], canaries: list[str] | None = None) -> list[dict[str, Any]]:
        """Value-based detection (Iki_PII_Masker) plus our own regexes and canary scan on masked output. Hash columns are
        checked by format instead (a 16-hex digest can look like a card number by chance)."""
        findings: list[dict[str, Any]] = []
        for table, df in frames.items():
            if df is None or df.empty:
                continue
            hash_cols = [c for c in df.columns if c.endswith(
                "_hash") and not c.startswith("_")]
            for c in hash_cols:
                bad = df[c].dropna()[~df[c].dropna().astype(
                    str).str.match(HASH_RE)]
                findings += [{"table": table, "column": c,
                              "kind": "unhashed_value"} for _ in range(len(bad))]
            text_cols = [
                c
                for c in df.columns
                if (pd.api.types.is_string_dtype(df[c]) or pd.api.types.is_object_dtype(df[c]))
                and c not in hash_cols
                and not c.startswith("_")
            ]
            if not text_cols:
                continue
            sample = df[text_cols].astype(object).where(
                df[text_cols].notna(), None).astype(object)
            sample = sample.map(lambda v: None if v is None else str(v))
            with tempfile.TemporaryDirectory() as d:
                p = str(Path(d) / "v.parquet")
                sample.to_parquet(p, index=False)
                ad = create_adapter("pandas")
                ad.load(p, FileFormat.parquet)
                hits = detect_pii_by_value(ad, sample_rows=max(
                    len(sample), 1), threshold=0.0001)
            for col, t in hits.items():
                if col == "phone_masked":
                    continue
                findings.append({"table": table, "column": col,
                                "kind": f"library:{getattr(t, 'name', t)}"})
            for col in text_cols:
                vals = sample[col].dropna()
                for placeholder, pat in _PATTERNS:
                    n = int(vals.map(lambda v, p=pat: bool(p.search(v))).sum())
                    if n and col != "phone_masked":
                        findings.append(
                            {"table": table, "column": col, "kind": f"regex:{placeholder}", "rows": n})
                for can in canaries or []:
                    n = int(vals.str.contains(
                        re.escape(can), regex=True).sum())
                    if n:
                        findings.append(
                            {"table": table, "column": col, "kind": "canary", "canary": can, "rows": n})
        return findings
