-- Grain: one row per plate appearance in a final, decisive regular-season game.
--
-- Incremental: new games are appended by load time. This is safe because
-- every column is point-in-time - a game's rows depend only on that game and
-- on games that finished before it (team form). The one case that breaks the
-- assumption is back-loading a game that is OLDER than games already loaded
-- (its result would change later games' team form); run with --full-refresh
-- after historical backfills.

{{
    config(
        materialized='incremental',
        unique_key='play_id',
        incremental_strategy='delete+insert',
        on_schema_change='fail'
    )
}}

with pas as (

    select * from {{ ref('int_plays__game_state') }}
    {% if is_incremental() %}
    where loaded_at > (select coalesce(max(loaded_at), '1900-01-01'::timestamp) from {{ this }})
    {% endif %}

),

form as (

    select * from {{ ref('int_games__team_form') }}

)

select
    pas.play_id,
    pas.game_pk,
    pas.season,
    pas.official_date,
    pas.at_bat_index,
    pas.inning,
    pas.is_bottom,
    pas.scheduled_innings,
    pas.is_extra_innings,
    pas.is_ghost_runner_half,
    pas.home_team_id,
    pas.away_team_id,
    pas.batting_team_id,
    pas.fielding_team_id,
    pas.batter_id,
    pas.pitcher_id,
    pas.event,
    pas.event_type,
    pas.description,
    pas.outs_before,
    pas.on_1b_before,
    pas.on_2b_before,
    pas.on_3b_before,
    pas.base_state_before,
    pas.home_score_before,
    pas.away_score_before,
    pas.home_score_diff_before,
    pas.outs_after,
    pas.home_score_after,
    pas.away_score_after,
    pas.runs_on_play,
    pas.outs_on_play,
    pas.runs_rest_of_half,
    pas.is_first_pa_of_half,
    pas.is_last_pa_of_half,
    pas.is_last_play_of_game,
    hf.shrunk_win_pct             as home_form_win_pct,
    af.shrunk_win_pct             as away_form_win_pct,
    hf.shrunk_run_diff_per_game   as home_form_run_diff_pg,
    af.shrunk_run_diff_per_game   as away_form_run_diff_pg,
    hf.prior_games                as home_prior_games,
    af.prior_games                as away_prior_games,
    pas.home_final_runs,
    pas.away_final_runs,
    pas.home_win,
    pas.loaded_at
from pas
left join form as hf on hf.game_pk = pas.game_pk and hf.team_id = pas.home_team_id
left join form as af on af.game_pk = pas.game_pk and af.team_id = pas.away_team_id
