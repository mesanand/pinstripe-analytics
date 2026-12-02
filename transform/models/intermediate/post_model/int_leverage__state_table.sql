-- Empirical Leverage Index table (Tom Tango's definition):
--
--   LI(state) = E[ |WP swing of the next PA| given state ] / E[ |WP swing| over all PAs ]
--
-- States follow Tango's table: inning (9 = 9th or later), half, outs, base
-- state, and home run differential capped at +/-{{ var('leverage_score_diff_cap') }}.
-- Sparse cells (e.g. down 4 with the bases loaded in the 2nd) are shrunk
-- toward their parent cell (same inning/half/score, all base-out states) with
-- {{ var('leverage_shrinkage_pseudo_count') }} pseudo-observations, an empirical-Bayes style
-- estimate that keeps rare states from producing absurd LI values.
-- The smoothed LI is renormalized so its PA-weighted mean is exactly 1.0,
-- matching the definition (the raw LI has that property by construction).

{% set cap = var('leverage_score_diff_cap') %}
{% set m = var('leverage_shrinkage_pseudo_count') %}

with bucketed as (

    select
        least(inning, 9)                                                   as inning_bucket,
        is_bottom,
        outs_before,
        base_state_before,
        greatest(least(home_score_diff_before, {{ cap }}), -{{ cap }})     as score_diff_bucket,
        abs(post_home_wp - pre_home_wp)                                    as abs_wp_swing
    from {{ ref('int_plays__win_probability') }}

),

overall as (

    select avg(abs_wp_swing) as overall_mean_swing from bucketed

),

cells as (

    select
        inning_bucket, is_bottom, outs_before, base_state_before, score_diff_bucket,
        count(*)            as n_pas,
        avg(abs_wp_swing)   as mean_swing
    from bucketed
    group by all

),

parents as (

    select
        inning_bucket, is_bottom, score_diff_bucket,
        sum(mean_swing * n_pas) / sum(n_pas) as parent_mean_swing
    from cells
    group by all

),

smoothed as (

    select
        c.*,
        p.parent_mean_swing,
        (c.n_pas * c.mean_swing + {{ m }} * p.parent_mean_swing) / (c.n_pas + {{ m }}) as smoothed_mean_swing
    from cells as c
    inner join parents as p using (inning_bucket, is_bottom, score_diff_bucket)

),

normalizer as (

    -- Shrinkage moves mass between cells, so re-anchor: LI is relative to the
    -- average PA, hence the PA-weighted mean of the final LI must be exactly 1.
    select sum(n_pas * smoothed_mean_swing) / sum(n_pas) as mean_smoothed_swing
    from smoothed

)

select
    s.inning_bucket,
    s.is_bottom,
    s.outs_before,
    s.base_state_before,
    s.score_diff_bucket,
    s.n_pas,
    s.mean_swing,
    s.parent_mean_swing,
    s.smoothed_mean_swing,
    s.mean_swing / o.overall_mean_swing                 as raw_leverage_index,
    s.smoothed_mean_swing / n.mean_smoothed_swing       as leverage_index
from smoothed as s
cross join overall as o
cross join normalizer as n
