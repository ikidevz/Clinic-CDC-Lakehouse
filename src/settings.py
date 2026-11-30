from __future__ import annotations

import os
import re
import tomllib
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import (
    Field,
    SecretStr,
    ValidationInfo,
    field_validator,
    model_validator
)
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

from .errors import ConfigError
from .profiles import PROFILES, Scale


@lru_cache(maxsize=1)
def standard_cfg() -> dict[str, Any]:
    with open(ROOT / "config" / "standard.toml", "rb") as f:
        return tomllib.load(f)


ROOT = Path(__file__).resolve().parents[1]
CONFIG_FILE = Path(os.environ.get(
    "CLINIC_CONFIG", ROOT / "config" / "settings.toml"))
STATE_DIR = ROOT / ".state"

_IDENT = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
_BUCKET = re.compile(r"^[a-z0-9][a-z0-9-]{2,62}$")


def safe_ident(name: str) -> str:
    if not _IDENT.fullmatch(name):
        raise ConfigError(f"unsafe or malformed identifier: {name!r}")
    return name

# The only place a bucket or database name is ever built. No name is typed by hand elsewhere.


class Names:

    def __init__(self, env: str):
        self.env = env
        self.std = standard_cfg()

    def bucket(self, layer: str) -> str:
        if layer not in self.std["bucket_layers"]:
            raise ConfigError(f"no bucket for layer {layer}")
        name = str(self.std["bucket_pattern"].format(
            layer=layer, env=self.env))
        if not _BUCKET.fullmatch(name):
            raise ConfigError(f"malformed bucket name {name!r}")
        return name

    def db(self, layer: str, name: str | None = None) -> str:
        if layer == "ops":
            return safe_ident(f"ops_{self.env}")
        if not name:
            raise ConfigError(
                f"{layer} databases need a source/domain/subject name")
        return safe_ident(str(self.std["database_pattern"].format(layer=layer, env=self.env, name=name)))

    def bronze_db(self, source: str = "clinic_ops") -> str:
        if source not in self.std["sources"]["declared"]:
            raise ConfigError(f"undeclared source system {source}")
        return self.db("bronze", source)

    def silver_db(self, domain: str) -> str:
        if domain not in self.std["domains"]["silver"]:
            raise ConfigError(f"undeclared silver domain {domain}")
        return self.db("silver", domain)

    def gold_db(self, subject: str) -> str:
        if subject not in self.std["subjects"]["gold"]:
            raise ConfigError(f"undeclared gold subject {subject}")
        return self.db("gold", subject)

    def semantic_db(self, subject: str) -> str:
        if subject not in self.std["subjects"]["semantic"]:
            raise ConfigError(f"undeclared semantic subject {subject}")
        return self.db("semantic", subject)

    def sandbox_db(self, team: str) -> str:
        return self.db("sandbox", team)

    @property
    def ops_db(self) -> str:
        return self.db("ops")

    def sql_vars(self) -> dict[str, str]:
        """Placeholders available to SQL templates ($gold_operations, $ops, ...)."""
        v = {"ops": self.ops_db}
        for s in self.std["subjects"]["gold"]:
            v[f"gold_{s}"] = self.gold_db(s)
            v[f"semantic_{s}"] = self.semantic_db(s)
        for d in self.std["domains"]["silver"]:
            v[f"silver_{d}"] = self.silver_db(d)
        return v


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CLINIC_", env_file=".env", extra="ignore")
    environment: Literal["dev", "test", "prod"] = "dev"
    scale_profile: Literal["tiny", "dev", "demo", "stress"] = "dev"
    seed: int = 20260302
    start_date: date = date(2026, 3, 2)
    days_to_simulate: int = 7
    run_date: str = "auto"
    lookback_days: int = 14
    grace_days: int = 2
    slots_per_provider_day: int = 16
    bronze_retention_days: int = 30
    unresolved_alert_days: int = 3
    sandbox_ttl_days: int = 30
    extractor_batch_max_rows: int = 20000
    emulator_endpoint: str | None = (
        "http://localhost:4566"  # empty/None = real AWS through the default credential chain
    )
    aws_region: str = "us-east-1"
    aws_access_key_id: str = "test"  # only used with an emulator endpoint
    aws_secret_access_key: SecretStr = SecretStr(
        "test")  # only used with an emulator endpoint
    oltp_dsn: SecretStr = SecretStr(
        "postgresql://clinic:clinic@localhost:5433/clinic")
    olap_dsn: SecretStr = SecretStr(
        "postgresql://clinic:clinic@localhost:5434/clinic_dw")
    source_db_name: str = "clinic"
    masking_salt: SecretStr = SecretStr("dev-only-salt")
    approve_drift: list[str] = Field(default_factory=list)
    log_level: str = "INFO"
    inject_defects: bool | Literal["auto"] = "auto"
    defect_min_one: bool = True
    serving_engine: Literal["postgres", "athena"] = "postgres"

    @field_validator("bronze_retention_days")
    @classmethod
    def _retention_vs_lookback(cls, v: int, info: ValidationInfo) -> int:
        lb = info.data.get("lookback_days", 14)
        if v < lb:
            raise ValueError(
                "bronze_retention_days must never be shorter than lookback_days (replays must stay possible)"
            )
        return v

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            TomlConfigSettingsSource(settings_cls, toml_file=CONFIG_FILE),
        )

    @model_validator(mode="after")
    def _fail_closed_in_prod(self) -> Settings:
        if self.environment == "prod":
            if self.masking_salt.get_secret_value() == "dev-only-salt":
                raise ConfigError(
                    "prod refuses the dummy masking salt: inject a real secret (CLINIC_MASKING_SALT)")
            if self.emulator_endpoint and "localhost" in self.emulator_endpoint:
                raise ConfigError(
                    "prod must not point at a local emulator endpoint")
        return self

    # ---- derived ----
    @property
    def inject(self) -> bool:
        if self.inject_defects == "auto":
            return self.environment in ("dev", "test")
        return bool(self.inject_defects)

    @property
    def scale(self) -> Scale:
        return PROFILES[self.scale_profile]

    @property
    def names(self) -> Names:
        return Names(self.environment)

    def sim_date(self, day: int) -> date:
        """Simulated business date of simulated day N (day 1 = start_date). Day 0 is the day before (initial load)."""
        return self.start_date + timedelta(days=day - 1)

    def day_of(self, d: date) -> int:
        return (d - self.start_date).days + 1

    def batch_id(self, day: int, seq: int) -> str:
        return f"B{day:03d}-{seq:02d}"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reload_settings() -> Settings:
    get_settings.cache_clear()
    return get_settings()
