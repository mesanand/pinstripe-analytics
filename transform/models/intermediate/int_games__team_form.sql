-- Point-in-time team strength going into each game, using ONLY games that
-- finished earlier in the same season (no leakage of the game's own result
-- or anything after it). Early-season values are shrunk toward average with
-- {{ var('team_form_prior_games') }} pseudo-games, so a 3-0 start does not
-- read as a .750 team.

{% set k = var('team_form_prior_games') %}

with games as (

    select
        game_pk,
        season,
        game_start_utc,
        coalesce(game_number, 1) as game_number,
        home_team_id,
        away_team_id,
        home_runs,
        away_runs
    from {{ ref('stg_mlb__games') }}
    where is_final
      and game_type = 'R'
      and home_runs <> away_runs

),

team_games as (

    select game_pk, season, game_start_utc, game_number, home_team_id as team_id, true as is_home,
           case when home_runs > away_runs then 1 else 0 end as win, home_runs as runs_for, away_runs as runs_against
    from games
    union all
    select game_pk, season, game_start_utc, game_number, away_team_id as team_id, false as is_home,
           case when away_runs > home_runs then 1 else 0 end as win, away_runs as runs_for, home_runs as runs_against
    from games

),

cumulative as (

    select
        *,
        coalesce(sum(win) over prior, 0)            as prior_wins,
        coalesce(count(*) over prior, 0)            as prior_games,
        coalesce(sum(runs_for) over prior, 0)       as prior_runs_for,
        coalesce(sum(runs_against) over prior, 0)   as prior_runs_against
    from team_games
    window prior as (
        partition by team_id, season
        order by game_start_utc, game_number, game_pk
        rows between unbounded preceding and 1 preceding
    )

)

select
    game_pk,
    team_id,
    is_home,
    season,
    prior_games,
    prior_wins,
    (prior_wins + 0.5 * {{ k }}) / (prior_games + {{ k }})                     as shrunk_win_pct,
    (prior_runs_for - prior_runs_against) / (prior_games + {{ k }}.0)         as shrunk_run_diff_per_game
from cumulative
