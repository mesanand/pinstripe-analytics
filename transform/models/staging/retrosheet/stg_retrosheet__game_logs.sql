-- Typed subset of the Retrosheet game logs. One row per game.

with source as (

    select * from {{ source('retrosheet', 'game_logs') }}

)

select
    strptime(game_date, '%Y%m%d')::date                       as game_date,
    cast(substr(game_date, 1, 4) as integer)                  as season,
    cast(game_number as integer)                              as game_number,
    home_team                                                 as home_team_code,
    visiting_team                                             as away_team_code,
    home_team || '-' || game_date || '-' || game_number       as retro_game_id,
    cast(home_score as integer)                               as home_score,
    cast(visiting_score as integer)                           as away_score,
    try_cast(length_in_outs as integer)                       as length_in_outs,
    day_night,
    nullif(completion_info, '')                               as completion_info,
    nullif(forfeit_info, '')                                  as forfeit_info,
    park_id,
    try_cast(attendance as integer)                           as attendance,
    try_cast(duration_minutes as integer)                     as duration_minutes,
    home_line_score,
    visiting_line_score                                       as away_line_score,
    nullif(home_starting_pitcher_id, '')                      as home_starting_pitcher_retro_id,
    nullif(visiting_starting_pitcher_id, '')                  as away_starting_pitcher_retro_id,
    source_file,
    loaded_at
from source
