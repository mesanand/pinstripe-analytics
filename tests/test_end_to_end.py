"""Full pipeline on simulated data: simulate -> load -> dbt -> train -> score -> dbt -> dashboard queries.

Marked slow (~1 minute). Run with `pytest -m slow`; CI runs it in its own job.
"""

import sys

import duckdb
import pytest

from pinstripe import pipeline
from pinstripe.config import REPO_ROOT

pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    from pinstripe.config import load_settings
    from tests.conftest import write_config

    tmp = tmp_path_factory.mktemp("e2e")
    settings = load_settings(write_config(tmp, [2023, 2024, 2025], games_per_team=14), environ={})
    pipeline.run_all(settings, synthetic=True)
    return settings


def test_core_tables_are_populated(built):
    con = duckdb.connect(str(built.warehouse_path), read_only=True)
    for table in ["marts.fct_plate_appearances", "ml_features.ml_wp_features", "ml.pa_win_probability",
                  "analytics.fct_pa_win_probability", "analytics.mart_bullpen_usage",
                  "analytics.mart_team_bullpen_alignment", "marts.mart_team_season_history"]:
        assert con.execute(f"select count(*) from {table}").fetchone()[0] > 0, table
    n_pa = con.execute("select count(*) from marts.fct_plate_appearances").fetchone()[0]
    assert con.execute("select count(*) from ml.pa_win_probability").fetchone()[0] == n_pa
    assert con.execute("select count(*) from marts.mart_team_season_history where record_source = 'both'").fetchone()[0] > 0


def test_incremental_rerun_is_a_no_op(built):
    con = duckdb.connect(str(built.warehouse_path), read_only=True)
    before = con.execute("select count(*) from marts.fct_plate_appearances").fetchone()[0]
    con.close()
    pipeline.transform(built, "pre")
    con = duckdb.connect(str(built.warehouse_path), read_only=True)
    assert con.execute("select count(*) from marts.fct_plate_appearances").fetchone()[0] == before


def test_dashboard_queries_return_data(built):
    sys.path.insert(0, str(REPO_ROOT / "dashboard"))
    import data

    con = data.connect(str(built.warehouse_path))
    team = data.focus_team(con)
    season = data.available_seasons(con)[0]
    games = data.focus_games(con, season)
    assert team["abbreviation"] == "NYY" and not games.empty
    curve = data.game_wp_curve(con, int(games.game_pk.iloc[0]))
    assert curve["focus_team_post_wp"].between(0, 1).all()
    run = data.latest_run(con)
    assert not data.model_leaderboard(con, run["run_id"]).empty
    assert not data.reliability(con, run["run_id"]).empty
    assert not data.leverage_grid(con).empty
    assert not data.team_history(con, team["team_id"]).empty


def test_dashboard_pages_render_without_exceptions(built, monkeypatch):
    testing = pytest.importorskip("streamlit.testing.v1")
    monkeypatch.setenv("PINSTRIPE_DUCKDB_PATH", str(built.warehouse_path))
    for page in ["Game explorer", "Bullpen leverage", "Model card", "Franchise history"]:
        at = testing.AppTest.from_file(str(REPO_ROOT / "dashboard" / "app.py"), default_timeout=120)
        at.run()
        at.sidebar.radio[0].set_value(page).run()
        assert not at.exception, (page, [e.value for e in at.exception])
