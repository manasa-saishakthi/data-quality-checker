# Data Quality Checker

Catch bad data **before** it reaches your reports and dashboards.

You describe the rules for each dataset in a simple YAML file, such as "order_id
must be unique", "amount can't be negative" or "data must be less than a day
old". The checker then:

- runs every rule and finds the exact rows that break it,
- writes a clean **HTML report** that the business can read, plus JSON,
- returns a **pass/fail exit code**, so a pipeline can stop before bad data
  is published,
- runs **locally** on CSV, Excel or Parquet files, or **inside Microsoft
  Fabric** on Lakehouse tables and Warehouses.

![Status: pass / warn / fail per check, with example bad rows highlighted](docs/report-screenshot.png)

---

## Quick start (5 minutes, sample data)

```bash
pip install -e ".[dev]"
python sample_data/generate_sample_data.py      # fake data with planted errors
dq run config/sample_rules.yaml                 # or: python -m dq_checker run ...
```

Open the report printed at the end (`reports/dq_report_<run>.html`). It
should find every error planted in the sample data: duplicate orders,
missing customers, negative stock, future dates, misspelled regions, unknown
products, wrong amounts, bad emails and stale inventory.

Run the tests with `pytest`.

---

## Writing rules

```yaml
title: Daily Sales Quality
history_file: dq_history.json     # optional; needed for row_count_change

datasets:
  - name: sales
    source:
      type: csv                   # csv | excel | parquet | spark_table | fabric_sql
      path: data/sales.csv
    checks:
      - check: unique
        column: order_id
      - check: in_range
        column: amount
        min: 0
        severity: warn            # fail (default) or warn
        max_failure_pct: 0.5      # tolerate up to 0.5% bad rows
        description: Amounts are not negative   # optional, shown in report
```

### Available checks

| Check | What it catches | Settings |
|---|---|---|
| `not_null` | Missing or blank values | `column` / `columns` |
| `unique` | Duplicate keys (also composite keys) | `column` / `columns`, `ignore_nulls` (default true) |
| `in_range` | Numbers too small or too large, or not numbers at all | `column`, `min`, `max` |
| `allowed_values` | Codes or categories that aren't on the list | `column`, `values`, `case_sensitive` (default true) |
| `regex` | Wrong format (emails, phone numbers, IDs, ...) | `column`, `pattern` (must match the whole value) |
| `valid_date` | Dates that can't be parsed | `column`, `format` (e.g. `"%Y-%m-%d"`) |
| `not_in_future` | Dates in the future | `column`, `format` |
| `expression` | Any row-level business rule | `expression`, e.g. `abs(qty * price - amount) < 0.01` |
| `foreign_key` | Values missing from another dataset | `column`, `ref_dataset`, `ref_column` |
| `row_count` | Too few or too many rows | `min`, `max` |
| `row_count_change` | Sudden drop or spike since the last run | `max_change_pct`, `direction` (`any` / `decrease` / `increase`) |
| `freshness` | Stale data (the newest date is too old) | `column`, `max_age_hours` / `max_age_days` |
| `columns_exist` | Schema changes and missing columns | `columns` |

Every check also accepts `severity`, `description`, and, for row checks,
`max_failure_pct`.

**Statuses:** *Passed*; *Warning* (a `warn` check found problems);
*Failed* (a `fail` check found problems); *Error* (the check couldn't run,
e.g. a missing column or an unreachable source. Treat it like a failure).

**Secrets and settings:** any value can use `${ENV_VAR}` or
`${ENV_VAR:-default}`.

---

## Running in Microsoft Fabric

### One-time setup

1. **Build the package** on any machine with Python:
   ```bash
   pip wheel . --no-deps -w dist
   ```
   This creates `dist/data_quality_checker-0.1.0-py3-none-any.whl`.
2. In your Lakehouse, go to **Files**, create a folder `dq`, and upload:
   - the `.whl` file,
   - your rules file (start from `config/fabric_rules.yaml` and change the
     table and column names to yours).
3. **Import the notebook** `fabric/DataQualityCheck.ipynb` into your workspace
   (Workspace → Import → Notebook) and attach the Lakehouse as its
   **default lakehouse**.
4. *(Recommended for scheduled runs)* Create a Fabric **Environment**, add
   the `.whl` under *Custom libraries*, publish it, and select it in the
   notebook. Then remove the `%pip install` cell. Inline `%pip` is turned
   off by default when a pipeline runs a notebook.

### What the notebook does

1. Runs your rules against Lakehouse tables (`source.type: spark_table`).
2. Saves the HTML report to `Files/dq/reports/` and shows it in the notebook.
3. Appends one row per check to the Delta table **`dq_results`**. You can
   build a Power BI report on it to track data quality over time.
4. **Raises an error when checks fail**, so the notebook fails.

### Blocking bad data in a pipeline

In a Data Pipeline, add a **Notebook activity** for `DataQualityCheck` after
your load steps and before the steps that refresh reports. Connect the next
activity **On success**. When data is bad, the pipeline stops, and the
`dq_results` table and the HTML report show why. The parameters cell
(`config_path`, `fail_on`, ...) can be overridden from the pipeline.

### Big tables

The checker reads data into pandas, which is fine up to a few million rows
in a normal Fabric node. For bigger tables, check only recent data with
`query:` (e.g. `WHERE order_date >= date_sub(current_date(), 7)`) or cap the
rows with `max_rows:`.

### From outside Fabric (laptop, VM, Azure DevOps)

Use `source.type: fabric_sql` with the SQL connection string of your
Warehouse or Lakehouse SQL analytics endpoint:

```bash
pip install ".[fabric]"   # plus Microsoft ODBC Driver 18 for SQL Server
```

`auth` can be:

- `default`: uses `az login`, a managed identity or VS Code sign-in.
- `interactive`: opens a browser sign-in.
- `service_principal`: reads the `FABRIC_CLIENT_ID` and `FABRIC_CLIENT_SECRET`
  environment variables.

---

## Using it from Python

```python
from dq_checker import run, write_report

result = run("config/sample_rules.yaml")              # or pass a dict
result = run(cfg, dataframes={"sales": my_pandas_df}) # check DataFrames directly

print(result.status)            # pass | warn | error | fail
result.to_dataframe()           # one row per check
write_report(result, "reports") # HTML + JSON
```

## Command line

```
dq run CONFIG [-o reports] [--fail-on fail|warn|never] [--no-history] [-q]
dq checks          # list available checks
```

Exit code `0` means OK, `1` means checks failed (or warned, with
`--fail-on warn`), and `2` means the config file is invalid.

## Project layout

```
dq_checker/       the package (checks, config, sources, runner, report, cli)
config/           sample_rules.yaml (local demo) and fabric_rules.yaml (template)
fabric/           DataQualityCheck.ipynb, the notebook to import into Fabric
sample_data/      generator for fake data with planted errors
tests/            pytest suite
```
