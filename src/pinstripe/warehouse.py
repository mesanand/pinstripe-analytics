"""DuckDB warehouse helpers: connections and the DDL for tables owned by Python.

dbt owns every schema except two:
  * ``raw`` - landing tables written by the loaders (schema-on-read JSON payloads)
  * ``ml``  - model outputs written by training/scoring, read back by dbt as a source
Keeping ownership explicit avoids dbt and Python fighting over the same objects.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import duckdb

from pinstripe.ingest.retrosheet import RETRO_GAME_LOG_COLUMNS

RAW_DDL = [
    "create schema if not exists raw",
    """
    create table if not exists raw.mlb_schedule_games (
        game_pk        bigint      not null,
        schedule_date  date        not null,
        season         integer     not null,
        payload        json        not null,
        source_file    varchar     not null,
        loaded_at      timestamp   not null default current_timestamp,
        primary key (game_pk, schedule_date)
    )
    """,
    # The trimmed feed is split at its natural grain: one small game-level
    # document per game, and one document per play. Parsing cost in DuckDB
    # scales with (rows per vector x document size), so one 60 KB document
    # per game with 30 extracted fields exhausts memory; ~1 KB per play does not.
    """
    create table if not exists raw.mlb_game_feeds (
        game_pk        bigint      not null primary key,
        season         integer     not null,
        game_payload   json        not null,
        n_plays        integer     not null,
        source_file    varchar     not null,
        file_sha256    varchar     not null,
        loaded_at      timestamp   not null default current_timestamp
    )
    """,
    """
    create table if not exists raw.mlb_game_plays (
        game_pk        bigint      not null,
        at_bat_index   integer     not null,
        play           json        not null,
        loaded_at      timestamp   not null default current_timestamp,
        primary key (game_pk, at_bat_index)
    )
    """,
    """
    create table if not exists raw.load_audit (
        file_path      varchar     not null,
        file_sha256    varchar     not null,
        target_table   varchar     not null,
        rows_loaded    integer     not null,
        loaded_at      timestamp   not null default current_timestamp
    )
    """,
]


def _retrosheet_ddl() -> str:
    cols = ",\n        ".join(f'"{c}" varchar' for c in RETRO_GAME_LOG_COLUMNS)
    return f"""
    create table if not exists raw.retrosheet_game_logs (
        {cols},
        source_file varchar not null,
        loaded_at timestamp not null default current_timestamp
    )
    """


ML_DDL = [
    "create schema if not exists ml",
    """
    create table if not exists ml.pa_win_probability (
        game_pk        bigint   not null,
        at_bat_index   integer  not null,
        pre_home_wp    double   not null,
        model_name     varchar  not null,
        model_run_id   varchar  not null,
        scoring_mode   varchar  not null,
        scored_at      timestamp not null default current_timestamp,
        primary key (game_pk, at_bat_index)
    )
    """,
    """
    create table if not exists ml.model_runs (
        run_id         varchar  not null primary key,
        created_at     timestamp not null,
        champion       varchar  not null,
        split_strategy varchar  not null,
        train_seasons  varchar  not null,
        valid_seasons  varchar  not null,
        test_seasons   varchar  not null,
        n_train_rows   bigint   not null,
        n_test_rows    bigint   not null,
        n_test_games   bigint   not null,
        details        json
    )
    """,
    """
    create table if not exists ml.model_metrics (
        run_id      varchar not null,
        model_name  varchar not null,
        split       varchar not null,
        slice       varchar not null,
        metric      varchar not null,
        value       double,
        ci_low      double,
        ci_high     double
    )
    """,
    """
    create table if not exists ml.calibration_bins (
        run_id      varchar not null,
        model_name  varchar not null,
        split       varchar not null,
        bin         integer not null,
        mean_pred   double,
        frac_pos    double,
        n           bigint
    )
    """,
]


def connect(path: Path, read_only: bool = False) -> duckdb.DuckDBPyConnection:
    if not read_only:
        path.parent.mkdir(parents=True, exist_ok=True)
    return duckdb.connect(str(path), read_only=read_only)


@contextmanager
def session(path: Path, read_only: bool = False) -> Iterator[duckdb.DuckDBPyConnection]:
    con = connect(path, read_only=read_only)
    try:
        yield con
    finally:
        con.close()


def ensure_raw_schema(con: duckdb.DuckDBPyConnection) -> None:
    for stmt in RAW_DDL:
        con.execute(stmt)
    con.execute(_retrosheet_ddl())


def ensure_ml_schema(con: duckdb.DuckDBPyConnection) -> None:
    for stmt in ML_DDL:
        con.execute(stmt)


def ensure_all(con: duckdb.DuckDBPyConnection) -> None:
    ensure_raw_schema(con)
    ensure_ml_schema(con)
