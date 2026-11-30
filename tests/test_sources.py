"""Fabric/Spark source tests using stand-in modules (no Fabric needed)."""

import sys
import types

import pandas as pd
import pytest

from dq_checker.sources import SourceError, load_source


class FakeSparkDF:
    def __init__(self, pdf, log):
        self.pdf, self.log = pdf, log

    def limit(self, n):
        self.log.append(("limit", n))
        return FakeSparkDF(self.pdf.head(n), self.log)

    def toPandas(self):
        return self.pdf


@pytest.fixture
def fake_spark(monkeypatch):
    log = []
    data = pd.DataFrame({"id": [1, 2, 3]})

    class Reader:
        def table(self, name):
            log.append(("table", name))
            return FakeSparkDF(data, log)

    class Session:
        read = Reader()

        def sql(self, q):
            log.append(("sql", q))
            return FakeSparkDF(data, log)

        @staticmethod
        def getActiveSession():
            return Session()

    pyspark = types.ModuleType("pyspark")
    sql_mod = types.ModuleType("pyspark.sql")
    sql_mod.SparkSession = Session
    monkeypatch.setitem(sys.modules, "pyspark", pyspark)
    monkeypatch.setitem(sys.modules, "pyspark.sql", sql_mod)
    return log


def test_spark_table(fake_spark, tmp_path):
    df = load_source({"type": "spark_table", "table": "lh.sales", "max_rows": 2}, tmp_path)
    assert len(df) == 2
    assert fake_spark == [("table", "lh.sales"), ("limit", 2)]


def test_spark_query(fake_spark, tmp_path):
    load_source({"type": "spark_table", "query": "SELECT 1"}, tmp_path)
    assert fake_spark == [("sql", "SELECT 1")]


@pytest.fixture
def fake_pyodbc(monkeypatch):
    calls = {}

    class Cursor:
        description = [("id",), ("name",)]

        def execute(self, q):
            calls["query"] = q

        def fetchall(self):
            return [(1, "a"), (2, "b")]

    class Conn:
        def cursor(self):
            return Cursor()

        def close(self):
            calls["closed"] = True

    def connect(conn_str, **kw):
        calls["conn_str"], calls["kw"] = conn_str, kw
        return Conn()

    mod = types.ModuleType("pyodbc")
    mod.connect = connect
    monkeypatch.setitem(sys.modules, "pyodbc", mod)
    return calls


def test_fabric_sql_service_principal(fake_pyodbc, monkeypatch, tmp_path):
    monkeypatch.setenv("FABRIC_CLIENT_ID", "cid")
    monkeypatch.setenv("FABRIC_CLIENT_SECRET", "sec")
    src = {"type": "fabric_sql", "server": "x.datawarehouse.fabric.microsoft.com",
           "database": "WH", "table": "dbo.orders", "max_rows": 10, "auth": "service_principal"}
    df = load_source(src, tmp_path)
    assert list(df.columns) == ["id", "name"] and len(df) == 2
    assert fake_pyodbc["query"] == "SELECT TOP (10) * FROM dbo.orders"
    assert "Server=tcp:x.datawarehouse.fabric.microsoft.com,1433" in fake_pyodbc["conn_str"]
    assert "ActiveDirectoryServicePrincipal;UID=cid;PWD=sec" in fake_pyodbc["conn_str"]
    assert fake_pyodbc["closed"]


def test_fabric_sql_default_auth_uses_token(fake_pyodbc, monkeypatch, tmp_path):
    ident = types.ModuleType("azure.identity")

    class Cred:
        def get_token(self, scope):
            assert scope == "https://database.windows.net/.default"
            return types.SimpleNamespace(token="tok")

    ident.DefaultAzureCredential = Cred
    monkeypatch.setitem(sys.modules, "azure", types.ModuleType("azure"))
    monkeypatch.setitem(sys.modules, "azure.identity", ident)
    load_source({"type": "fabric_sql", "server": "s", "database": "d", "query": "SELECT 1"}, tmp_path)
    assert 1256 in fake_pyodbc["kw"]["attrs_before"]
    assert "Authentication" not in fake_pyodbc["conn_str"]


def test_fabric_sql_rejects_odd_table_names(fake_pyodbc, tmp_path):
    with pytest.raises(SourceError, match="invalid table name"):
        load_source({"type": "fabric_sql", "server": "s", "database": "d",
                     "table": "x; DROP TABLE y", "auth": "interactive"}, tmp_path)


def test_service_principal_without_env_vars(fake_pyodbc, monkeypatch, tmp_path):
    monkeypatch.delenv("FABRIC_CLIENT_ID", raising=False)
    with pytest.raises(SourceError, match="FABRIC_CLIENT_ID"):
        load_source({"type": "fabric_sql", "server": "s", "database": "d", "table": "t",
                     "auth": "service_principal"}, tmp_path)
