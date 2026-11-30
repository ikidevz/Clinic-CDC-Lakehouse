from __future__ import annotations

from botocore.exceptions import ClientError

from .aws import client
from .db import olap, render_sql, run_sql_file
from .lake import Lake
from .ledger import runs_table, watermarks_table
from .schemas import GOLD, pg_ddl
from .settings import Settings


def bootstrap_aws(s: Settings) -> None:
    lake = Lake(s)
    for layer in s.names.std["bucket_layers"]:
        lake.ensure_bucket(s.names.bucket(layer))
    ddb = client("dynamodb", s)
    for name, key in ((runs_table(s.environment), "run_id"), (watermarks_table(s.environment), "source_table")):
        try:
            ddb.describe_table(TableName=name)
        except ClientError:
            ddb.create_table(
                TableName=name,
                KeySchema=[{"AttributeName": key, "KeyType": "HASH"}],
                AttributeDefinitions=[
                    {"AttributeName": key, "AttributeType": "S"}],
                BillingMode="PAY_PER_REQUEST",
            )


def ensure_olap(s: Settings) -> None:
    """ops tables, gold tables and the semantic schemas/views in the OLAP PostgreSQL."""
    n = s.names
    with olap(s) as c:
        run_sql_file(c, "sql/olap/00_ops.sql", s)
        for subject in n.std["subjects"]["gold"]:
            c.execute(f"CREATE SCHEMA IF NOT EXISTS {n.gold_db(subject)}")
            c.execute(f"CREATE SCHEMA IF NOT EXISTS {n.semantic_db(subject)}")
        for spec in GOLD.values():
            c.execute(pg_ddl(spec, n.gold_db(spec.schema_key)))
        c.execute(render_sql("sql/olap/20_semantic.sql", s))
        c.commit()


def drop_olap(s: Settings) -> None:
    n = s.names
    with olap(s) as c:
        for schema in [n.ops_db] + [f(x) for x in n.std["subjects"]["gold"] for f in (n.gold_db, n.semantic_db)]:
            c.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        c.commit()
