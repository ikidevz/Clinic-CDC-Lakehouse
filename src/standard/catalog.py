from __future__ import annotations

from botocore.exceptions import ClientError, EndpointConnectionError

from ..aws import client
from ..db import olap
from ..lake import Lake
from ..log import get_logger
from ..settings import Settings

log = get_logger(__name__)


def live_catalog(s: Settings) -> set[tuple[str, str]]:
    n = s.names
    live: set[tuple[str, str]] = set()
    pats = [f"gold_{s.environment}_%",
            f"semantic_{s.environment}_%", f"ops_{s.environment}"]
    with olap(s) as c:
        for p in pats:
            for r in c.execute(
                "SELECT table_schema, table_name FROM information_schema.tables WHERE table_schema LIKE %s", (
                    p,)
            ).fetchall():
                live.add((r["table_schema"], r["table_name"]))
    lake = Lake(s)
    for layer, name_of in (("bronze", n.bronze_db), ("silver", n.silver_db)):
        keys = lake.list_keys(n.bucket(layer), "")
        seen = {tuple(k.split("/")[:2])
                for k in keys if k.count("/") >= 2 and not k.startswith("_")}
        for scope, table in seen:
            try:
                live.add((name_of(scope), table))
            except (
                AssertionError
            ):  # an undeclared source/domain still shows up in the live catalog: that is what M2 looks for
                live.add((n.db(layer, scope), table))
    try:
        glue = client("glue", s)
        for db in glue.get_databases()["DatabaseList"]:
            if db["Name"].endswith(f"_{s.environment}") or f"_{s.environment}_" in db["Name"]:
                for t in glue.get_tables(DatabaseName=db["Name"])["TableList"]:
                    live.add((db["Name"], t["Name"]))
    except (
        ClientError,
        EndpointConnectionError,
    ) as e:  # catalog service unavailable: the other two sources still give the picture
        log.info("Glue catalog not listed: %s", e)
    return live


def registry_names(reg: list[dict], s: Settings) -> set[tuple[str, str]]:
    n = s.names
    out = set()
    for r in reg:
        layer, scope = r["layer"], r.get("scope", "")
        schema = n.ops_db if layer == "ops" else n.db(layer, scope)
        out.add((schema, r["table"]))
    return out
