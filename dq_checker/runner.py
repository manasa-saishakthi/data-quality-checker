"""Run every check in a config and collect the results."""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pandas as pd

from .checks import CheckContext, CheckResult, run_check
from .config import load_config
from .sources import describe_source, load_source

STATUS_ORDER = ["pass", "warn", "error", "fail"]  # worst last
HISTORY_KEEP = 60


@dataclass
class DatasetSummary:
    name: str
    source: str
    rows: int | None = None
    columns: int | None = None
    load_seconds: float = 0.0
    error: str | None = None


@dataclass
class RunResult:
    title: str
    run_id: str
    started_at: datetime
    finished_at: datetime
    datasets: list[DatasetSummary] = field(default_factory=list)
    results: list[CheckResult] = field(default_factory=list)

    @property
    def status(self) -> str:
        worst = 0
        for r in self.results:
            worst = max(worst, STATUS_ORDER.index(r.status))
        return STATUS_ORDER[worst]

    def counts(self) -> dict[str, int]:
        out = {s: 0 for s in STATUS_ORDER}
        for r in self.results:
            out[r.status] += 1
        return out

    def results_for(self, dataset: str) -> list[CheckResult]:
        return [r for r in self.results if r.dataset == dataset]

    def dataset_status(self, dataset: str) -> str:
        worst = 0
        for r in self.results_for(dataset):
            worst = max(worst, STATUS_ORDER.index(r.status))
        return STATUS_ORDER[worst]

    def exit_code(self, fail_on: str = "fail") -> int:
        """0 = OK, 1 = problems at or above the `fail_on` level."""
        if fail_on == "never":
            return 0
        counts = self.counts()
        bad = counts["fail"] + counts["error"]
        if fail_on == "warn":
            bad += counts["warn"]
        return 1 if bad else 0

    def to_dataframe(self) -> pd.DataFrame:
        """One row per check; handy for saving to a Fabric Lakehouse table."""
        rows = []
        for r in self.results:
            row = r.to_dict()
            row.update(run_id=self.run_id, run_title=self.title, run_started_at=self.started_at)
            rows.append(row)
        cols = ["run_id", "run_title", "run_started_at", "dataset", "check", "target",
                "severity", "status", "failed_rows", "total_rows", "failed_pct",
                "description", "message"]
        return pd.DataFrame(rows, columns=cols)

    def to_dict(self) -> dict:
        return {
            "title": self.title,
            "run_id": self.run_id,
            "status": self.status,
            "started_at": self.started_at.isoformat(timespec="seconds"),
            "finished_at": self.finished_at.isoformat(timespec="seconds"),
            "counts": self.counts(),
            "datasets": [d.__dict__ for d in self.datasets],
            "results": [r.to_dict() for r in self.results],
        }


def _load_history(path: Path | None) -> dict | None:
    if path is None:
        return None
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def _save_history(path: Path, history: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(history, indent=2), encoding="utf-8")


def run(
    config: str | Path | dict,
    dataframes: dict[str, pd.DataFrame] | None = None,
    base_dir: str | Path | None = None,
    now: datetime | None = None,
    save_history: bool = True,
) -> RunResult:
    """Run all checks.

    Args:
        config: path to a YAML file, or the config as a dict.
        dataframes: optional {dataset_name: DataFrame}; used instead of the
            dataset's ``source`` (useful in notebooks and tests).
        base_dir: folder that relative paths resolve against
            (defaults to the config file's folder).
        now: override the current time (for tests).
        save_history: record row counts for ``row_count_change`` checks.
    """
    cfg, base = load_config(config, base_dir)
    dataframes = dataframes or {}
    started = datetime.now()
    clock = pd.Timestamp(now) if now is not None else pd.Timestamp.now()

    history_path = None
    if cfg.get("history_file"):
        history_path = Path(cfg["history_file"])
        if not history_path.is_absolute():
            history_path = base / history_path
    history = _load_history(history_path)

    # 1. Load every dataset first so foreign_key checks can see each other.
    loaded: dict[str, pd.DataFrame] = {}
    summaries: list[DatasetSummary] = []
    results: list[CheckResult] = []
    for ds in cfg["datasets"]:
        name = ds["name"]
        summary = DatasetSummary(name=name, source=describe_source(ds.get("source")))
        t0 = time.perf_counter()
        try:
            if name in dataframes:
                df = dataframes[name]
                summary.source = "in-memory DataFrame"
            elif ds.get("source"):
                df = load_source(ds["source"], base)
            else:
                raise ValueError("no 'source' in config and no DataFrame passed in")
            loaded[name] = df
            summary.rows, summary.columns = df.shape
        except Exception as exc:
            summary.error = f"{type(exc).__name__}: {exc}"
            results.append(
                CheckResult(
                    dataset=name, check="load", target="(table)", severity="fail",
                    status="error", description="Dataset can be loaded",
                    message=summary.error,
                )
            )
        summary.load_seconds = round(time.perf_counter() - t0, 3)
        summaries.append(summary)

    # 2. Run the checks.
    ctx = CheckContext(loaded, history, clock)
    for ds in cfg["datasets"]:
        name = ds["name"]
        if name not in loaded:
            continue
        ctx.dataset_name = name
        for spec in ds.get("checks", []):
            results.append(run_check(name, loaded[name], spec, ctx))

    # 3. Remember row counts for next time.
    if history_path is not None and save_history and history is not None:
        stamp = started.isoformat(timespec="seconds")
        for name, df in loaded.items():
            entries = history.setdefault(name, [])
            entries.append({"run_at": stamp, "row_count": int(len(df))})
            del entries[:-HISTORY_KEEP]
        _save_history(history_path, history)

    return RunResult(
        title=cfg.get("title", "Data Quality Report"),
        run_id=f"{started:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}",
        started_at=started,
        finished_at=datetime.now(),
        datasets=summaries,
        results=results,
    )
