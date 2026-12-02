# Handoff

Status as of 2026-11-29. Written for the next engineer or Claude session (with GitHub and infra access) that picks this up. Read CLAUDE.md first for repo invariants.

## What is fully built and verified

Everything below was executed end to end in the build session, on **real MLB data for 2022–2026** (12,148 games, 917,587 plate appearances) and on simulated data:

- **Ingestion** (`src/pinstripe/ingest`): MLB Stats API client (retries/backoff, rate limiting, concurrency), Hive-partitioned gz landing zone with atomic writes, allow-list trimming, checksum-skipping idempotent loader that splits feeds into game-level and play-level JSON rows, Retrosheet game-log downloader and loader. Real backfill: 12,148 feeds, 0 failures.
- **dbt project** (`transform/`): 20 models + 1 seed, 111 data tests, 2 unit tests, enforced contract on `ml_wp_features`, incremental `fct_plate_appearances`, custom generic tests (no packages, so no network needed). Both passes green on real data (99 + 35 nodes).
- **Modeling** (`src/pinstripe/modeling`): lookup-table, logistic, and monotonic HGB candidates (+ isotonic variants), season-level temporal split, guardrailed champion selection, game-clustered bootstrap CIs, leave-one-season-out scoring, file-based registry, metrics written to `ml.*`.
- **Analytics**: WP/WPA per plate appearance, empirical shrunk Leverage Index, pitcher-appearance fact, reliever-season usage mart, team-season leverage-alignment mart, team-season history reconciled across sources.
- **Dashboard** (`dashboard/`): four Streamlit pages; every page renders headlessly against both warehouses with no exceptions.
- **Tests**: 43 unit + 4 end-to-end pytest tests pass; ruff clean. `make demo` runs the whole pipeline from scratch in ~40 s.
- **Docs**: README, ARCHITECTURE, RESUME_BULLETS, CLAUDE.md.

Headline numbers (in README/ARCHITECTURE) come from champion run `20261130T042308Z-740b54`. Re-running `make all` reproduces them up to new data; the run id will differ.

## What is stubbed, assumed, or not yet done

- **CI has never run on GitHub.** `.github/workflows/ci.yml` mirrors commands that pass locally (Python 3.13 locally; CI pins 3.12). First push may surface environment differences.
- **No data is committed.** The real warehouse (635 MB) and landing zone (1.6 GB) are gitignored. Anyone reproducing real results must run `make all` (~35 min, mostly the first download).
- **Dashboard is not deployed** and the README has no screenshots.
- **Retrosheet 2026 game logs are not published yet** (HTTP 404). `mart_team_season_history` shows 2026 from the MLB API only; the reconciliation test covers 2022–2025. Add 2026 to `retrosheet.years` once Retrosheet publishes it.
- **MLB Stats API terms**: public, unauthenticated, and © MLBAM; assumed acceptable for personal, non-commercial portfolio use. Don't redistribute raw data.
- **Scoring is full-refresh.** `pinstripe score` rewrites `ml.pa_win_probability` every time (LOSO refits). Fine for a backfill, wasteful for nightly in-season updates.
- **Automatic runner is rule-based** (regular season, 2020+, inning > scheduled innings), not read from the feed.
- **Team crosswalk** ranges before ~1990 are approximate (current franchise codes only); only matters if Retrosheet history before 1990 is loaded.
- **Simulated data is fake** by design (CI and demo only) and labeled as such in every file it writes.
- **Model-selection caveat** (documented in ARCHITECTURE): the slice guardrails were added after the late-and-close gap was first seen on the test season; the gap was then confirmed on validation. A fresh season (2027) is the clean test.

## Prioritized next steps

1. **Publish and get CI green.** Create the GitHub repo, push, confirm both CI jobs pass; fix any 3.12-vs-3.13 or runner issues. Add a CI badge to the README. Set the repo owner as commit author (see CLAUDE.md).
2. **Screenshots + hosted dbt docs.** Run `make demo` (or `make all`), capture the four dashboard pages into `docs/img/`, embed them in the README. Publish `dbt docs generate` output via GitHub Pages from the CI artifact.
3. **Deploy the dashboard.** Add `pinstripe export-serving` that writes a slim DuckDB containing only `analytics.*`, `marts.dim_*`, `marts.mart_team_season_history`, `intermediate.int_leverage__state_table` and `ml.model_*` (expected well under 100 MB), then deploy to Streamlit Community Cloud (or use MotherDuck). Point `PINSTRIPE_DUCKDB_PATH` at it.
4. **Nightly incremental refresh** (in-season): GitHub Actions cron → `extract` (already skips landed games) → `load` (already checksum-incremental) → `transform --stage pre` (fact table already incremental) → a new `score --mode champion --new-only` that scores only unscored plate appearances with `champion_full.joblib` → `transform --stage post`. Add `dbt source freshness` as a gate.
5. **Snowflake port** (fits the target roles): add a dbt-snowflake target, convert JSON paths (`->>` → `:`) behind a small cross-adapter macro, `VARIANT` raw tables, landing zone → external stage + `COPY INTO`. See "Porting to Snowflake" in ARCHITECTURE.
6. **Model improvements**, evaluated with the existing harness: prior-season or Elo team strength so early-season form isn't just shrinkage to .500; spline/GAM logistic with inning-specific terms (could close the late-game gap with a more interpretable model); compare against the 2027 season as a fresh test; consider leverage-weighted log loss as the primary selection metric.
7. **Bullpen analysis robustness**: bootstrap CIs on team leverage alignment; use projected or prior-period K-BB% as the quality measure; add a "fireman" view (inherited runners, entry outs/bases) from `fct_pitching_appearances`.
8. **Exact pitcher attribution** for mid-PA pitching changes: keep `playEvents` substitutions in the trim allow-list and attribute by pitch.
9. **Postseason**: ingest game types F/D/L/W into separate marts; WP without the automatic runner.

## How to verify you didn't break anything

```bash
make lint && make test-all     # ~1.5 min
make demo                      # full pipeline on simulated data, ~40 s
```
