"""Orchestration: the steps of the pipeline and the order they run in.

    extract -> load -> dbt (pre-model) -> train -> score -> dbt (post-model)

dbt runs twice because model scores are an input to the analytics marts:
the first pass builds everything up to the ML feature table, Python trains
and writes scores to ``ml.*``, and the second pass (``tag:post_model``)
builds win probability, leverage and bullpen marts on top of the scores.
Each step is idempotent, so any step can be re-run on its own.
"""

from __future__ import annotations

import json
import os
from contextlib import contextmanager

from pinstripe import warehouse
from pinstripe.config import Settings
from pinstripe.logging_utils import get_logger, kv

log = get_logger(__name__)


@contextmanager
def _dbt_env(settings: Settings):
    previous = os.environ.get("PINSTRIPE_DUCKDB_PATH")
    os.environ["PINSTRIPE_DUCKDB_PATH"] = str(settings.warehouse_path)
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("PINSTRIPE_DUCKDB_PATH", None)
        else:
            os.environ["PINSTRIPE_DUCKDB_PATH"] = previous


def _release_dbt_duckdb_handle() -> None:
    """Close the DuckDB database dbt-duckdb caches for the life of the process.

    dbt-duckdb keeps one DuckDB instance open per process (a class attribute on
    its connection manager). When `pinstripe run` calls dbt and then trains in
    the same process, DuckDB refuses any later connection to the same file
    with a different configuration (e.g. read_only=True). Releasing the handle
    after every dbt invocation keeps steps independent. This touches a private
    attribute, so it is defensive: if the adapter internals change, it no-ops.
    """
    try:
        from dbt.adapters.duckdb.connections import DuckDBConnectionManager
    except ImportError:  # pragma: no cover
        return
    lock = getattr(DuckDBConnectionManager, "_LOCK", None)
    if lock is None or not hasattr(DuckDBConnectionManager, "_ENV"):
        return
    with lock:
        env = DuckDBConnectionManager._ENV
        if env is not None:
            try:
                env.close()
            finally:
                DuckDBConnectionManager._ENV = None


def dbt_vars(settings: Settings) -> dict:
    v = dict(settings.dbt.get("vars", {}) or {})
    v.setdefault("focus_team_id", settings.focus_team_id)
    return v


def run_dbt(settings: Settings, args: list[str]) -> None:
    """Invoke dbt in-process (dbtRunner) against the configured DuckDB file."""
    from dbt.cli.main import dbtRunner

    project_dir = settings.resolve(settings.dbt.get("project_dir", "transform"))
    profiles_dir = settings.resolve(settings.dbt.get("profiles_dir", "transform"))
    full_args = [
        *args,
        "--project-dir", str(project_dir),
        "--profiles-dir", str(profiles_dir),
        "--vars", json.dumps(dbt_vars(settings)),
    ]
    log.info(kv(event="dbt_invoke", args=" ".join(args)))
    with _dbt_env(settings):
        try:
            result = dbtRunner().invoke(full_args)
        finally:
            _release_dbt_duckdb_handle()
    if not result.success:
        raise RuntimeError(f"dbt {' '.join(args)} failed: {result.exception or 'see dbt output above'}")


def ensure_warehouse(settings: Settings) -> None:
    with warehouse.session(settings.warehouse_path) as con:
        warehouse.ensure_all(con)


def transform(settings: Settings, stage: str, full_refresh: bool = False) -> None:
    ensure_warehouse(settings)
    extra = ["--full-refresh"] if full_refresh else []
    if stage == "pre":
        run_dbt(settings, ["build", "--exclude", "tag:post_model", *extra])
    elif stage == "post":
        run_dbt(settings, ["build", "--select", "tag:post_model", *extra])
    elif stage == "all":
        transform(settings, "pre", full_refresh)
        transform(settings, "post", full_refresh)
    else:
        raise ValueError(f"unknown stage {stage!r}; expected pre, post or all")


def load(settings: Settings) -> None:
    from pinstripe.ingest.load import load_feeds, load_schedules
    from pinstripe.ingest.retrosheet import load_game_logs

    with warehouse.session(settings.warehouse_path) as con:
        warehouse.ensure_all(con)
        load_schedules(con, settings.landing_dir)
        load_feeds(con, settings.landing_dir, seasons=list(settings.ingest["seasons"]))
        retro_dir = settings.landing_dir / "retrosheet" / "gamelogs"
        for path in sorted(retro_dir.glob("gl*.txt")) if retro_dir.exists() else []:
            load_game_logs(con, path)


def run_all(settings: Settings, synthetic: bool = False, skip_extract: bool = False) -> None:
    from pinstripe.modeling.score import score
    from pinstripe.modeling.train import train

    if synthetic:
        from pinstripe.synthetic.simulator import simulate

        syn = settings.section("synthetic")
        simulate(
            settings.landing_dir,
            seasons=list(syn.get("seasons", settings.ingest["seasons"])),
            games_per_team=int(syn.get("games_per_team", 40)),
            seed=int(syn.get("seed", 7)),
            write_retrosheet=bool(syn.get("write_retrosheet", True)),
        )
    elif not skip_extract:
        from pinstripe.ingest.extract import build_client, extract_feeds, extract_schedules

        client = build_client(settings)
        games = extract_schedules(settings, client)
        extract_feeds(settings, client, games)
    load(settings)
    transform(settings, "pre")
    train(settings)
    score(settings)
    transform(settings, "post")
    log.info(kv(event="pipeline_complete", warehouse=settings.warehouse_path))
