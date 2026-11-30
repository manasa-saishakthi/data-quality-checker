"""Run the real sample config and make sure every planted error is found."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from dq_checker import render_html, run

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("proj")
    shutil.copytree(ROOT / "config", tmp / "config")
    shutil.copy(ROOT / "sample_data" / "generate_sample_data.py", tmp / "gen.py")
    (tmp / "sample_data").mkdir()
    shutil.move(str(tmp / "gen.py"), tmp / "sample_data" / "generate_sample_data.py")
    subprocess.run([sys.executable, str(tmp / "sample_data" / "generate_sample_data.py")], check=True)
    return tmp


def test_sample_rules_find_every_planted_error(project):
    result = run(project / "config" / "sample_rules.yaml")
    got = {(r.dataset, r.check, r.target): (r.status, r.failed_rows) for r in result.results}

    expected = {
        ("customers", "unique", "customer_id"): ("fail", 2),
        ("customers", "not_null", "customer_id, name"): ("fail", 2),
        ("customers", "regex", "email"): ("fail", 3),
        ("customers", "allowed_values", "country"): ("warn", 1),
        ("inventory", "not_null", "product_id, product_name, category"): ("fail", 1),
        ("inventory", "in_range", "stock_qty"): ("fail", 2),
        ("inventory", "allowed_values", "category"): ("fail", 1),
        ("sales", "unique", "order_id"): ("fail", 5),
        ("sales", "not_null", "order_id, order_date, customer_id, product_id"): ("fail", 4),
        ("sales", "not_in_future", "order_date"): ("fail", 2),
        ("sales", "in_range", "quantity"): ("fail", 2),
        ("sales", "allowed_values", "region"): ("fail", 3),
        ("sales", "expression", "(row rule)"): ("fail", 3),
        ("sales", "foreign_key", "product_id"): ("fail", 2),
        ("sales", "foreign_key", "customer_id"): ("warn", 1),
    }
    for key, value in expected.items():
        assert got[key] == value, key
    assert got[("inventory", "freshness", "last_updated")][0] == "warn"
    assert got[("sales", "freshness", "order_date")][0] == "pass"
    assert not [r for r in result.results if r.status == "error"]
    assert result.status == "fail"

    html = render_html(result)
    assert "Snacks??" in html and "<script>alert" not in html


def test_report_escapes_html_in_data(project):
    import pandas as pd

    cfg = {"datasets": [{"name": "x", "checks": [{"check": "not_null", "column": "a"}]}]}
    df = pd.DataFrame({"a": [None], "b": ["<script>alert(1)</script>"]})
    html = render_html(run(cfg, dataframes={"x": df}))
    assert "<script>alert(1)" not in html
    assert "&lt;script&gt;alert(1)" in html


def test_cli_exit_codes(project):
    cmd = [sys.executable, "-m", "dq_checker", "run", str(project / "config" / "sample_rules.yaml"),
           "-o", str(project / "out"), "-q"]
    assert subprocess.run(cmd, cwd=ROOT).returncode == 1
    assert subprocess.run(cmd + ["--fail-on", "never"], cwd=ROOT).returncode == 0
    assert list((project / "out").glob("*.html"))
