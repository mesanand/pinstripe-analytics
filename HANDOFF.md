# Handoff

Status as of 2026-12-01 (second session: deployment + incremental refresh; see "Session 2" below). Written for the next engineer or Claude session (with GitHub and infra access) that picks this up. Read CLAUDE.md first for repo invariants.

## What is fully built and verified

Everything below was executed end to end in the build session, on **real MLB data for 2022–2026** (12,148 games, 917,587 plate appearances) and on simulated data:

- **Ingestion** (`src/pinstripe/ingest`): MLB Stats API client (retries/backoff, rate limiting, concurrency), Hive-partitioned gz landing zone with atomic writes, allow-list trimming, checksum-skipping idempotent loader that splits feeds into game-level and play-level JSON rows, Retrosheet game-log downloader and loader. Real backfill: 12,148 feeds, 0 failures.
- **dbt project** (`transform/`): 20 models + 1 seed, 111 data tests, 2 unit tests, enforced contract on `ml_wp_features`, incremental `fct_plate_appearances`, custom generic tests (no packages, so no network needed). Both passes green on real data (99 + 35 nodes).
- **Modeling** (`src/pinstripe/modeling`): lookup-table, logistic, and monotonic HGB candidates (+ isotonic variants), season-level temporal split, guardrailed champion selection, game-clustered bootstrap CIs, leave-one-season-out scoring, file-based registry, metrics written to `ml.*`.
- **Analytics**: WP/WPA per plate appearance, empirical shrunk Leverage Index, pitcher-appearance fact, reliever-season usage mart, team-season leverage-alignment mart, team-season history reconciled across sources.
- **Dashboard** (`dashboard/`): four Streamlit pages; every page renders headlessly against both warehouses with no exceptions.
- **Tests**: 43 unit + 4 end-to-end pytest tests pass; ruff clean. `make demo` runs the whole pipeline from scratch in ~40 s.
- **Docs**: README, ARCHITECTURE, RESUME_BULLETS, CLAUDE.md.

Headline numbers (in README/ARCHITECTURE) were re-verified in session 2 from a from-scratch real-data run, champion run `20261201T214338Z-833ae4` (`hgb_g1`); every model metric matched the first run (`20261130T042308Z-740b54`) to the published precision. The one change: Yankees 2022 leverage alignment is 0.055 (published as 0.06, now 0.05). It is a rank correlation over about a dozen relievers, so one rank swap from out-of-fold refits moves it; treat the second decimal as noise.

## Session 2 (2026-12-01): built and verified locally on Windows / Python 3.13

- **`pinstripe score --new-only`** (`modeling/score.py:score_new`): appends champion scores only for plate
  appearances missing from `ml.pa_win_probability`; existing (out-of-fold) scores are untouched. E2E test
  deletes a game's scores, re-scores, and checks the rest are byte-identical; a second run is a no-op.
- **`pinstripe export-serving`** (`serving.py`): slim DuckDB with only the 10 tables the dashboard reads; the
  play-level fact is cut to focus-team games and dashboard columns. Atomic (temp file + rename). E2E test runs
  every dashboard query against the export. Synthetic: 78 MB -> 3.2 MB.
- **Dashboard can read a hosted file**: `PINSTRIPE_DUCKDB_PATH` may be an `https://` URL (downloaded once).
  `dashboard/requirements.txt` is ready for Streamlit Community Cloud.
- **`.github/workflows/nightly.yml`**: in-season cron, state in the Actions cache, first run backfills + trains,
  later runs extract current season -> load -> dbt pre -> `dbt source freshness` -> `score --new-only` -> dbt post
  -> export-serving; opt-in publish to a `serving-latest` release (`PUBLISH_SERVING=true` repo variable).
- **CI**: adds `score --new-only` and `export-serving` smoke steps, a `docs-pages` job that publishes dbt docs to
  GitHub Pages, `workflow_dispatch`, and lints `scripts/`.
- **`scripts/capture_screenshots.py`**: Playwright capture of all four pages (dev-only; needs `pip install playwright`).
  Real-data screenshots are in `docs/img/` and embedded in the README.
- **Full real-data run reproduced from scratch on Windows**: 12,148 feeds, 0 failures; dbt 99 + 35 nodes green incl.
  Retrosheet reconciliation 2022-2025; serving export 765 MB -> 6.8 MB. (Load took ~5 min of actual work; a
  ~2 h gap in the log was the machine sleeping, not the loader.)
- `.gitattributes` forces LF so Linux CI sees the same files as Windows checkouts.
- Tests: 43 unit + 6 end-to-end pass; ruff clean; `pinstripe run --synthetic` passes on Windows.

**Not run yet (needs GitHub/Streamlit access):** neither workflow has executed on GitHub; Pages must be enabled
(Settings -> Pages -> Source: GitHub Actions); the Streamlit app is not created. CI's Python 3.12 pin was not
tested locally (only 3.13 is installed here).

## What is stubbed, assumed, or not yet done

- **CI has never run on GitHub.** `.github/workflows/ci.yml` mirrors commands that pass locally (Python 3.13 locally; CI pins 3.12). First push may surface environment differences.
- **No data is committed.** The real warehouse (635 MB) and landing zone (1.6 GB) are gitignored. Anyone reproducing real results must run `make all` (~35 min, mostly the first download).
- **Dashboard is not deployed** (everything needed is in place: see Session 2).
- **Retrosheet 2026 game logs are not published yet** (HTTP 404). `mart_team_season_history` shows 2026 from the MLB API only; the reconciliation test covers 2022–2025. Add 2026 to `retrosheet.years` once Retrosheet publishes it.
- **MLB Stats API terms**: public, unauthenticated, and © MLBAM; assumed acceptable for personal, non-commercial portfolio use. Don't redistribute raw data.
- **Scoring**: `pinstripe score` is full-refresh (LOSO refits); `pinstripe score --new-only` is the incremental path the nightly workflow uses. New games are scored by `champion_full`, which never trained on them; after a season ends, re-run `train` + `score` (workflow_dispatch with `retrain`) so that season gets out-of-fold scores too.
- **Automatic runner is rule-based** (regular season, 2020+, inning > scheduled innings), not read from the feed.
- **Team crosswalk** ranges before ~1990 are approximate (current franchise codes only); only matters if Retrosheet history before 1990 is loaded.
- **Simulated data is fake** by design (CI and demo only) and labeled as such in every file it writes.
- **Model-selection caveat** (documented in ARCHITECTURE): the slice guardrails were added after the late-and-close gap was first seen on the test season; the gap was then confirmed on validation. A fresh season (2027) is the clean test.

## Prioritized next steps

1. **Publish and get CI green.** Create the GitHub repo, push, confirm the CI jobs pass (fix any 3.12-vs-3.13
   differences). Enable Pages (Source: GitHub Actions) so `docs-pages` publishes dbt docs. CI + docs badges are in the README.
   Set the repo owner as commit author (see CLAUDE.md).
2. **Deploy the dashboard.** Run `nightly-refresh` once by hand (first run backfills, ~40 min), set
   `PUBLISH_SERVING=true`, re-run, then create the Streamlit Community Cloud app (`dashboard/app.py`) with
   `PINSTRIPE_DUCKDB_PATH` = the `serving-latest` release asset URL. Add the live link to the README.
3. **Before the 2027 season:** add 2026 to `retrosheet.years` once Retrosheet publishes it; after the season,
   run `nightly-refresh` with `retrain` so 2027 gets out-of-fold scores and becomes the clean test season.
4. **Hosted model card on real data:** the Pages docs are built from the synthetic warehouse (same schema and
   lineage). If real-data docs are wanted, generate them in `nightly-refresh` and deploy from there instead.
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
