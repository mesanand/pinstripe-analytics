-- One row per game_pk. Postponed games are listed on both their original and
-- make-up dates; keep the listing that actually reached a final state and
-- remember that the game was postponed.

with source as (

    select * from {{ source('mlb', 'schedule_games') }}

),

parsed as (

    select
        game_pk,
        schedule_date,
        season,
        payload ->> '$.gameType'                                   as game_type,
        cast(replace(payload ->> '$.gameDate', 'Z', '') as timestamp) as game_start_utc,
        cast(payload ->> '$.officialDate' as date)                 as official_date,
        payload ->> '$.status.codedGameState'                      as coded_game_state,
        payload ->> '$.status.detailedState'                       as detailed_state,
        cast(payload ->> '$.teams.home.team.id' as integer)        as home_team_id,
        cast(payload ->> '$.teams.away.team.id' as integer)        as away_team_id,
        cast(payload ->> '$.teams.home.score' as integer)          as home_score,
        cast(payload ->> '$.teams.away.score' as integer)          as away_score,
        cast(payload ->> '$.venue.id' as integer)                  as venue_id,
        payload ->> '$.doubleHeader'                               as double_header,
        cast(payload ->> '$.gameNumber' as integer)                as game_number,
        cast(payload ->> '$.scheduledInnings' as integer)          as scheduled_innings,
        loaded_at
    from source

),

ranked as (

    select
        *,
        count(*) over (partition by game_pk)                                  as n_listings,
        bool_or(coded_game_state = 'D') over (partition by game_pk)           as was_postponed,
        row_number() over (
            partition by game_pk
            order by (coded_game_state = 'F') desc, schedule_date desc
        )                                                                      as listing_rank
    from parsed

)

select
    game_pk,
    season,
    game_type,
    schedule_date,
    official_date,
    game_start_utc,
    coded_game_state,
    detailed_state,
    coded_game_state = 'F'  as is_completed,
    home_team_id,
    away_team_id,
    home_score,
    away_score,
    venue_id,
    double_header,
    game_number,
    scheduled_innings,
    n_listings,
    was_postponed,
    loaded_at
from ranked
where listing_rank = 1
