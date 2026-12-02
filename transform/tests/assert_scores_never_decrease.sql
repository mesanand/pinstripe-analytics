-- Within a game, each team's score after a plate appearance can never be lower
-- than its score before it. A failure means plays are out of order or the
-- pre-play state reconstruction is broken.

select play_id, home_score_before, home_score_after, away_score_before, away_score_after
from {{ ref('int_plays__game_state') }}
where home_score_after < home_score_before
   or away_score_after < away_score_before
