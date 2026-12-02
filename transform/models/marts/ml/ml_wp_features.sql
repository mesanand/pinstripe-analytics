-- The feature interface between the warehouse and the model.
--
-- Only deterministic, row-local features live here. Anything that has to be
-- *fit* (e.g. the run-expectancy encoding) is learned inside the sklearn
-- pipeline on the training fold only, so it cannot leak across the split.
-- The contract (see _ml__models.yml) pins names and types, so a change here
-- fails the dbt build instead of silently breaking training.

select
    play_id,
    game_pk,
    season,
    at_bat_index,
    inning,
    is_bottom,
    outs_before                                                       as outs,
    case when on_1b_before then 1 else 0 end                          as on_1b,
    case when on_2b_before then 1 else 0 end                          as on_2b,
    case when on_3b_before then 1 else 0 end                          as on_3b,
    base_state_before                                                 as base_state,
    home_score_diff_before                                            as home_score_diff,
    scheduled_innings,
    -- Half-innings left including the current one: 18 at the top of the 1st,
    -- 1 in the bottom of the last scheduled inning. In extra innings every
    -- inning is potentially the last, so it stays at 2 (top) / 1 (bottom).
    case
        when inning > scheduled_innings then 2 - is_bottom
        else 2 * scheduled_innings - (2 * (inning - 1) + is_bottom)
    end                                                               as half_innings_left,
    case when is_extra_innings then 1 else 0 end                      as is_extra_innings,
    case when is_ghost_runner_half then 1 else 0 end                  as is_ghost_runner_half,
    home_form_win_pct,
    away_form_win_pct,
    home_form_run_diff_pg - away_form_run_diff_pg                     as form_run_diff_pg_gap,
    runs_rest_of_half                                                 as target_runs_rest_of_half,
    home_win
from {{ ref('fct_plate_appearances') }}
