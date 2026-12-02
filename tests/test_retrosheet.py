import duckdb
import pytest

from pinstripe import warehouse
from pinstripe.ingest.retrosheet import RETRO_GAME_LOG_COLUMNS, game_log_path, load_game_logs, parse_game_logs


def _line(**overrides) -> str:
    fields = [""] * 161
    fields[0], fields[1], fields[3], fields[6] = "20240328", "0", "NYA", "HOU"
    fields[9], fields[10], fields[16] = "5", "4", "HOU03"
    for idx, value in overrides.items():
        fields[int(idx[1:])] = value
    return ",".join(f'"{f}"' if f and not f.isdigit() else f for f in fields)


def test_column_layout_matches_glfields_document():
    assert len(RETRO_GAME_LOG_COLUMNS) == 161
    assert RETRO_GAME_LOG_COLUMNS[:11] == [
        "game_date", "game_number", "day_of_week", "visiting_team", "visiting_league",
        "visiting_team_game_number", "home_team", "home_league", "home_team_game_number",
        "visiting_score", "home_score",
    ]
    # Field 102-105 (1-based) are the starting pitchers.
    assert RETRO_GAME_LOG_COLUMNS[101] == "visiting_starting_pitcher_id"
    assert RETRO_GAME_LOG_COLUMNS[104] == "home_starting_pitcher_name"
    assert RETRO_GAME_LOG_COLUMNS[-2:] == ["additional_info", "acquisition_info"]


def test_parse_and_type_free_load():
    df = parse_game_logs(_line() + "\n" + _line(f1="1") + "\n")
    assert len(df) == 2
    assert df.loc[0, "visiting_team"] == "NYA" and df.loc[0, "home_score"] == "4"


def test_wrong_field_count_is_rejected():
    with pytest.raises(ValueError, match="161 fields"):
        parse_game_logs('"20240328","0"\n')


def test_load_is_idempotent_per_file(tmp_path):
    con = duckdb.connect(str(tmp_path / "w.duckdb"))
    warehouse.ensure_all(con)
    path = game_log_path(tmp_path, 2024)
    path.parent.mkdir(parents=True)
    path.write_text(_line() + "\n" + _line(f1="1") + "\n", encoding="latin-1")
    assert load_game_logs(con, path) == 2
    assert load_game_logs(con, path) == 2
    assert con.execute("select count(*) from raw.retrosheet_game_logs").fetchone()[0] == 2
