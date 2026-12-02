-- Reconstruct the game state BEFORE each plate appearance.
--
-- The API only reports post-play state, so the pre-play state of PA n is the
-- post-play state of PA n-1 in the same half-inning (outs, runners) or game
-- (score). The first PA of a half-inning starts with 0 outs and empty bases,
-- except in regular-season extra innings from 2020 on, where an automatic
-- runner starts on second ("ghost runner"). "Extra" is relative to the
-- game's scheduled innings, which handles the 7-inning doubleheaders of
-- 2020-2021 correctly.
--
-- Only completed plays from final regular-season games with a decisive
-- result are kept: those are the only rows with a well-defined label.

with games as (

    select
        game_pk,
        season,
        game_type,
        official_date,
        game_start_utc,
        home_team_id,
        away_team_id,
        scheduled_innings,
        home_runs as home_final_runs,
        away_runs as away_final_runs
    from {{ ref('stg_mlb__games') }}
    where is_final
      and game_type = 'R'
      and home_runs <> away_runs

),

plays as (

    select p.*
    from {{ ref('stg_mlb__plays') }} as p
    inner join games as g using (game_pk)
    where p.is_complete

),

with_lags as (

    select
        p.*,
        g.game_type,
        g.official_date,
        g.game_start_utc,
        g.home_team_id,
        g.away_team_id,
        g.scheduled_innings,
        g.home_final_runs,
        g.away_final_runs,
        row_number() over half_w                       as pa_number_in_half,
        count(*) over half_all                         as pas_in_half,
        lag(p.outs_after) over half_w                  as prev_outs_after,
        lag(p.runner_on_1b_after) over half_w          as prev_on_1b,
        lag(p.runner_on_2b_after) over half_w          as prev_on_2b,
        lag(p.runner_on_3b_after) over half_w          as prev_on_3b,
        lag(p.home_score_after) over game_w            as prev_home_score,
        lag(p.away_score_after) over game_w            as prev_away_score,
        row_number() over game_desc                    as reverse_pa_number,
        last_value(case when p.is_top_inning then p.away_score_after else p.home_score_after end)
            over half_all                              as batting_score_end_of_half
    from plays as p
    inner join games as g using (game_pk)
    window
        half_w    as (partition by p.game_pk, p.inning, p.is_top_inning order by p.at_bat_index),
        half_all  as (partition by p.game_pk, p.inning, p.is_top_inning order by p.at_bat_index
                      rows between unbounded preceding and unbounded following),
        game_w    as (partition by p.game_pk order by p.at_bat_index),
        game_desc as (partition by p.game_pk order by p.at_bat_index desc)

),

pre_state as (

    select
        *,
        (game_type = 'R'
            and season >= {{ var('ghost_runner_first_season') }}
            and inning > scheduled_innings)                               as is_ghost_runner_half,
        pa_number_in_half = 1                                              as is_first_pa_of_half,
        least(coalesce(prev_outs_after, 0), 2)                             as outs_before,
        coalesce(prev_home_score, 0)                                       as home_score_before,
        coalesce(prev_away_score, 0)                                       as away_score_before
    from with_lags

),

final as (

    select
        play_id,
        game_pk,
        season,
        game_type,
        official_date,
        game_start_utc,
        at_bat_index,
        inning,
        is_top_inning,
        case when is_top_inning then 0 else 1 end                          as is_bottom,
        scheduled_innings,
        inning > scheduled_innings                                         as is_extra_innings,
        is_ghost_runner_half,
        home_team_id,
        away_team_id,
        case when is_top_inning then away_team_id else home_team_id end    as batting_team_id,
        case when is_top_inning then home_team_id else away_team_id end    as fielding_team_id,
        batter_id,
        batter_name,
        bat_side,
        pitcher_id,
        pitcher_name,
        pitch_hand,
        event,
        event_type,
        description,
        captivating_index,

        -- state before the plate appearance
        outs_before,
        case when is_first_pa_of_half then false else prev_on_1b end                    as on_1b_before,
        case when is_first_pa_of_half then is_ghost_runner_half else prev_on_2b end      as on_2b_before,
        case when is_first_pa_of_half then false else prev_on_3b end                    as on_3b_before,
        home_score_before,
        away_score_before,
        home_score_before - away_score_before                                            as home_score_diff_before,

        -- state after the plate appearance (as reported by the API)
        outs_after,
        runner_on_1b_after                                                               as on_1b_after,
        runner_on_2b_after                                                               as on_2b_after,
        runner_on_3b_after                                                               as on_3b_after,
        home_score_after,
        away_score_after,

        -- play outcomes
        case when is_top_inning then away_score_after - away_score_before
             else home_score_after - home_score_before end                               as runs_on_play,
        greatest(outs_after - outs_before, 0)                                            as outs_on_play,
        batting_score_end_of_half
            - case when is_top_inning then away_score_before else home_score_before end  as runs_rest_of_half,

        -- position flags
        is_first_pa_of_half,
        pa_number_in_half = pas_in_half                                                  as is_last_pa_of_half,
        reverse_pa_number = 1                                                            as is_last_play_of_game,
        prev_outs_after = 3                                                              as follows_third_out,

        -- label
        home_final_runs,
        away_final_runs,
        case when home_final_runs > away_final_runs then 1 else 0 end                    as home_win,
        loaded_at
    from pre_state

)

select
    *,
    (case when on_1b_before then 1 else 0 end)
      + (case when on_2b_before then 2 else 0 end)
      + (case when on_3b_before then 4 else 0 end)  as base_state_before
from final
