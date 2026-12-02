-- Materialized as a table (not a view) because parsing ~1M play documents is
-- the most expensive step and several downstream models read it.
{{ config(materialized='table') }}

-- One row per plate appearance (allPlays entry), typed from the per-play JSON.
-- Note the API reports state AFTER the play: count.outs, result.*Score and
-- matchup.postOn{First,Second,Third}. Pre-play state is derived downstream.

with plays as (

    select game_pk, at_bat_index, play, loaded_at
    from {{ source('mlb', 'game_plays') }}

),

games as (

    select game_pk, season
    from {{ source('mlb', 'game_feeds') }}

),

joined as (

    select plays.*, games.season
    from plays
    inner join games using (game_pk)

)

select
    cast(game_pk as varchar) || '-' || lpad(cast(at_bat_index as varchar), 3, '0') as play_id,
    game_pk,
    season,
    at_bat_index,
    cast(play ->> '$.about.inning' as integer)              as inning,
    play ->> '$.about.halfInning'                           as half_inning,
    cast(play ->> '$.about.isTopInning' as boolean)         as is_top_inning,
    coalesce(cast(play ->> '$.about.isComplete' as boolean), false) as is_complete,
    coalesce(cast(play ->> '$.about.isScoringPlay' as boolean), false) as is_scoring_play,
    cast(play ->> '$.about.captivatingIndex' as integer)    as captivating_index,
    cast(replace(play ->> '$.about.startTime', 'Z', '') as timestamp) as play_start_utc,
    cast(replace(play ->> '$.about.endTime', 'Z', '') as timestamp)   as play_end_utc,
    play ->> '$.result.event'                               as event,
    play ->> '$.result.eventType'                           as event_type,
    play ->> '$.result.description'                         as description,
    cast(play ->> '$.result.rbi' as integer)                as rbi,
    coalesce(cast(play ->> '$.result.isOut' as boolean), false) as is_out,
    cast(play ->> '$.count.balls' as integer)               as balls,
    cast(play ->> '$.count.strikes' as integer)             as strikes,
    cast(play ->> '$.count.outs' as integer)                as outs_after,
    cast(play ->> '$.result.awayScore' as integer)          as away_score_after,
    cast(play ->> '$.result.homeScore' as integer)          as home_score_after,
    cast(play ->> '$.matchup.batter.id' as integer)         as batter_id,
    play ->> '$.matchup.batter.fullName'                    as batter_name,
    play ->> '$.matchup.batSide.code'                       as bat_side,
    cast(play ->> '$.matchup.pitcher.id' as integer)        as pitcher_id,
    play ->> '$.matchup.pitcher.fullName'                   as pitcher_name,
    play ->> '$.matchup.pitchHand.code'                     as pitch_hand,
    (play -> '$.matchup.postOnFirst') is not null           as runner_on_1b_after,
    (play -> '$.matchup.postOnSecond') is not null          as runner_on_2b_after,
    (play -> '$.matchup.postOnThird') is not null           as runner_on_3b_after,
    loaded_at
from joined
