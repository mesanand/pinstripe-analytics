-- Grain: one row per scored plate appearance, with WP, WPA and Leverage Index.

{% set cap = var('leverage_score_diff_cap') %}

with wp as (

    select * from {{ ref('int_plays__win_probability') }}

),

li as (

    select * from {{ ref('int_leverage__state_table') }}

),

games as (

    select game_pk, is_focus_team_game, focus_team_is_home
    from {{ ref('dim_games') }}

)

select
    wp.play_id,
    wp.game_pk,
    wp.season,
    wp.official_date,
    wp.at_bat_index,
    wp.inning,
    wp.is_bottom,
    wp.outs_before,
    wp.base_state_before,
    wp.home_score_before,
    wp.away_score_before,
    wp.home_score_diff_before,
    wp.home_score_after,
    wp.away_score_after,
    wp.home_team_id,
    wp.away_team_id,
    wp.batting_team_id,
    wp.fielding_team_id,
    wp.batter_id,
    wp.pitcher_id,
    wp.event,
    wp.event_type,
    wp.description,
    wp.is_last_play_of_game,
    wp.home_win,
    wp.pre_home_wp,
    wp.post_home_wp,
    wp.home_wpa,
    wp.batting_team_wpa,
    -wp.batting_team_wpa                                         as pitcher_wpa,
    li.leverage_index,
    g.is_focus_team_game,
    case when g.focus_team_is_home then wp.pre_home_wp
         when g.is_focus_team_game then 1 - wp.pre_home_wp end   as focus_team_pre_wp,
    case when g.focus_team_is_home then wp.post_home_wp
         when g.is_focus_team_game then 1 - wp.post_home_wp end  as focus_team_post_wp,
    wp.model_name,
    wp.model_run_id,
    wp.scoring_mode
from wp
left join li
    on li.inning_bucket = least(wp.inning, 9)
   and li.is_bottom = wp.is_bottom
   and li.outs_before = wp.outs_before
   and li.base_state_before = wp.base_state_before
   and li.score_diff_bucket = greatest(least(wp.home_score_diff_before, {{ cap }}), -{{ cap }})
left join games as g using (game_pk)
