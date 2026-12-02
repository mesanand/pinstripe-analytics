-- Grain: one row per pitcher appearance, with leverage on entry (gmLI),
-- average leverage faced (pLI) and pitcher WPA.

with appearances as (

    select * from {{ ref('int_pitching__appearances') }}

),

pa as (

    select
        game_pk,
        pitcher_id,
        fielding_team_id                as team_id,
        sum(pitcher_wpa)                as pitcher_wpa,
        avg(leverage_index)             as avg_leverage_faced
    from {{ ref('fct_pa_win_probability') }}
    group by 1, 2, 3

),

entry as (

    select play_id, leverage_index, pre_home_wp, home_team_id
    from {{ ref('fct_pa_win_probability') }}

)

select
    a.appearance_id,
    a.game_pk,
    a.season,
    a.team_id,
    a.pitcher_id,
    a.pitcher_name,
    a.is_starter,
    a.appearance_order,
    a.entry_inning,
    a.entry_outs,
    a.entry_base_state,
    a.entry_score_diff_for_team,
    a.batters_faced,
    a.outs_recorded,
    a.runs_allowed,
    a.strikeouts,
    a.walks,
    a.hit_by_pitch,
    a.hits_allowed,
    a.home_runs_allowed,
    e.leverage_index                                            as entry_leverage_index,
    case when a.team_id = e.home_team_id then e.pre_home_wp
         else 1 - e.pre_home_wp end                             as entry_team_wp,
    pa.avg_leverage_faced,
    pa.pitcher_wpa,
    a.team_id = {{ var('focus_team_id') }}                      as is_focus_team
from appearances as a
left join entry as e on e.play_id = a.entry_play_id
left join pa
    on pa.game_pk = a.game_pk
   and pa.pitcher_id = a.pitcher_id
   and pa.team_id = a.team_id
