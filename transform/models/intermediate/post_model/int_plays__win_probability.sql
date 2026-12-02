-- Attach model win probability to each plate appearance and derive the
-- post-play WP and Win Probability Added (WPA).
--
-- The model only ever predicts PRE-play states. The post-play WP of a PA is
-- the pre-play WP of the next PA in the same game (that is the state the play
-- produced, including half-inning changes); after the final play of a game it
-- is the realized outcome (1 or 0). So every game's WPA sums exactly to
-- outcome - first-PA WP.

with pas as (

    select * from {{ ref('fct_plate_appearances') }}

),

wp as (

    select play_id, pre_home_wp, model_name, model_run_id, scoring_mode
    from {{ ref('stg_ml__pa_win_probability') }}

),

joined as (

    select
        pas.*,
        wp.pre_home_wp,
        wp.model_name,
        wp.model_run_id,
        wp.scoring_mode,
        case
            when pas.is_last_play_of_game then cast(pas.home_win as double)
            else lead(wp.pre_home_wp) over (partition by pas.game_pk order by pas.at_bat_index)
        end as post_home_wp
    from pas
    inner join wp using (play_id)

)

select
    *,
    post_home_wp - pre_home_wp                                                  as home_wpa,
    case when is_bottom = 1 then post_home_wp - pre_home_wp
         else pre_home_wp - post_home_wp end                                    as batting_team_wpa
from joined
