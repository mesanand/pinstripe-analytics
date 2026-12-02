"""Read-only queries behind the dashboard.

Kept separate from the Streamlit UI so they can be unit-tested against a
warehouse built from synthetic data (see tests/test_end_to_end.py).
"""

from __future__ import annotations

import duckdb
import pandas as pd


def connect(path: str) -> duckdb.DuckDBPyConnection:
    return duckdb.connect(path, read_only=True)


def available_seasons(con) -> list[int]:
    rows = con.execute("select distinct season from analytics.fct_pa_win_probability order by season desc").fetchall()
    return [int(r[0]) for r in rows]


def focus_team(con) -> dict:
    row = con.execute("select team_id, abbreviation, team_name from marts.dim_teams where is_focus_team").fetchone()
    return {"team_id": row[0], "abbreviation": row[1], "team_name": row[2]} if row else {}


def focus_games(con, season: int) -> pd.DataFrame:
    return con.execute(
        """
        select
            g.game_pk,
            g.official_date,
            g.focus_team_opponent_abbr                                   as opponent,
            g.focus_team_is_home                                         as is_home,
            case when g.focus_team_is_home then g.home_runs else g.away_runs end as runs_for,
            case when g.focus_team_is_home then g.away_runs else g.home_runs end as runs_against,
            g.went_extra_innings,
            max(abs(f.focus_team_post_wp - f.focus_team_pre_wp))         as biggest_swing,
            min(f.focus_team_pre_wp)                                     as min_wp,
            max(f.focus_team_pre_wp)                                     as max_wp
        from marts.dim_games as g
        join analytics.fct_pa_win_probability as f using (game_pk)
        where g.is_focus_team_game and g.season = ?
        group by all
        order by g.official_date
        """,
        [season],
    ).df()


def game_wp_curve(con, game_pk: int) -> pd.DataFrame:
    return con.execute(
        """
        select
            at_bat_index,
            row_number() over (order by at_bat_index) as pa_number,
            inning,
            case when is_bottom = 1 then 'Bot' else 'Top' end as half,
            outs_before,
            away_score_before || '-' || home_score_before    as score_before,
            event,
            description,
            focus_team_pre_wp,
            focus_team_post_wp,
            focus_team_post_wp - focus_team_pre_wp           as focus_team_wpa,
            leverage_index
        from analytics.fct_pa_win_probability
        where game_pk = ?
        order by at_bat_index
        """,
        [game_pk],
    ).df()


def bullpen_usage(con, season: int, team_id: int) -> pd.DataFrame:
    return con.execute(
        """
        select pitcher_name, appearances, innings_pitched, k_pct, bb_pct, k_minus_bb_pct, runs_allowed_per_9,
               avg_entry_leverage_index, avg_leverage_faced, high_leverage_appearances, high_leverage_share,
               total_wpa
        from analytics.mart_bullpen_usage
        where season = ? and team_id = ?
        order by avg_entry_leverage_index desc
        """,
        [season, team_id],
    ).df()


def league_alignment(con, season: int) -> pd.DataFrame:
    return con.execute(
        """
        select abbreviation, team_id, is_focus_team, qualified_relievers, leverage_alignment,
               top3_share_of_high_leverage, qualified_bullpen_wpa, highest_leverage_reliever,
               alignment_rank_in_season, teams_in_season
        from analytics.mart_team_bullpen_alignment
        where season = ?
        order by leverage_alignment desc nulls last
        """,
        [season],
    ).df()


def latest_run(con) -> dict:
    row = con.execute(
        "select run_id, champion, split_strategy, train_seasons, valid_seasons, test_seasons, n_test_games "
        "from ml.model_runs order by created_at desc limit 1"
    ).fetchone()
    if not row:
        return {}
    keys = ["run_id", "champion", "split_strategy", "train_seasons", "valid_seasons", "test_seasons", "n_test_games"]
    return dict(zip(keys, row, strict=True))


def model_leaderboard(con, run_id: str) -> pd.DataFrame:
    return con.execute(
        """
        select model_name,
               max(value) filter (where split = 'valid_select' and metric = 'log_loss')               as valid_log_loss,
               max(value) filter (where split = 'test' and slice = 'all' and metric = 'log_loss')     as test_log_loss,
               max(ci_low) filter (where split = 'test' and slice = 'all' and metric = 'log_loss')    as test_log_loss_ci_low,
               max(ci_high) filter (where split = 'test' and slice = 'all' and metric = 'log_loss')   as test_log_loss_ci_high,
               max(value) filter (where split = 'test' and slice = 'all' and metric = 'brier')        as test_brier,
               max(value) filter (where split = 'test' and slice = 'all' and metric = 'ece')          as test_ece,
               max(value) filter (where split = 'test' and slice = 'all' and metric = 'auc')          as test_auc,
               max(value) filter (where split = 'test' and slice = 'late_and_close' and metric = 'log_loss') as late_close_log_loss
        from ml.model_metrics
        where run_id = ?
        group by model_name
        order by valid_log_loss
        """,
        [run_id],
    ).df()


def reliability(con, run_id: str) -> pd.DataFrame:
    return con.execute(
        "select model_name, bin, mean_pred, frac_pos, n from ml.calibration_bins where run_id = ? and split = 'test' order by model_name, bin",
        [run_id],
    ).df()


def leverage_grid(con) -> pd.DataFrame:
    """LI with bases empty and nobody out, by inning and run differential (home perspective)."""
    return con.execute(
        """
        select inning_bucket as inning, case when is_bottom = 1 then 'Bottom' else 'Top' end as half,
               score_diff_bucket as home_run_diff, leverage_index, n_pas
        from intermediate.int_leverage__state_table
        where outs_before = 0 and base_state_before = 0
        order by inning, half, home_run_diff
        """
    ).df()


def team_history(con, team_id: int) -> pd.DataFrame:
    return con.execute(
        """
        select season, wins, losses, win_pct, runs_for, runs_against, run_differential,
               pythag_win_pct, wins_above_pythag, record_source
        from marts.mart_team_season_history
        where team_id = ?
        order by season
        """,
        [team_id],
    ).df()
