-- One row per pitcher appearance (game x team x pitcher), with the state the
-- pitcher inherited when he entered. A plate appearance is credited to the
-- pitcher in matchup.pitcher at the end of the PA, so a mid-PA pitching
-- change credits the reliever (a known, minor simplification).

with pas as (

    select * from {{ ref('int_plays__game_state') }}

),

appearances as (

    select
        game_pk,
        season,
        fielding_team_id                                                   as team_id,
        pitcher_id,
        any_value(pitcher_name)                                            as pitcher_name,
        min(at_bat_index)                                                  as first_at_bat_index,
        max(at_bat_index)                                                  as last_at_bat_index,
        count(*)                                                           as batters_faced,
        sum(outs_on_play)                                                  as outs_recorded,
        sum(runs_on_play)                                                  as runs_allowed,
        count(*) filter (where event_type in ('strikeout', 'strikeout_double_play'))  as strikeouts,
        count(*) filter (where event_type in ('walk', 'intent_walk'))                 as walks,
        count(*) filter (where event_type = 'hit_by_pitch')                           as hit_by_pitch,
        count(*) filter (where event_type in ('single', 'double', 'triple', 'home_run')) as hits_allowed,
        count(*) filter (where event_type = 'home_run')                               as home_runs_allowed
    from pas
    group by 1, 2, 3, 4

),

ordered as (

    select
        *,
        row_number() over (partition by game_pk, team_id order by first_at_bat_index) as appearance_order
    from appearances

)

select
    cast(o.game_pk as varchar) || '-' || cast(o.pitcher_id as varchar) as appearance_id,
    o.*,
    o.appearance_order = 1                                       as is_starter,
    entry.inning                                                 as entry_inning,
    entry.is_bottom                                              as entry_is_bottom,
    entry.outs_before                                            as entry_outs,
    entry.base_state_before                                      as entry_base_state,
    case when o.team_id = entry.home_team_id then entry.home_score_diff_before
         else -entry.home_score_diff_before end                  as entry_score_diff_for_team,
    entry.play_id                                                as entry_play_id
from ordered as o
inner join pas as entry
    on entry.game_pk = o.game_pk
   and entry.at_bat_index = o.first_at_bat_index
