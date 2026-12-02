-- Cross-source reconciliation: for every team-season covered by BOTH
-- Retrosheet and the MLB Stats API, wins and losses must match exactly.
-- Catches missing feeds, double-loaded games, and crosswalk errors
-- (e.g. a franchise code change like OAK -> ATH).

select season, team_id, abbreviation, retro_wins, api_wins, retro_losses, api_losses
from {{ ref('mart_team_season_history') }}
where record_source = 'both'
  and (retro_wins <> api_wins or retro_losses <> api_losses)
