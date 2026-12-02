-- One row per game from the (trimmed) live game feed.

with source as (

    select * from {{ source('mlb', 'game_feeds') }}

)

select
    game_pk,
    season,
    game_payload ->> '$.gameData.game.type'                                       as game_type,
    game_payload ->> '$.gameData.game.doubleHeader'                               as double_header,
    cast(game_payload ->> '$.gameData.game.gameNumber' as integer)                as game_number,
    cast(game_payload ->> '$.gameData.datetime.officialDate' as date)             as official_date,
    cast(replace(game_payload ->> '$.gameData.datetime.dateTime', 'Z', '') as timestamp) as game_start_utc,
    game_payload ->> '$.gameData.datetime.dayNight'                               as day_night,
    game_payload ->> '$.gameData.status.codedGameState'                           as coded_game_state,
    game_payload ->> '$.gameData.status.detailedState'                            as detailed_state,
    (game_payload ->> '$.gameData.status.codedGameState') = 'F'                   as is_final,
    cast(game_payload ->> '$.gameData.teams.home.id' as integer)                  as home_team_id,
    game_payload ->> '$.gameData.teams.home.abbreviation'                         as home_team_abbr,
    game_payload ->> '$.gameData.teams.home.name'                                 as home_team_name,
    cast(game_payload ->> '$.gameData.teams.away.id' as integer)                  as away_team_id,
    game_payload ->> '$.gameData.teams.away.abbreviation'                         as away_team_abbr,
    game_payload ->> '$.gameData.teams.away.name'                                 as away_team_name,
    cast(game_payload ->> '$.gameData.venue.id' as integer)                       as venue_id,
    game_payload ->> '$.gameData.venue.name'                                      as venue_name,
    coalesce(cast(game_payload ->> '$.liveData.linescore.scheduledInnings' as integer), 9) as scheduled_innings,
    cast(game_payload ->> '$.liveData.linescore.currentInning' as integer)        as final_inning,
    cast(game_payload ->> '$.liveData.linescore.teams.home.runs' as integer)      as home_runs,
    cast(game_payload ->> '$.liveData.linescore.teams.away.runs' as integer)      as away_runs,
    cast(game_payload ->> '$.liveData.linescore.teams.home.hits' as integer)      as home_hits,
    cast(game_payload ->> '$.liveData.linescore.teams.away.hits' as integer)      as away_hits,
    cast(game_payload ->> '$.liveData.decisions.winner.id' as integer)            as winning_pitcher_id,
    cast(game_payload ->> '$.liveData.decisions.loser.id' as integer)             as losing_pitcher_id,
    cast(game_payload ->> '$.liveData.decisions.save.id' as integer)              as save_pitcher_id,
    n_plays,
    loaded_at
from source
