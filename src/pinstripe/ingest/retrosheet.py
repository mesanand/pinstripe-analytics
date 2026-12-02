"""Retrosheet game logs (https://www.retrosheet.org/gamelogs/).

Each season is a zip containing one headerless, comma-separated, quoted text
file with 161 fields per game, documented at
https://www.retrosheet.org/gamelogs/glfields.txt. Field names below follow that
document in order. Everything is loaded as VARCHAR; typing happens in dbt.

Retrosheet notice (required by their terms): The information used here was
obtained free of charge from and is copyrighted by Retrosheet. Interested
parties may contact Retrosheet at "www.retrosheet.org".
"""

from __future__ import annotations

import csv
import io
import zipfile
from pathlib import Path

import pandas as pd
import requests

from pinstripe.logging_utils import get_logger, kv

log = get_logger(__name__)

_OFFENSE = [
    "at_bats", "hits", "doubles", "triples", "home_runs", "rbi", "sac_hits", "sac_flies",
    "hit_by_pitch", "walks", "intentional_walks", "strikeouts", "stolen_bases",
    "caught_stealing", "gidp", "catcher_interference", "left_on_base",
]
_PITCHING = ["pitchers_used", "individual_earned_runs", "team_earned_runs", "wild_pitches", "balks"]
_DEFENSE = ["putouts", "assists", "errors", "passed_balls", "double_plays", "triple_plays"]


def _build_columns() -> list[str]:
    cols = [
        "game_date", "game_number", "day_of_week", "visiting_team", "visiting_league",
        "visiting_team_game_number", "home_team", "home_league", "home_team_game_number",
        "visiting_score", "home_score", "length_in_outs", "day_night", "completion_info",
        "forfeit_info", "protest_info", "park_id", "attendance", "duration_minutes",
        "visiting_line_score", "home_line_score",
    ]
    for side in ("visiting", "home"):
        cols += [f"{side}_{c}" for c in _OFFENSE + _PITCHING + _DEFENSE]
    for ump in ("hp", "1b", "2b", "3b", "lf", "rf"):
        cols += [f"ump_{ump}_id", f"ump_{ump}_name"]
    cols += [
        "visiting_manager_id", "visiting_manager_name", "home_manager_id", "home_manager_name",
        "winning_pitcher_id", "winning_pitcher_name", "losing_pitcher_id", "losing_pitcher_name",
        "saving_pitcher_id", "saving_pitcher_name", "gw_rbi_batter_id", "gw_rbi_batter_name",
        "visiting_starting_pitcher_id", "visiting_starting_pitcher_name",
        "home_starting_pitcher_id", "home_starting_pitcher_name",
    ]
    for side in ("visiting", "home"):
        for slot in range(1, 10):
            cols += [f"{side}_batter{slot}_id", f"{side}_batter{slot}_name", f"{side}_batter{slot}_position"]
    cols += ["additional_info", "acquisition_info"]
    return cols


RETRO_GAME_LOG_COLUMNS: list[str] = _build_columns()
assert len(RETRO_GAME_LOG_COLUMNS) == 161, len(RETRO_GAME_LOG_COLUMNS)


def game_log_path(landing_dir: Path, year: int) -> Path:
    return landing_dir / "retrosheet" / "gamelogs" / f"gl{year}.txt"


def download_game_logs(year: int, landing_dir: Path, base_url: str, timeout_s: int = 60) -> Path:
    """Download and unzip one season of game logs into the landing zone."""
    url = f"{base_url.rstrip('/')}/gl{year}.zip"
    resp = requests.get(url, timeout=timeout_s, headers={"User-Agent": "pinstripe-analytics/0.1"})
    if resp.status_code == 404:
        raise FileNotFoundError(f"Retrosheet has not published game logs for {year} ({url})")
    resp.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        members = [m for m in zf.namelist() if m.lower().endswith(".txt")]
        if len(members) != 1:
            raise ValueError(f"expected exactly one .txt in {url}, found {members}")
        text = zf.read(members[0])
    out = game_log_path(landing_dir, year)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(text)
    log.info(kv(event="retrosheet_downloaded", year=year, bytes=len(text), path=out))
    return out


def parse_game_logs(text: str) -> pd.DataFrame:
    """Parse the raw game-log text into a 161-column all-string DataFrame."""
    rows = list(csv.reader(io.StringIO(text)))
    rows = [r for r in rows if r]  # tolerate a trailing blank line
    bad = [i for i, r in enumerate(rows) if len(r) != len(RETRO_GAME_LOG_COLUMNS)]
    if bad:
        raise ValueError(f"{len(bad)} game-log rows do not have 161 fields (first bad row index {bad[0]})")
    return pd.DataFrame(rows, columns=RETRO_GAME_LOG_COLUMNS, dtype="string")


def load_game_logs(con, path: Path) -> int:
    """Idempotently load one game-log file (delete-then-insert keyed on source file)."""
    text = path.read_bytes().decode("latin-1")
    df = parse_game_logs(text)
    df["source_file"] = path.name
    con.execute("begin")
    try:
        con.execute("delete from raw.retrosheet_game_logs where source_file = ?", [path.name])
        con.register("retro_df", df)
        cols = ", ".join(f'"{c}"' for c in [*RETRO_GAME_LOG_COLUMNS, "source_file"])
        con.execute(f"insert into raw.retrosheet_game_logs ({cols}) select {cols} from retro_df")
        con.unregister("retro_df")
        con.execute("commit")
    except Exception:
        con.execute("rollback")
        raise
    log.info(kv(event="retrosheet_loaded", file=path.name, rows=len(df)))
    return len(df)
