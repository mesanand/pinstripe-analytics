-- Reconcile two independent parts of the feed: the score after the final
-- plate appearance (liveData.plays) must equal the final line score
-- (liveData.linescore). Also guarantees exactly one terminal play per game.

with terminal as (

    select
        game_pk,
        count(*) filter (where is_last_play_of_game)                       as n_terminal,
        max(home_score_after) filter (where is_last_play_of_game)          as last_home,
        max(away_score_after) filter (where is_last_play_of_game)          as last_away,
        any_value(home_final_runs)                                         as final_home,
        any_value(away_final_runs)                                         as final_away
    from {{ ref('int_plays__game_state') }}
    group by game_pk

)

select *
from terminal
where n_terminal <> 1
   or last_home <> final_home
   or last_away <> final_away
