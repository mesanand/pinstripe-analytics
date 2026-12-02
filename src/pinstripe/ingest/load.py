"""Load step: landing zone -> DuckDB ``raw`` schema.

* Payloads are stored as DuckDB ``JSON`` (schema-on-read, like a Snowflake
  VARIANT column); dbt staging models extract typed columns. Game feeds are
  split at their natural grain on the way in: one game-level document per
  game (``raw.mlb_game_feeds``) and one document per play
  (``raw.mlb_game_plays``) - the equivalent of a LATERAL FLATTEN at load.
* Loads are idempotent upserts keyed on natural keys, and a file whose
  sha256 is unchanged since the last load is skipped, so re-running the
  loader over the whole landing zone is cheap.
"""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pandas as pd

from pinstripe.ingest import landing
from pinstripe.ingest.mlb_client import iter_schedule_games
from pinstripe.ingest.trim import trim_feed
from pinstripe.logging_utils import get_logger, kv

log = get_logger(__name__)

BATCH_SIZE = 400


def _audit(con: duckdb.DuckDBPyConnection, rows: list[tuple[str, str, str, int]]) -> None:
    if rows:
        con.executemany(
            "insert into raw.load_audit (file_path, file_sha256, target_table, rows_loaded) values (?, ?, ?, ?)",
            rows,
        )


def load_schedules(con: duckdb.DuckDBPyConnection, landing_dir: Path) -> int:
    total = 0
    for path in landing.list_schedule_files(landing_dir):
        season = landing.season_from_partition(path)
        payload = landing.read_json_gz(path)
        records = [
            {
                "game_pk": int(game["gamePk"]),
                "schedule_date": date,
                "season": season,
                "payload": json.dumps(game, separators=(",", ":")),
            }
            for date, game in iter_schedule_games(payload)
        ]
        df = pd.DataFrame(records, columns=["game_pk", "schedule_date", "season", "payload"])
        df["source_file"] = path.name
        con.execute("begin")
        try:
            con.execute("delete from raw.mlb_schedule_games where season = ?", [season])
            if len(df):
                con.register("sched_df", df)
                con.execute(
                    """
                    insert into raw.mlb_schedule_games (game_pk, schedule_date, season, payload, source_file)
                    select game_pk, cast(schedule_date as date), season, cast(payload as json), source_file
                    from sched_df
                    """
                )
                con.unregister("sched_df")
            _audit(con, [(str(path), landing.sha256_file(path), "raw.mlb_schedule_games", len(df))])
            con.execute("commit")
        except Exception:
            con.execute("rollback")
            raise
        total += len(df)
        log.info(kv(event="schedule_loaded", season=season, rows=len(df)))
    return total


def _already_loaded(con: duckdb.DuckDBPyConnection) -> dict[int, str]:
    rows = con.execute("select game_pk, file_sha256 from raw.mlb_game_feeds").fetchall()
    return {int(pk): sha for pk, sha in rows}


def _flush_feed_batch(con: duckdb.DuckDBPyConnection, games: list[dict], plays: list[dict]) -> None:
    games_df = pd.DataFrame(games, columns=["game_pk", "season", "game_payload", "n_plays", "source_file", "file_sha256"])
    plays_df = pd.DataFrame(plays, columns=["game_pk", "at_bat_index", "play"])
    con.execute("begin")
    try:
        con.register("games_df", games_df)
        con.register("plays_df", plays_df)
        con.execute("delete from raw.mlb_game_plays where game_pk in (select game_pk from games_df)")
        con.execute("delete from raw.mlb_game_feeds where game_pk in (select game_pk from games_df)")
        con.execute(
            """
            insert into raw.mlb_game_feeds (game_pk, season, game_payload, n_plays, source_file, file_sha256)
            select game_pk, season, cast(game_payload as json), n_plays, source_file, file_sha256 from games_df
            """
        )
        con.execute(
            """
            insert into raw.mlb_game_plays (game_pk, at_bat_index, play)
            select game_pk, at_bat_index, cast(play as json) from plays_df
            """
        )
        con.unregister("games_df")
        con.unregister("plays_df")
        _audit(con, [(r["source_file"], r["file_sha256"], "raw.mlb_game_feeds", 1 + r["n_plays"]) for r in games])
        con.execute("commit")
    except Exception:
        con.execute("rollback")
        raise


def split_trimmed_feed(trimmed: dict) -> tuple[dict, list[dict]]:
    """Separate the per-play array from the game-level document."""
    plays = trimmed["liveData"]["plays"].pop("allPlays", [])
    return trimmed, plays


def load_feeds(con: duckdb.DuckDBPyConnection, landing_dir: Path, seasons: list[int] | None = None) -> dict[str, int]:
    files = landing.list_feed_files(landing_dir, seasons)
    loaded = _already_loaded(con)
    stats = {"files": len(files), "loaded": 0, "unchanged": 0}
    games: list[dict] = []
    plays: list[dict] = []
    for path in files:
        game_pk = int(path.name.split("=", 1)[1].split(".", 1)[0])
        sha = landing.sha256_file(path)
        if loaded.get(game_pk) == sha:
            stats["unchanged"] += 1
            continue
        game_doc, game_plays = split_trimmed_feed(trim_feed(landing.read_json_gz(path)))
        games.append(
            {
                "game_pk": game_pk,
                "season": landing.season_from_partition(path),
                "game_payload": json.dumps(game_doc, separators=(",", ":"), ensure_ascii=False),
                "n_plays": len(game_plays),
                "source_file": str(path.relative_to(landing_dir)),
                "file_sha256": sha,
            }
        )
        for i, play in enumerate(game_plays):
            idx = (play.get("about") or {}).get("atBatIndex", i)
            plays.append({"game_pk": game_pk, "at_bat_index": int(idx), "play": json.dumps(play, separators=(",", ":"), ensure_ascii=False)})
        if len(games) >= BATCH_SIZE:
            _flush_feed_batch(con, games, plays)
            stats["loaded"] += len(games)
            log.info(kv(event="feeds_loaded_progress", loaded=stats["loaded"], of=len(files)))
            games, plays = [], []
    if games:
        _flush_feed_batch(con, games, plays)
        stats["loaded"] += len(games)
    log.info(kv(event="feeds_loaded", **stats))
    return stats
