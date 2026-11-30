from __future__ import annotations


class ClinicError(Exception):
    """Base class for every deliberate error raised by this package."""


class ConfigError(ClinicError, ValueError):
    """Settings or configuration files are invalid or unsafe (fails closed, before any data is touched)."""


class InfrastructureError(ClinicError, RuntimeError):
    """A required backing service (database, object store, control table) is unreachable or missing."""


class DataContractError(ClinicError, RuntimeError):
    """Data does not satisfy a contract (for example snapshot row counts differ from the source)."""


class ExtractionError(ClinicError, RuntimeError):
    """The extractor cannot proceed (for example the watermark is missing: run the snapshot first)."""
