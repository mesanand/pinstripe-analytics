-- One row per player seen as a batter or pitcher, with the most recent name used.

with appearances as (

    select batter_id as player_id, batter_name as player_name, play_start_utc, 'batter' as role
    from {{ ref('stg_mlb__plays') }}
    where batter_id is not null
    union all
    select pitcher_id as player_id, pitcher_name as player_name, play_start_utc, 'pitcher' as role
    from {{ ref('stg_mlb__plays') }}
    where pitcher_id is not null

)

select
    player_id,
    arg_max(player_name, play_start_utc)              as player_name,
    bool_or(role = 'batter')                          as has_batted,
    bool_or(role = 'pitcher')                         as has_pitched,
    min(play_start_utc)::date                         as first_seen_date,
    max(play_start_utc)::date                         as last_seen_date
from appearances
group by player_id
