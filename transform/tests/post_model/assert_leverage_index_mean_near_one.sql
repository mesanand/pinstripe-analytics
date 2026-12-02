{{ config(tags=['post_model']) }}

-- By definition the plate-appearance-weighted average Leverage Index is 1.0.
-- int_leverage__state_table renormalizes after shrinkage, so this must hold
-- to floating-point precision.

select avg(leverage_index) as mean_li
from {{ ref('fct_pa_win_probability') }}
having abs(avg(leverage_index) - 1.0) > 1e-6
