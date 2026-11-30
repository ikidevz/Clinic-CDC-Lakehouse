from __future__ import annotations

import boto3
from botocore.config import Config

from typing import Any
from .settings import Settings, get_settings


def _config(s: Settings) -> Config:
    return Config(
        retries={"mode": "adaptive", "max_attempts": 5},
        connect_timeout=5,
        read_timeout=60,
        s3={"addressing_style": "path"} if s.emulator_endpoint else {},
    )


def _kwargs(s: Settings) -> dict[str, Any]:
    kw: dict[str, Any] = {"region_name": s.aws_region}
    if s.emulator_endpoint:
        kw.update(
            endpoint_url=s.emulator_endpoint,
            aws_access_key_id=s.aws_access_key_id,
            aws_secret_access_key=s.aws_secret_access_key.get_secret_value(),
        )
    return kw


def client(service: str, s: Settings | None = None) -> Any:
    s = s or get_settings()
    # type: ignore[call-overload]
    return boto3.client(service, config=_config(s), **_kwargs(s))


def resource(service: str, s: Settings | None = None) -> Any:
    s = s or get_settings()
    # type: ignore[call-overload]
    return boto3.resource(service, config=_config(s), **_kwargs(s))
