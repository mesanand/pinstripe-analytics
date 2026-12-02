import duckdb

from pinstripe import warehouse
from pinstripe.ingest.landing import feed_path, list_feed_files, read_json_gz, write_json_gz
from pinstripe.ingest.load import load_feeds, load_schedules


def _con(tmp_path):
    con = duckdb.connect(str(tmp_path / "w.duckdb"))
    warehouse.ensure_all(con)
    return con


def test_feeds_load_at_game_and_play_grain(tmp_path, synthetic_landing):
    con = _con(tmp_path)
    stats = load_feeds(con, synthetic_landing)
    n_files = len(list_feed_files(synthetic_landing))
    assert stats == {"files": n_files, "loaded": n_files, "unchanged": 0}
    games, plays = con.execute("select count(*), sum(n_plays) from raw.mlb_game_feeds").fetchone()
    assert games == n_files
    assert con.execute("select count(*) from raw.mlb_game_plays").fetchone()[0] == plays
    # the game-level document no longer carries the play array
    assert con.execute("select count(*) from raw.mlb_game_feeds where (game_payload -> '$.liveData.plays.allPlays') is not null").fetchone()[0] == 0


def test_feed_load_is_idempotent_and_skips_unchanged_files(tmp_path, synthetic_landing):
    con = _con(tmp_path)
    load_feeds(con, synthetic_landing)
    before = con.execute("select count(*) from raw.mlb_game_plays").fetchone()[0]
    stats = load_feeds(con, synthetic_landing)
    assert stats["loaded"] == 0 and stats["unchanged"] == stats["files"]
    assert con.execute("select count(*) from raw.mlb_game_plays").fetchone()[0] == before


def test_changed_file_is_reloaded_as_an_upsert(tmp_path, synthetic_landing):
    import shutil

    landing = tmp_path / "landing"
    shutil.copytree(synthetic_landing, landing)
    con = _con(tmp_path)
    load_feeds(con, landing)
    path = list_feed_files(landing)[0]
    feed = read_json_gz(path)
    feed["liveData"]["plays"]["allPlays"] = feed["liveData"]["plays"]["allPlays"][:5]  # simulate a corrected feed
    write_json_gz(path, feed)
    stats = load_feeds(con, landing)
    assert stats["loaded"] == 1
    game_pk = feed["gamePk"]
    assert con.execute("select count(*) from raw.mlb_game_plays where game_pk = ?", [game_pk]).fetchone()[0] == 5
    assert con.execute("select count(*) from raw.mlb_game_feeds where game_pk = ?", [game_pk]).fetchone()[0] == 1


def test_schedule_keeps_every_listing_including_postponements(tmp_path, synthetic_landing):
    con = _con(tmp_path)
    n = load_schedules(con, synthetic_landing)
    assert n == con.execute("select count(*) from raw.mlb_schedule_games").fetchone()[0]
    dupes = con.execute("select count(*) from (select game_pk from raw.mlb_schedule_games group by 1 having count(*) > 1)").fetchone()[0]
    assert dupes >= 1  # the simulator emits postponed-then-made-up games, like the real API
    assert load_schedules(con, synthetic_landing) == n  # reload replaces, never duplicates
    assert con.execute("select count(*) from raw.mlb_schedule_games").fetchone()[0] == n


def test_landing_paths_are_hive_partitioned(tmp_path):
    assert feed_path(tmp_path, 2024, 746418).as_posix().endswith("mlb/game_feed/season=2024/game_pk=746418.json.gz")
