# S3 helpers: NDJSON for bronze, Parquet (PyArrow) for silver/gold.
# All I/O goes through boto3 so the same code runs
# against Floci or real S3 (no extension downloads).

from __future__ import annotations

import hashlib
import io
import json

import pyarrow as pa
import pyarrow.parquet as pq

from botocore.exceptions import ClientError
from collections.abc import Iterable
from typing import Any

from .aws import client
from .settings import Settings, get_settings


class Lake:
    def __init__(self, s: Settings | None = None):
        self.s = s or get_settings()
        self.s3 = client("s3", self.s)

    def ensure_bucket(self, bucket: str) -> None:
        try:
            self.s3.head_bucket(Bucket=bucket)
        except ClientError:
            try:
                self.s3.create_bucket(Bucket=bucket)
            except ClientError as e:  # already owned
                if e.response["Error"]["Code"] not in ("BucketAlreadyOwnedByYou", "BucketAlreadyExists"):
                    raise

    def list_objects(self, bucket: str, prefix: str = "") -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
            out += page.get("Contents", [])
        return out

    def list_keys(self, bucket: str, prefix: str = "") -> list[str]:
        return [o["Key"] for o in self.list_objects(bucket, prefix)]

    def delete_keys(self, bucket: str, keys: Iterable[str]) -> int:
        keys = list(keys)
        for i in range(0, len(keys), 500):
            self.s3.delete_objects(
                Bucket=bucket, Delete={"Objects": [
                    {"Key": k} for k in keys[i: i + 500]], "Quiet": True}
            )
        return len(keys)

    def delete_prefix(self, bucket: str, prefix: str = "") -> int:
        return self.delete_keys(bucket, self.list_keys(bucket, prefix))

    def exists(self, bucket: str, key: str) -> bool:
        try:
            self.s3.head_object(Bucket=bucket, Key=key)
            return True
        except ClientError:
            return False

    # ---- NDJSON ----
    def put_ndjson(self, bucket: str, key: str, rows: list[dict[str, Any]]) -> int:
        body = ("\n".join(json.dumps(r, default=str, separators=(",", ":"))
                for r in rows) + "\n").encode()
        self.s3.put_object(Bucket=bucket, Key=key, Body=body,
                           ContentType="application/x-ndjson")
        return len(body)

    def get_ndjson(self, bucket: str, key: str) -> list[dict[str, Any]]:
        body = self.s3.get_object(Bucket=bucket, Key=key)[
            "Body"].read().decode()
        return [json.loads(line) for line in body.splitlines() if line.strip()]

    # ---- Parquet ----
    def put_parquet(self, bucket: str, key: str, table: pa.Table) -> None:
        buf = io.BytesIO()
        pq.write_table(table, buf, compression="zstd")
        self.s3.put_object(Bucket=bucket, Key=key, Body=buf.getvalue())

    def get_parquet(self, bucket: str, key: str) -> pa.Table:
        return pq.read_table(io.BytesIO(self.s3.get_object(Bucket=bucket, Key=key)["Body"].read()))

    # All Parquet objects under a prefix as one table; columns missing in older files become null (schema evolution).
    def read_table(self, bucket: str, prefix: str) -> pa.Table | None:
        keys = [k for k in self.list_keys(
            bucket, prefix) if k.endswith(".parquet")]
        if not keys:
            return None
        tables = [self.get_parquet(bucket, k) for k in sorted(keys)]
        return pa.concat_tables(tables, promote_options="default") if len(tables) > 1 else tables[0]


# Content checksum independent of file name / batch id: duplicate batches written twice hash the same (B-03).
def checksum_events(rows: list[dict[str, Any]]) -> str:
    h = hashlib.sha256()
    for r in sorted(rows, key=lambda r: (r["source_table"], r["change_id"], str(r["primary_key"]))):
        h.update(
            f"{r['source_table']}|{r['change_id']}|{r['primary_key']}|{r['op']}\n".encode())
    return h.hexdigest()
