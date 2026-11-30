"""Data quality checks.

There are two kinds of checks:

* **Row checks** look at every row and flag the ones that break a rule
  (e.g. a missing customer_id). The result says how many rows failed and
  keeps a small sample of them for the report.
* **Table checks** look at the dataset as a whole (e.g. "is there at least
  100 rows?" or "was the data updated in the last 2 days?").

Every check in a config looks like::

    - check: not_null            # which check to run
      columns: [order_id]        # what it applies to
      severity: fail             # "fail" (default) or "warn"
      max_failure_pct: 0         # row checks only: % of bad rows tolerated
      description: "..."         # optional, shown in the report
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Callable

import pandas as pd

SAMPLE_LIMIT = 10
SEVERITIES = ("fail", "warn")


# --------------------------------------------------------------------------
# Result objects
# --------------------------------------------------------------------------


@dataclass
class CheckResult:
    dataset: str
    check: str
    target: str
    severity: str
    status: str  # "pass" | "warn" | "fail" | "error"
    description: str
    message: str = ""
    failed_rows: int = 0
    total_rows: int = 0
    sample: pd.DataFrame | None = field(default=None, repr=False)
    highlight: list[str] = field(default_factory=list)

    @property
    def failed_pct(self) -> float:
        return 100.0 * self.failed_rows / self.total_rows if self.total_rows else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "dataset": self.dataset,
            "check": self.check,
            "target": self.target,
            "severity": self.severity,
            "status": self.status,
            "description": self.description,
            "message": self.message,
            "failed_rows": self.failed_rows,
            "total_rows": self.total_rows,
            "failed_pct": round(self.failed_pct, 4),
        }


class CheckContext:
    """Shared state that checks can use (other datasets, run history, clock)."""

    def __init__(
        self,
        datasets: dict[str, pd.DataFrame],
        history: dict[str, list[dict]] | None,
        now: pd.Timestamp,
    ):
        self.datasets = datasets
        self.history = history  # None means history is not configured
        self.now = now
        self.dataset_name = ""


class CheckError(Exception):
    """A check could not run (bad config, missing column, ...)."""


@dataclass
class TableOutcome:
    passed: bool
    message: str
    description: str


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _num(spec: dict, key: str) -> float | None:
    """Read a numeric setting; accepts strings (e.g. from ${ENV_VARS})."""
    value = spec.get(key)
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        raise CheckError(f"'{key}' must be a number, got {value!r}") from None


def _fmt_num(x: float) -> str:
    return f"{x:,.0f}" if float(x).is_integer() else f"{x:,}"


def _columns(spec: dict) -> list[str]:
    if "columns" in spec:
        cols = spec["columns"]
        return [cols] if isinstance(cols, str) else list(cols)
    if "column" in spec:
        return [spec["column"]]
    raise CheckError(f"check '{spec['check']}' needs 'column' or 'columns'")


def _one_column(spec: dict) -> str:
    cols = _columns(spec)
    if len(cols) != 1:
        raise CheckError(f"check '{spec['check']}' takes exactly one column")
    return cols[0]


def _require(df: pd.DataFrame, cols: list[str]) -> None:
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise CheckError(f"column(s) not found: {', '.join(missing)}")


def _is_blank(s: pd.Series) -> pd.Series:
    """True for nulls and for empty / whitespace-only strings."""
    mask = s.isna()
    if s.dtype == object or pd.api.types.is_string_dtype(s):
        blank = s.astype("string").str.strip().eq("").fillna(False)
        mask = mask | blank.astype(bool)
    return mask.astype(bool)


def _as_keys(s: pd.Series) -> pd.Series:
    """Normalise values to strings for comparing keys/codes.

    Avoids "1.0" vs "1" mismatches when an integer column was read as float
    because it contains nulls.
    """
    if pd.api.types.is_float_dtype(s):
        non_null = s.dropna()
        if len(non_null) == 0 or (non_null % 1 == 0).all():
            s = s.astype("Int64")
    return s.astype("string").str.strip()


def _to_datetime(s: pd.Series, fmt: str | None = None) -> pd.Series:
    if pd.api.types.is_datetime64_any_dtype(s):
        parsed = s
    else:
        parsed = pd.to_datetime(s, format=fmt or "mixed", errors="coerce")
    if getattr(parsed.dt, "tz", None) is not None:
        parsed = parsed.dt.tz_convert("UTC").dt.tz_localize(None)
    return parsed


def _fmt_age(delta: timedelta) -> str:
    hours = delta.total_seconds() / 3600
    if hours < 48:
        return f"{hours:.1f} hours"
    return f"{hours / 24:.1f} days"


# --------------------------------------------------------------------------
# Row checks: return (bad_rows_mask, description, columns_to_highlight)
# --------------------------------------------------------------------------

RowResult = tuple[pd.Series, str, list[str]]


def check_not_null(df, spec, ctx) -> RowResult:
    cols = _columns(spec)
    _require(df, cols)
    mask = pd.Series(False, index=df.index)
    for c in cols:
        mask |= _is_blank(df[c])
    return mask, f"No missing values in {', '.join(cols)}", cols


def check_unique(df, spec, ctx) -> RowResult:
    cols = _columns(spec)
    _require(df, cols)
    mask = df.duplicated(subset=cols, keep=False)
    if spec.get("ignore_nulls", True):
        mask &= ~df[cols].isna().any(axis=1)
    label = " + ".join(cols)
    return mask, f"{label} must be unique", cols


def check_in_range(df, spec, ctx) -> RowResult:
    col = _one_column(spec)
    _require(df, [col])
    lo, hi = _num(spec, "min"), _num(spec, "max")
    if lo is None and hi is None:
        raise CheckError("in_range needs 'min' and/or 'max'")
    present = ~_is_blank(df[col])
    num = pd.to_numeric(df[col], errors="coerce")
    bad = present & num.isna()  # present but not a number
    if lo is not None:
        bad |= num < lo
    if hi is not None:
        bad |= num > hi
    if lo is not None and hi is not None:
        desc = f"{col} between {lo:g} and {hi:g}"
    elif lo is not None:
        desc = f"{col} >= {lo:g}"
    else:
        desc = f"{col} <= {hi:g}"
    return bad, desc, [col]


def check_allowed_values(df, spec, ctx) -> RowResult:
    col = _one_column(spec)
    _require(df, [col])
    values = spec.get("values")
    if not values:
        raise CheckError("allowed_values needs a 'values' list")
    present = ~_is_blank(df[col])
    keys = _as_keys(df[col])
    allowed = pd.Series([str(v).strip() for v in values], dtype="string")
    if not spec.get("case_sensitive", True):
        keys, allowed = keys.str.lower(), allowed.str.lower()
    bad = present & ~keys.isin(set(allowed)).fillna(False).astype(bool)
    shown = ", ".join(str(v) for v in values[:8]) + (" ..." if len(values) > 8 else "")
    return bad, f"{col} must be one of: {shown}", [col]


def check_regex(df, spec, ctx) -> RowResult:
    col = _one_column(spec)
    _require(df, [col])
    pattern = spec.get("pattern")
    if not pattern:
        raise CheckError("regex needs a 'pattern'")
    try:
        re.compile(pattern)
    except re.error as exc:
        raise CheckError(f"invalid regex: {exc}") from exc
    present = ~_is_blank(df[col])
    ok = df[col].astype("string").str.strip().str.fullmatch(pattern).fillna(False).astype(bool)
    bad = present & ~ok
    return bad, f"{col} must match pattern {pattern}", [col]


def check_valid_date(df, spec, ctx) -> RowResult:
    col = _one_column(spec)
    _require(df, [col])
    fmt = spec.get("format")
    present = ~_is_blank(df[col])
    bad = present & _to_datetime(df[col], fmt).isna()
    desc = f"{col} must be a valid date" + (f" ({fmt})" if fmt else "")
    return bad, desc, [col]


def check_not_in_future(df, spec, ctx) -> RowResult:
    col = _one_column(spec)
    _require(df, [col])
    parsed = _to_datetime(df[col], spec.get("format"))
    bad = (parsed > ctx.now).fillna(False).astype(bool)
    return bad, f"{col} must not be in the future", [col]


def check_expression(df, spec, ctx) -> RowResult:
    expr = spec.get("expression")
    if not expr:
        raise CheckError("expression needs an 'expression'")
    try:
        res = df.eval(expr)
    except Exception as exc:  # pandas raises many different types here
        raise CheckError(f"could not evaluate expression: {exc}") from exc
    if not isinstance(res, pd.Series):
        res = pd.Series(res, index=df.index)
    bad = ~res.fillna(False).astype(bool)
    highlight = [c for c in spec.get("columns", []) if c in df.columns] or [
        c for c in df.columns if re.search(rf"\b{re.escape(str(c))}\b", expr)
    ]
    return bad, f"Rows must satisfy: {expr}", highlight


def check_foreign_key(df, spec, ctx) -> RowResult:
    col = _one_column(spec)
    _require(df, [col])
    ref_name = spec.get("ref_dataset")
    if not ref_name:
        raise CheckError("foreign_key needs 'ref_dataset'")
    if ref_name not in ctx.datasets:
        raise CheckError(f"reference dataset '{ref_name}' is not loaded")
    ref_df = ctx.datasets[ref_name]
    ref_col = spec.get("ref_column", col)
    _require(ref_df, [ref_col])
    ref_keys = set(_as_keys(ref_df[ref_col]).dropna())
    present = ~_is_blank(df[col])
    bad = present & ~_as_keys(df[col]).isin(ref_keys).fillna(False).astype(bool)
    return bad, f"{col} must exist in {ref_name}.{ref_col}", [col]


ROW_CHECKS: dict[str, Callable[..., RowResult]] = {
    "not_null": check_not_null,
    "unique": check_unique,
    "in_range": check_in_range,
    "allowed_values": check_allowed_values,
    "regex": check_regex,
    "valid_date": check_valid_date,
    "not_in_future": check_not_in_future,
    "expression": check_expression,
    "foreign_key": check_foreign_key,
}


# --------------------------------------------------------------------------
# Table checks: return TableOutcome
# --------------------------------------------------------------------------


def check_row_count(df, spec, ctx) -> TableOutcome:
    lo, hi = _num(spec, "min"), _num(spec, "max")
    if lo is None and hi is None:
        raise CheckError("row_count needs 'min' and/or 'max'")
    n = len(df)
    passed = (lo is None or n >= lo) and (hi is None or n <= hi)
    if lo is not None and hi is not None:
        desc = f"Row count between {_fmt_num(lo)} and {_fmt_num(hi)}"
    elif lo is not None:
        desc = f"At least {_fmt_num(lo)} rows"
    else:
        desc = f"At most {_fmt_num(hi)} rows"
    return TableOutcome(passed, f"{n:,} rows", desc)


def check_columns_exist(df, spec, ctx) -> TableOutcome:
    cols = _columns(spec)
    missing = [c for c in cols if c not in df.columns]
    msg = "All expected columns present" if not missing else f"Missing: {', '.join(missing)}"
    return TableOutcome(not missing, msg, f"Expected columns: {', '.join(cols)}")


def check_freshness(df, spec, ctx) -> TableOutcome:
    col = _one_column(spec)
    _require(df, [col])
    hours = (_num(spec, "max_age_hours") or 0) + 24 * (_num(spec, "max_age_days") or 0)
    if hours <= 0:
        raise CheckError("freshness needs 'max_age_hours' or 'max_age_days'")
    limit = timedelta(hours=hours)
    parsed = _to_datetime(df[col], spec.get("format"))
    # Future-dated rows are bad data, not proof of freshness; ignore them here
    # (use not_in_future to flag them).
    latest = parsed[parsed <= ctx.now].max()
    desc = f"Newest {col} is less than {_fmt_age(limit)} old"
    if pd.isna(latest):
        return TableOutcome(False, f"No valid past dates found in {col}", desc)
    age = ctx.now - latest
    msg = f"Newest value {latest:%Y-%m-%d %H:%M} ({_fmt_age(max(age, timedelta(0)))} old)"
    return TableOutcome(age <= limit, msg, desc)


def check_row_count_change(df, spec, ctx) -> TableOutcome:
    max_pct = _num(spec, "max_change_pct")
    if max_pct is None:
        raise CheckError("row_count_change needs 'max_change_pct'")
    if ctx.history is None:
        raise CheckError("row_count_change needs 'history_file' set in the config")
    direction = spec.get("direction", "any")  # any | decrease | increase
    label = {"decrease": "drop", "increase": "grow"}.get(direction, "change")
    desc = f"Row count does not {label} more than {max_pct:g}% since last run"
    previous = ctx.history.get(ctx.dataset_name) or []
    n = len(df)
    if not previous:
        return TableOutcome(True, f"{n:,} rows; first run, saved as baseline", desc)
    prev = int(previous[-1]["row_count"])
    if prev == 0:
        pct = 0.0 if n == 0 else float("inf")
    else:
        pct = (n - prev) / prev * 100
    if direction == "decrease":
        passed = pct >= -max_pct
    elif direction == "increase":
        passed = pct <= max_pct
    else:
        passed = abs(pct) <= max_pct
    return TableOutcome(passed, f"{prev:,} → {n:,} rows ({pct:+.1f}%)", desc)


TABLE_CHECKS: dict[str, Callable[..., TableOutcome]] = {
    "row_count": check_row_count,
    "columns_exist": check_columns_exist,
    "freshness": check_freshness,
    "row_count_change": check_row_count_change,
}

ALL_CHECKS = sorted({*ROW_CHECKS, *TABLE_CHECKS})


# --------------------------------------------------------------------------
# Running a single check
# --------------------------------------------------------------------------


def _target_label(spec: dict) -> str:
    if "columns" in spec:
        cols = spec["columns"]
        return cols if isinstance(cols, str) else ", ".join(map(str, cols))
    if "column" in spec:
        return str(spec["column"])
    if spec.get("check") == "expression":
        return "(row rule)"
    return "(table)"


def run_check(dataset: str, df: pd.DataFrame, spec: dict, ctx: CheckContext) -> CheckResult:
    kind = spec["check"]
    severity = spec.get("severity", "fail")
    result = CheckResult(
        dataset=dataset,
        check=kind,
        target=_target_label(spec),
        severity=severity,
        status="pass",
        description=spec.get("description", kind),
        total_rows=len(df),
    )
    try:
        if kind in ROW_CHECKS:
            mask, desc, highlight = ROW_CHECKS[kind](df, spec, ctx)
            mask = mask.fillna(False).astype(bool)
            failed = int(mask.sum())
            allowed_pct = _num(spec, "max_failure_pct") or 0.0
            result.failed_rows = failed
            result.highlight = highlight
            result.description = spec.get("description", desc)
            if failed == 0:
                result.message = "All rows passed"
            else:
                result.message = f"{failed:,} of {len(df):,} rows failed ({result.failed_pct:.2f}%)"
                if allowed_pct:
                    result.message += f"; up to {allowed_pct:g}% allowed"
                result.sample = df.loc[mask].head(SAMPLE_LIMIT)
                if result.failed_pct > allowed_pct:
                    result.status = severity
        elif kind in TABLE_CHECKS:
            outcome = TABLE_CHECKS[kind](df, spec, ctx)
            result.description = spec.get("description", outcome.description)
            result.message = outcome.message
            if not outcome.passed:
                result.status = severity
        else:
            raise CheckError(f"unknown check '{kind}'")
    except CheckError as exc:
        result.status = "error"
        result.message = str(exc)
    except Exception as exc:  # never let one broken check stop the whole run
        result.status = "error"
        result.message = f"{type(exc).__name__}: {exc}"
    return result
