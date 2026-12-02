-- Team-season records from two independent sources:
--   * Retrosheet game logs (deep history, published with a lag)
--   * MLB Stats API game feeds (current, what the rest of the pipeline uses)
-- Retrosheet codes are mapped to MLB team ids through the type-2 crosswalk.
-- Where both sources cover a season they must agree on wins and losses
-- (singular test assert_team_records_reconcile_across_sources).

{% set pythag_exponent = 1.83 %}

with retro_games as (

    select season, home_team_code as team_code, home_score as runs_for, away_score as runs_against
    from {{ ref('stg_retrosheet__game_logs') }}
    where home_score <> away_score and forfeit_info is null
    union all
    select season, away_team_code, away_score, home_score
    from {{ ref('stg_retrosheet__game_logs') }}
    where home_score <> away_score and forfeit_info is null

),

retro as (

    select
        rg.season,
        x.mlb_team_id                                         as team_id,
        count(*)                                              as games,
        count(*) filter (where rg.runs_for > rg.runs_against) as wins,
        count(*) filter (where rg.runs_for < rg.runs_against) as losses,
        sum(rg.runs_for)                                      as runs_for,
        sum(rg.runs_against)                                  as runs_against
    from retro_games as rg
    inner join {{ ref('team_xref') }} as x
        on x.retro_team_code = rg.team_code
       and rg.season between x.first_season and x.last_season
    group by 1, 2

),

api_games as (

    select season, home_team_id as team_id, home_runs as runs_for, away_runs as runs_against
    from {{ ref('stg_mlb__games') }}
    where is_final and game_type = 'R' and home_runs <> away_runs
    union all
    select season, away_team_id, away_runs, home_runs
    from {{ ref('stg_mlb__games') }}
    where is_final and game_type = 'R' and home_runs <> away_runs

),

api as (

    select
        season,
        team_id,
        count(*)                                        as games,
        count(*) filter (where runs_for > runs_against) as wins,
        count(*) filter (where runs_for < runs_against) as losses,
        sum(runs_for)                                   as runs_for,
        sum(runs_against)                               as runs_against
    from api_games
    group by 1, 2

),

combined as (

    select
        coalesce(a.season, r.season)                        as season,
        coalesce(a.team_id, r.team_id)                      as team_id,
        r.wins                                              as retro_wins,
        r.losses                                            as retro_losses,
        a.wins                                              as api_wins,
        a.losses                                            as api_losses,
        coalesce(r.wins, a.wins)                            as wins,
        coalesce(r.losses, a.losses)                        as losses,
        coalesce(r.runs_for, a.runs_for)                    as runs_for,
        coalesce(r.runs_against, a.runs_against)            as runs_against,
        case when r.season is not null and a.season is not null then 'both'
             when r.season is not null then 'retrosheet'
             else 'mlb_api' end                             as record_source
    from api as a
    full outer join retro as r
        on r.season = a.season and r.team_id = a.team_id

)

select
    c.season,
    c.team_id,
    t.abbreviation,
    t.team_name,
    t.is_focus_team,
    c.wins,
    c.losses,
    c.wins + c.losses                                                         as games,
    round(c.wins / nullif(c.wins + c.losses, 0), 3)                          as win_pct,
    c.runs_for,
    c.runs_against,
    c.runs_for - c.runs_against                                               as run_differential,
    round(pow(c.runs_for, {{ pythag_exponent }})
          / nullif(pow(c.runs_for, {{ pythag_exponent }}) + pow(c.runs_against, {{ pythag_exponent }}), 0), 3)
                                                                              as pythag_win_pct,
    round(c.wins - (c.wins + c.losses) * pow(c.runs_for, {{ pythag_exponent }})
          / nullif(pow(c.runs_for, {{ pythag_exponent }}) + pow(c.runs_against, {{ pythag_exponent }}), 0), 1)
                                                                              as wins_above_pythag,
    c.retro_wins,
    c.retro_losses,
    c.api_wins,
    c.api_losses,
    c.record_source
from combined as c
left join {{ ref('dim_teams') }} as t on t.team_id = c.team_id
