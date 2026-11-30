"""Load and validate a rules config (YAML file or Python dict).

Any string may reference environment variables as ``${NAME}`` or
``${NAME:-default}`` so secrets and server names stay out of the file.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml

from .checks import ALL_CHECKS, SEVERITIES

_ENV_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


class ConfigError(ValueError):
    pass


def _expand_env(value: Any) -> Any:
    if isinstance(value, str):

        def repl(m: re.Match) -> str:
            name, default = m.group(1), m.group(2)
            if name in os.environ:
                return os.environ[name]
            if default is not None:
                return default
            raise ConfigError(f"environment variable '{name}' is not set")

        return _ENV_VAR.sub(repl, value)
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    return value


def validate(cfg: Any) -> None:
    if not isinstance(cfg, dict):
        raise ConfigError("config must be a mapping at the top level")
    datasets = cfg.get("datasets")
    if not isinstance(datasets, list) or not datasets:
        raise ConfigError("'datasets' must be a non-empty list")
    seen: set[str] = set()
    for i, ds in enumerate(datasets):
        where = f"datasets[{i}]"
        if not isinstance(ds, dict) or not ds.get("name"):
            raise ConfigError(f"{where} must have a 'name'")
        name = ds["name"]
        if name in seen:
            raise ConfigError(f"dataset name '{name}' is used twice")
        seen.add(name)
        source = ds.get("source")
        if source is not None and (not isinstance(source, dict) or "type" not in source):
            raise ConfigError(f"dataset '{name}': 'source' must have a 'type'")
        checks = ds.get("checks", [])
        if not isinstance(checks, list):
            raise ConfigError(f"dataset '{name}': 'checks' must be a list")
        for j, chk in enumerate(checks):
            cwhere = f"dataset '{name}', check #{j + 1}"
            if not isinstance(chk, dict) or "check" not in chk:
                raise ConfigError(f"{cwhere}: each check needs a 'check' key")
            if chk["check"] not in ALL_CHECKS:
                raise ConfigError(
                    f"{cwhere}: unknown check '{chk['check']}'. "
                    f"Available: {', '.join(ALL_CHECKS)}"
                )
            sev = chk.get("severity", "fail")
            if sev not in SEVERITIES:
                raise ConfigError(f"{cwhere}: severity must be one of {SEVERITIES}")


def load_config(source: str | Path | dict, base_dir: str | Path | None = None) -> tuple[dict, Path]:
    """Return (config, base_dir). Relative file paths resolve against base_dir."""
    if isinstance(source, dict):
        cfg = source
        base = Path(base_dir) if base_dir else Path.cwd()
    else:
        path = Path(source)
        if not path.exists():
            raise ConfigError(f"config file not found: {path}")
        try:
            cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise ConfigError(f"invalid YAML in {path}: {exc}") from exc
        base = Path(base_dir) if base_dir else path.parent
    cfg = _expand_env(cfg)
    validate(cfg)
    return cfg, base.resolve()
