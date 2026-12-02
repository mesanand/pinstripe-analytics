-- One row per game with metadata from the feed, schedule quirks (postponements),
-- and convenience flags for the focus team.

with games as (

    select * from {{ ref('stg_mlb__games') }}

),

schedule as (

    select game_pk, was_postponed, n_listings
    from {{ ref('stg_mlb__schedule') }}

)

select
    g.game_pk,
    g.season,
    g.game_type,
    g.official_date,
    g.game_start_utc,
    g.day_night,
    g.double_header,
    g.game_number,
    g.detailed_state,
    g.is_final,
    g.home_team_id,
    g.home_team_abbr,
    g.away_team_id,
    g.away_team_abbr,
    g.venue_id,
    g.venue_name,
    g.scheduled_innings,
    g.final_inning,
    g.final_inning > g.scheduled_innings                          as went_extra_innings,
    g.home_runs,
    g.away_runs,
    case when g.home_runs > g.away_runs then g.home_team_id
         when g.away_runs > g.home_runs then g.away_team_id end   as winning_team_id,
    g.home_hits,
    g.away_hits,
    g.n_plays,
    coalesce(s.was_postponed, false)                              as was_postponed,
    {{ var('focus_team_id') }} in (g.home_team_id, g.away_team_id) as is_focus_team_game,
    case
        when g.home_team_id = {{ var('focus_team_id') }} then g.away_team_abbr
        when g.away_team_id = {{ var('focus_team_id') }} then g.home_team_abbr
    end                                                           as focus_team_opponent_abbr,
    g.home_team_id = {{ var('focus_team_id') }}                   as focus_team_is_home
from games as g
left join schedule as s using (game_pk)
