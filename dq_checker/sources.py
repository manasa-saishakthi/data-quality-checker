"""Load datasets from files, Microsoft Fabric, or Spark.

Supported ``source.type`` values:

* ``csv`` / ``excel`` / ``parquet`` - local or lakehouse-mounted files
  (in a Fabric notebook the default lakehouse is at /lakehouse/default/Files).
* ``spark_table`` - a Lakehouse table or Spark SQL query; only works inside a
  Fabric (or other Spark) notebook.
* ``fabric_sql`` - a Fabric Warehouse or Lakehouse SQL analytics endpoint over
  ODBC; works from a laptop, VM or pipeline. Needs ``pip install
  "data-quality-checker[fabric]"`` and the Microsoft ODBC Driver 18.
"""

from __future__ import annotations

import os
import re
import struct
from pathlib import Path

import pandas as pd


class SourceError(Exception):
    pass


def describe_source(source: dict | None) -> str:
    if not source:
        return "in-memory DataFrame"
    kind = source.get("type", "?")
    if kind in ("csv", "excel", "parquet"):
        return f"{kind}: {source.get('path', '?')}"
    if kind == "spark_table":
        return f"spark: {source.get('table') or 'query'}"
    if kind == "fabric_sql":
        return f"fabric_sql: {source.get('database', '?')}.{source.get('table') or 'query'}"
    return kind


def _path(source: dict, base_dir: Path) -> Path:
    if "path" not in source:
        raise SourceError(f"{source['type']} source needs a 'path'")
    p = Path(source["path"])
    return p if p.is_absolute() else base_dir / p


def load_source(source: dict, base_dir: Path) -> pd.DataFrame:
    kind = source["type"]
    options = source.get("options") or {}
    if kind == "csv":
        return pd.read_csv(_path(source, base_dir), **options)
    if kind == "excel":
        return pd.read_excel(_path(source, base_dir), sheet_name=source.get("sheet", 0), **options)
    if kind == "parquet":
        return pd.read_parquet(_path(source, base_dir), **options)
    if kind == "spark_table":
        return _read_spark(source)
    if kind == "fabric_sql":
        return _read_fabric_sql(source)
    raise SourceError(
        f"unknown source type '{kind}' (use csv, excel, parquet, spark_table or fabric_sql)"
    )


# --------------------------------------------------------------------------
# Spark (Fabric notebooks)
# --------------------------------------------------------------------------


def _read_spark(source: dict) -> pd.DataFrame:
    try:
        from pyspark.sql import SparkSession
    except ImportError as exc:
        raise SourceError("spark_table sources only work inside a Spark/Fabric notebook") from exc
    spark = SparkSession.getActiveSession()
    if spark is None:
        raise SourceError("no active Spark session found")
    if source.get("query"):
        sdf = spark.sql(source["query"])
    elif source.get("table"):
        sdf = spark.read.table(source["table"])
    else:
        raise SourceError("spark_table source needs 'table' or 'query'")
    if source.get("max_rows"):
        sdf = sdf.limit(int(source["max_rows"]))
    return sdf.toPandas()


# --------------------------------------------------------------------------
# Fabric SQL endpoint (Warehouse / Lakehouse SQL analytics endpoint)
# --------------------------------------------------------------------------

_SQL_COPT_SS_ACCESS_TOKEN = 1256
_SAFE_TABLE = re.compile(r"^[\w\[\]\. ]+$")


def _fabric_connection(source: dict):
    try:
        import pyodbc
    except ImportError as exc:
        raise SourceError(
            'fabric_sql needs pyodbc: pip install "data-quality-checker[fabric]"'
        ) from exc

    server = source.get("server")
    database = source.get("database")
    if not server or not database:
        raise SourceError("fabric_sql source needs 'server' and 'database'")
    driver = source.get("driver", "ODBC Driver 18 for SQL Server")
    conn_str = (
        f"Driver={{{driver}}};Server=tcp:{server},1433;Database={database};"
        "Encrypt=yes;TrustServerCertificate=no;Connection Timeout=60;"
    )
    auth = source.get("auth", "default")

    if auth == "interactive":
        return pyodbc.connect(conn_str + "Authentication=ActiveDirectoryInteractive;")

    if auth == "service_principal":
        client_id = os.environ.get(source.get("client_id_env", "FABRIC_CLIENT_ID"))
        secret = os.environ.get(source.get("client_secret_env", "FABRIC_CLIENT_SECRET"))
        if not client_id or not secret:
            raise SourceError(
                "service_principal auth needs FABRIC_CLIENT_ID and FABRIC_CLIENT_SECRET "
                "environment variables (or set client_id_env / client_secret_env)"
            )
        return pyodbc.connect(
            conn_str + f"Authentication=ActiveDirectoryServicePrincipal;UID={client_id};PWD={secret};"
        )

    if auth == "default":
        # Azure CLI login, managed identity, VS Code, env vars... via azure-identity.
        try:
            from azure.identity import DefaultAzureCredential
        except ImportError as exc:
            raise SourceError(
                'auth "default" needs azure-identity: pip install "data-quality-checker[fabric]"'
            ) from exc
        token = DefaultAzureCredential().get_token("https://database.windows.net/.default").token
        raw = token.encode("utf-16-le")
        token_struct = struct.pack(f"<I{len(raw)}s", len(raw), raw)
        return pyodbc.connect(conn_str, attrs_before={_SQL_COPT_SS_ACCESS_TOKEN: token_struct})

    raise SourceError("auth must be one of: default, interactive, service_principal")


def _read_fabric_sql(source: dict) -> pd.DataFrame:
    query = source.get("query")
    if not query:
        table = source.get("table")
        if not table:
            raise SourceError("fabric_sql source needs 'table' or 'query'")
        if not _SAFE_TABLE.match(table):
            raise SourceError(f"invalid table name: {table!r}")
        top = f"TOP ({int(source['max_rows'])}) " if source.get("max_rows") else ""
        query = f"SELECT {top}* FROM {table}"
    conn = _fabric_connection(source)
    try:
        cursor = conn.cursor()
        cursor.execute(query)
        columns = [c[0] for c in cursor.description]
        rows = cursor.fetchall()
        return pd.DataFrame.from_records([tuple(r) for r in rows], columns=columns)
    finally:
        conn.close()
