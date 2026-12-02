-- Grain: one row per reliever x team x season.
-- How hard was each reliever leaned on (leverage on entry / faced), how good
-- was he (K-BB%, RA9), and what did it produce (WPA)?

{% set high_lev = var('high_leverage_threshold') %}

with relief as (

    select * from {{ ref('fct_pitching_appearances') }}
    where not is_starter

)

select
    season,
    team_id,
    pitcher_id,
    any_value(pitcher_name)                                                     as pitcher_name,
    bool_or(is_focus_team)                                                      as is_focus_team,
    count(*)                                                                    as appearances,
    sum(batters_faced)                                                          as batters_faced,
    round(sum(outs_recorded) / 3.0, 1)                                          as innings_pitched,
    sum(strikeouts)::double / nullif(sum(batters_faced), 0)                    as k_pct,
    sum(walks)::double / nullif(sum(batters_faced), 0)                         as bb_pct,
    (sum(strikeouts) - sum(walks))::double / nullif(sum(batters_faced), 0)     as k_minus_bb_pct,
    27.0 * sum(runs_allowed) / nullif(sum(outs_recorded), 0)                   as runs_allowed_per_9,
    avg(entry_leverage_index)                                                   as avg_entry_leverage_index,
    sum(avg_leverage_faced * batters_faced) / nullif(sum(batters_faced), 0)    as avg_leverage_faced,
    count(*) filter (where entry_leverage_index >= {{ high_lev }})              as high_leverage_appearances,
    count(*) filter (where entry_leverage_index >= {{ high_lev }})::double / count(*) as high_leverage_share,
    sum(pitcher_wpa)                                                            as total_wpa,
    sum(pitcher_wpa) / count(*)                                                 as wpa_per_appearance
from relief
group by season, team_id, pitcher_id
