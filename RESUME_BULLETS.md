# Resume bullets

**Pinstripe Analytics: MLB Win Probability & Bullpen Leverage Pipeline** | Python, DuckDB, dbt, scikit-learn, Streamlit, GitHub Actions

- Engineered an idempotent ELT pipeline ingesting 12,148 MLB games (917K plate appearances) from the MLB Stats API and Retrosheet into a DuckDB warehouse, modeled in dbt across staging, intermediate and mart layers with 113 automated checks, including an exact win-loss reconciliation of 120 team-seasons across both sources.
- Built and validated a win-probability model on a season-level temporal split, selecting a monotonic gradient-boosting model that reached 0.470 log loss and 0.850 AUC on a held-out season (37% Brier skill over baseline) and cut error in late-and-close situations by 2.5% and in extra innings by 8% against a logistic benchmark, with game-clustered bootstrap confidence intervals.
- Derived Tango's Leverage Index from model output to quantify how well teams matched relievers to high-stakes moments, showing the Yankees climbed from 28th to 8th of 30 in bullpen leverage alignment from 2022 to 2026, and surfaced the findings in a four-page Streamlit dashboard.

## Shorter variants (for a one-line project entry)

- Built a dbt + DuckDB pipeline over 917K MLB plate appearances with 113 data-quality checks and a win-probability model scoring 0.850 AUC on a held-out season.
- Quantified Yankees bullpen leverage alignment (28th → 8th of 30, 2022–2026) from a custom win-probability model and Leverage Index built on the MLB Stats API.

## Talking points if asked

- Why a temporal split by season, and why confidence intervals have to resample whole games.
- The 7-feature logistic model won overall validation loss; slice guardrails picked boosting because it is better exactly where leverage is computed.
- A DuckDB out-of-memory failure traced to JSON parsing cost, fixed by splitting payloads at their natural grain (the same pattern as Snowflake VARIANT + FLATTEN).
- Postponed games report `abstractGameState = "Final"`; completion has to be keyed on `codedGameState`.
