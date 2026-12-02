{{ config(tags=['post_model']) }}

-- WPA telescopes: summed over a game, home WPA must equal
-- (home outcome - home WP before the first plate appearance).

with per_game as (

    select
        game_pk,
        sum(home_wpa)                                   as total_home_wpa,
        arg_min(pre_home_wp, at_bat_index)              as first_wp,
        any_value(home_win)                             as home_win
    from {{ ref('fct_pa_win_probability') }}
    group by game_pk

)

select *
from per_game
where abs(total_home_wpa - (home_win - first_wp)) > 1e-9
