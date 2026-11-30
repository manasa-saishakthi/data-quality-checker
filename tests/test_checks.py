from datetime import datetime

import pandas as pd
import pytest

from dq_checker import ConfigError, run
from dq_checker.checks import CheckContext, run_check

NOW = pd.Timestamp("2026-06-15 12:00")


def check(df, spec, datasets=None, history=None):
    ctx = CheckContext(datasets or {"t": df}, history, NOW)
    ctx.dataset_name = "t"
    return run_check("t", df, spec, ctx)


def test_not_null_counts_blank_strings():
    df = pd.DataFrame({"a": [1, None, 3, 4], "b": ["x", "  ", "", "y"]})
    r = check(df, {"check": "not_null", "columns": ["a", "b"]})
    assert r.status == "fail"
    assert r.failed_rows == 2  # row 1 (null + blank) and row 2 (empty string)


def test_unique_flags_every_duplicate_and_ignores_nulls():
    df = pd.DataFrame({"id": [1, 2, 2, None, None]})
    r = check(df, {"check": "unique", "column": "id"})
    assert r.failed_rows == 2


def test_unique_composite_key():
    df = pd.DataFrame({"a": [1, 1, 1], "b": ["x", "y", "x"]})
    assert check(df, {"check": "unique", "columns": ["a", "b"]}).failed_rows == 2


def test_in_range_flags_non_numeric_and_out_of_range():
    df = pd.DataFrame({"q": [5, -1, "abc", None, 2000]})
    r = check(df, {"check": "in_range", "column": "q", "min": 0, "max": 1000})
    assert r.failed_rows == 3


def test_allowed_values_case_and_int_float_keys():
    df = pd.DataFrame({"r": ["North", "north", "Nrth", None]})
    assert check(df, {"check": "allowed_values", "column": "r", "values": ["North"]}).failed_rows == 2
    assert check(df, {"check": "allowed_values", "column": "r", "values": ["North"],
                      "case_sensitive": False}).failed_rows == 1
    nums = pd.DataFrame({"code": [1.0, 2.0, None]})  # ints read as float due to null
    assert check(nums, {"check": "allowed_values", "column": "code", "values": [1, 2]}).status == "pass"


def test_regex_full_match():
    df = pd.DataFrame({"e": ["a@b.com", "bad", "x@y.io extra", None]})
    r = check(df, {"check": "regex", "column": "e", "pattern": r"[^@\s]+@[^@\s]+\.\w+"})
    assert r.failed_rows == 2


def test_invalid_regex_is_error_not_crash():
    df = pd.DataFrame({"e": ["a"]})
    assert check(df, {"check": "regex", "column": "e", "pattern": "("}).status == "error"


def test_dates():
    df = pd.DataFrame({"d": ["2026-06-01", "2026-13-01", "2026-07-01", None]})
    assert check(df, {"check": "valid_date", "column": "d", "format": "%Y-%m-%d"}).failed_rows == 1
    assert check(df, {"check": "not_in_future", "column": "d"}).failed_rows == 1


def test_freshness_ignores_future_dates():
    df = pd.DataFrame({"d": ["2026-06-01", "2030-01-01"]})
    r = check(df, {"check": "freshness", "column": "d", "max_age_days": 2})
    assert r.status == "fail"
    fresh = pd.DataFrame({"d": ["2026-06-15 08:00"]})
    assert check(fresh, {"check": "freshness", "column": "d", "max_age_hours": 6}).status == "pass"


def test_expression():
    df = pd.DataFrame({"q": [2, 3], "p": [1.5, 2.0], "amt": [3.0, 7.0]})
    r = check(df, {"check": "expression", "expression": "abs(q * p - amt) < 0.01"})
    assert r.failed_rows == 1
    assert "amt" in r.highlight


def test_foreign_key():
    orders = pd.DataFrame({"pid": ["P1", "P2", "P9", None]})
    products = pd.DataFrame({"pid": ["P1", "P2"]})
    r = check(orders, {"check": "foreign_key", "column": "pid", "ref_dataset": "products"},
              datasets={"t": orders, "products": products})
    assert r.failed_rows == 1


def test_threshold_and_severity():
    df = pd.DataFrame({"a": [None] + [1] * 99})
    assert check(df, {"check": "not_null", "column": "a", "max_failure_pct": 1}).status == "pass"
    assert check(df, {"check": "not_null", "column": "a", "severity": "warn"}).status == "warn"


def test_missing_column_is_error():
    df = pd.DataFrame({"a": [1]})
    r = check(df, {"check": "not_null", "column": "zzz"})
    assert r.status == "error" and "zzz" in r.message


def test_row_count_change_uses_history():
    df = pd.DataFrame({"a": range(60)})
    spec = {"check": "row_count_change", "max_change_pct": 30, "direction": "decrease"}
    assert check(df, spec, history={}).status == "pass"  # baseline
    assert check(df, spec, history={"t": [{"row_count": 100}]}).status == "fail"  # -40%
    assert check(df, spec, history={"t": [{"row_count": 10}]}).status == "pass"  # growth ok
    assert check(df, spec, history=None).status == "error"  # history not configured


def test_config_validation():
    with pytest.raises(ConfigError, match="unknown check"):
        run({"datasets": [{"name": "x", "checks": [{"check": "nope"}]}]})
    with pytest.raises(ConfigError, match="used twice"):
        run({"datasets": [{"name": "x"}, {"name": "x"}]})


def test_env_vars_in_config(monkeypatch, tmp_path):
    (tmp_path / "d.csv").write_text("a\n1\n2\n")
    monkeypatch.setenv("DQ_TEST_FILE", "d.csv")
    cfg = {"datasets": [{"name": "d", "source": {"type": "csv", "path": "${DQ_TEST_FILE}"},
                         "checks": [{"check": "row_count", "min": "${MIN_ROWS:-2}"}]}]}
    # env values arrive as strings; numeric settings must still work
    result = run(cfg, base_dir=tmp_path)
    assert result.status == "pass", [r.message for r in result.results]
    monkeypatch.setenv("MIN_ROWS", "5")
    assert run(cfg, base_dir=tmp_path).status == "fail"


def test_dataframes_passed_in_and_load_errors():
    cfg = {"datasets": [
        {"name": "mem", "checks": [{"check": "row_count", "min": 1}]},
        {"name": "missing", "source": {"type": "csv", "path": "does_not_exist.csv"}},
    ]}
    result = run(cfg, dataframes={"mem": pd.DataFrame({"a": [1]})}, now=datetime(2026, 1, 1))
    statuses = {(r.dataset, r.check): r.status for r in result.results}
    assert statuses[("mem", "row_count")] == "pass"
    assert statuses[("missing", "load")] == "error"
    assert result.exit_code("fail") == 1
    assert result.exit_code("never") == 0
