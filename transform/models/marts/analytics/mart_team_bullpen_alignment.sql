-- Grain: one row per team-season.
--
-- "Leverage alignment": does a manager hand the biggest moments to his best
-- relievers? Among qualified relievers (>= {{ var('reliever_min_appearances') }} appearances), it is
-- the Spearman rank correlation between reliever quality (K-BB%, a
-- skill stat that stabilizes quickly and is not itself driven by leverage)
-- and average entry Leverage Index. +1 = perfectly aligned, 0 = random.
-- Average ranks are used so ties are handled the textbook way.

with qualified as (

    select *
    from {{ ref('mart_bullpen_usage') }}
    where appearances >= {{ var('reliever_min_appearances') }}

),

ranked as (

    select
        *,
        (rank() over (partition by season, team_id order by k_minus_bb_pct)
          + count(*) over (partition by season, team_id) + 1
          - rank() over (partition by season, team_id order by k_minus_bb_pct desc)) / 2.0 as quality_rank,
        (rank() over (partition by season, team_id order by avg_entry_leverage_index)
          + count(*) over (partition by season, team_id) + 1
          - rank() over (partition by season, team_id order by avg_entry_leverage_index desc)) / 2.0 as leverage_rank,
        row_number() over (partition by season, team_id order by k_minus_bb_pct desc) as quality_order
    from qualified

),

team as (

    select
        season,
        team_id,
        bool_or(is_focus_team)                                                     as is_focus_team,
        count(*)                                                                   as qualified_relievers,
        corr(quality_rank, leverage_rank)                                          as leverage_alignment,
        sum(high_leverage_appearances) filter (where quality_order <= 3)::double
            / nullif(sum(high_leverage_appearances), 0)                           as top3_share_of_high_leverage,
        sum(total_wpa)                                                             as qualified_bullpen_wpa,
        arg_max(pitcher_name, avg_entry_leverage_index)                            as highest_leverage_reliever
    from ranked
    group by season, team_id

)

select
    t.*,
    d.abbreviation,
    rank() over (partition by t.season order by t.leverage_alignment desc nulls last) as alignment_rank_in_season,
    count(*) over (partition by t.season)                                              as teams_in_season
from team as t
left join {{ ref('dim_teams') }} as d using (team_id)
