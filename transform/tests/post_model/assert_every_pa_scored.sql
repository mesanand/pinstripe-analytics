{{ config(tags=['post_model']) }}

-- Every plate appearance in the fact table must have a model score, otherwise
-- post-play WP (and therefore WPA and leverage) would be computed across gaps.

select f.play_id
from {{ ref('fct_plate_appearances') }} as f
left join {{ ref('stg_ml__pa_win_probability') }} as w using (play_id)
where w.play_id is null
