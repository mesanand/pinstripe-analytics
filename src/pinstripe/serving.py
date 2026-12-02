"""Export a slim, read-only DuckDB file containing only what the dashboard reads.

The full warehouse (raw JSON, staging, every play of every game) is hundreds of
MB; the dashboard needs a small fraction of it. ``pinstripe export-serving``
copies just those tables into a new file that can be committed to a deploy
branch, uploaded to object storage, or shipped to Streamlit Community Cloud.
Point the dashboard at it with ``PINSTRIPE_DUCKDB_PATH``.

The play-level fact is filtered to the focus team's games (the only games the
game explorer can show) and to the columns the dashboard selects. Everything
else is copied whole. The export is written to a temporary file and renamed,
so a failed export never leaves a half-written serving file behind.
"""

from __future__ import annotations

import os
from pathlib import Path

import duckdb

from pinstripe.config import Settings
from pinstripe.logging_utils import get_logger, kv

log = get_logger(__name__)

FCT_COLUMNS = [
    "game_pk", "at_bat_index", "season", "inning", "is_bottom", "outs_before",
    "away_score_before", "home_score_before", "event", "description",
    "focus_team_pre_wp", "focus_team_post_wp", "leverage_index",
]

# table -> select over the attached source database ``src``
SERVING_TABLES: dict[str, str] = {
    "analytics.fct_pa_win_probability": (
        f"select {', '.join(FCT_COLUMNS)} from src.analytics.fct_pa_win_probability "
        "where game_pk in (select game_pk from src.marts.dim_games where is_focus_team_game)"
    ),
    "analytics.mart_bullpen_usage": "select * from src.analytics.mart_bullpen_usage",
    "analytics.mart_team_bullpen_alignment": "select * from src.analytics.mart_team_bullpen_alignment",
    "marts.dim_teams": "select * from src.marts.dim_teams",
    "marts.dim_games": "select * from src.marts.dim_games",
    "marts.mart_team_season_history": "select * from src.marts.mart_team_season_history",
    "intermediate.int_leverage__state_table": "select * from src.intermediate.int_leverage__state_table",
    "ml.model_runs": "select * from src.ml.model_runs",
    "ml.model_metrics": "select * from src.ml.model_metrics",
    "ml.calibration_bins": "select * from src.ml.calibration_bins",
}


def default_serving_path(settings: Settings) -> Path:
    return settings.warehouse_path.with_name("pinstripe_serving.duckdb")


def export_serving(settings: Settings, out: str | os.PathLike[str] | None = None) -> Path:
    source = settings.warehouse_path
    if not source.exists():
        raise FileNotFoundError(f"warehouse not found at {source}; run the pipeline first")
    target = Path(out) if out else default_serving_path(settings)
    if target.resolve() == source.resolve():
        raise ValueError("serving export must not overwrite the source warehouse")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.unlink(missing_ok=True)

    con = duckdb.connect(str(tmp))
    try:
        src = str(source).replace("'", "''")
        con.execute(f"attach '{src}' as src (read_only)")
        counts: dict[str, int] = {}
        for table, select in SERVING_TABLES.items():
            schema = table.split(".", 1)[0]
            con.execute(f"create schema if not exists {schema}")
            con.execute(f"create table {table} as {select}")
            counts[table] = con.execute(f"select count(*) from {table}").fetchone()[0]
        con.execute("detach src")
        con.execute("checkpoint")
    finally:
        con.close()

    os.replace(tmp, target)
    size_mb = target.stat().st_size / 1e6
    log.info(kv(event="serving_exported", path=target, size_mb=round(size_mb, 1), tables=len(counts),
                fct_rows=counts["analytics.fct_pa_win_probability"]))
    return target
