select
    cast(game_pk as varchar) || '-' || lpad(cast(at_bat_index as varchar), 3, '0') as play_id,
    game_pk,
    at_bat_index,
    pre_home_wp,
    model_name,
    model_run_id,
    scoring_mode,
    scored_at
from {{ source('ml', 'pa_win_probability') }}
