"""Configuration loading.

Settings come from a YAML file (``config/pipeline.yaml`` by default) and can be
overridden per key with environment variables named ``PINSTRIPE__SECTION__KEY``.
Relative paths are resolved against the repository root so commands behave the
same no matter which directory they are launched from.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = REPO_ROOT / "config" / "pipeline.yaml"
ENV_PREFIX = "PINSTRIPE__"


def _coerce(value: str) -> Any:
    """Parse an environment-variable string with YAML rules (ints, bools, lists...)."""
    return yaml.safe_load(value)


def _apply_env_overrides(raw: dict[str, Any], environ: dict[str, str]) -> dict[str, Any]:
    for key, value in environ.items():
        if not key.startswith(ENV_PREFIX):
            continue
        parts = [p.lower() for p in key[len(ENV_PREFIX) :].split("__") if p]
        if not parts:
            continue
        node = raw
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = _coerce(value)
    return raw


@dataclass(frozen=True)
class Settings:
    raw: dict[str, Any]
    config_path: Path
    root: Path = field(default=REPO_ROOT)

    # ---- convenience accessors -------------------------------------------------
    def section(self, name: str) -> dict[str, Any]:
        return dict(self.raw.get(name, {}) or {})

    def resolve(self, path_like: str | os.PathLike[str]) -> Path:
        p = Path(path_like)
        return p if p.is_absolute() else (self.root / p)

    @property
    def landing_dir(self) -> Path:
        return self.resolve(self.raw["paths"]["landing_dir"])

    @property
    def artifacts_dir(self) -> Path:
        return self.resolve(self.raw["paths"]["artifacts_dir"])

    @property
    def warehouse_path(self) -> Path:
        return self.resolve(self.raw["warehouse"]["path"])

    @property
    def focus_team_id(self) -> int:
        return int(self.raw["project"]["focus_team_id"])

    @property
    def ingest(self) -> dict[str, Any]:
        return self.section("ingest")

    @property
    def modeling(self) -> dict[str, Any]:
        return self.section("modeling")

    @property
    def dbt(self) -> dict[str, Any]:
        return self.section("dbt")


def load_settings(config_path: str | os.PathLike[str] | None = None, environ: dict[str, str] | None = None) -> Settings:
    path = Path(config_path or os.environ.get("PINSTRIPE_CONFIG", DEFAULT_CONFIG))
    if not path.is_absolute():
        path = (Path.cwd() / path) if (Path.cwd() / path).exists() else (REPO_ROOT / path)
    with path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    raw = _apply_env_overrides(raw, dict(os.environ if environ is None else environ))
    for required in ("ingest", "paths", "warehouse", "modeling", "dbt", "project"):
        if required not in raw:
            raise ValueError(f"config {path} is missing required section '{required}'")
    return Settings(raw=raw, config_path=path)
