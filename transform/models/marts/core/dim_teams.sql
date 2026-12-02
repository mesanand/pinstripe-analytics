-- One row per MLB franchise (current identity), conformed across sources.

with xref as (

    select * from {{ ref('team_xref') }}

),

current_codes as (

    select
        mlb_team_id,
        abbreviation,
        team_name,
        league,
        retro_team_code as current_retro_team_code,
        row_number() over (partition by mlb_team_id order by last_season desc) as rn
    from xref

),

observed as (

    select team_id, max(season) as last_season_observed, count(*) as games_observed
    from (
        select home_team_id as team_id, season from {{ ref('stg_mlb__games') }}
        union all
        select away_team_id as team_id, season from {{ ref('stg_mlb__games') }}
    )
    group by 1

)

select
    c.mlb_team_id                           as team_id,
    c.abbreviation,
    c.team_name,
    c.league,
    c.current_retro_team_code,
    c.mlb_team_id = {{ var('focus_team_id') }} as is_focus_team,
    o.last_season_observed,
    coalesce(o.games_observed, 0)           as games_observed
from current_codes as c
left join observed as o on o.team_id = c.mlb_team_id
where c.rn = 1
