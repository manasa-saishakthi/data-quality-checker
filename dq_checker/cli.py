"""Command line: ``dq run config.yaml``."""

from __future__ import annotations

import argparse
import sys

from .checks import ALL_CHECKS
from .config import ConfigError
from .report import STATUS_LABEL, write_report
from .runner import run

ICON = {"pass": "OK  ", "warn": "WARN", "fail": "FAIL", "error": "ERR "}


def _print_summary(result) -> None:
    for ds in result.datasets:
        rows = f"{ds.rows:,} rows" if ds.rows is not None else "not loaded"
        print(f"\n{ds.name}  ({rows})")
        for r in result.results_for(ds.name):
            target = r.target if len(r.target) <= 24 else r.target[:21] + "..."
            print(f"  [{ICON[r.status]}] {r.check:<18} {target:<24} {r.message}")
    c = result.counts()
    print(
        f"\nOverall: {STATUS_LABEL[result.status].upper()}  "
        f"({c['pass']} passed, {c['warn']} warnings, {c['fail']} failed, {c['error']} errors)"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dq", description="Data quality checks for your datasets.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="run the checks in a config file")
    p_run.add_argument("config", help="path to the YAML rules file")
    p_run.add_argument("-o", "--output-dir", default="reports", help="where to write the report (default: reports)")
    p_run.add_argument(
        "--fail-on", choices=["fail", "warn", "never"], default="fail",
        help="exit with code 1 when there are failures (default), warnings too, or never",
    )
    p_run.add_argument("--no-history", action="store_true", help="don't record row counts for this run")
    p_run.add_argument("-q", "--quiet", action="store_true", help="don't print the summary")

    sub.add_parser("checks", help="list the available checks")

    args = parser.parse_args(argv)

    if args.command == "checks":
        print("\n".join(ALL_CHECKS))
        return 0

    try:
        result = run(args.config, save_history=not args.no_history)
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2

    paths = write_report(result, args.output_dir)
    if not args.quiet:
        _print_summary(result)
        print(f"Report: {paths['html']}")
    return result.exit_code(args.fail_on)


if __name__ == "__main__":
    sys.exit(main())
