"""data-quality-checker: catch bad data before it reaches your reports."""

from .checks import ALL_CHECKS, CheckResult
from .config import ConfigError, load_config
from .report import render_html, write_report
from .runner import RunResult, run

__all__ = [
    "ALL_CHECKS", "CheckResult", "ConfigError", "RunResult",
    "load_config", "render_html", "run", "write_report",
]
__version__ = "0.1.0"
