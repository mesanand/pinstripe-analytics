# Architecture

## The two-minute version

**What it does.** Pulls every MLB regular-season plate appearance from the public MLB Stats API, models it in a local DuckDB warehouse with dbt, trains a win-probability (WP) model, turns WP into Win Probability Added (WPA) and Leverage Index (LI), and uses LI to grade how well the Yankees matched their best relievers to their biggest moments.

**Why win probability (over a standalone bullpen model).** WP is the foundation the bullpen question needs anyway: leverage *is* the expected WP swing of the next plate appearance. Building WP first gives one modeling story (state → probability → leverage → usage), and it is a probability product, so it forces a real evaluation discipline (proper scoring rules, calibration, honest splits).

```mermaid
flowchart LR
  A[MLB Stats API<br/>/schedule, /feed/live] -->|extract: retries, rate limit,<br/>atomic writes| L[(Landing zone<br/>gz JSON, Hive partitions)]
  R[Retrosheet<br/>game logs] --> L
  L -->|load: sha256-skip,<br/>idempotent upserts| RAW[(DuckDB raw<br/>JSON per game / per play)]
  RAW --> S[dbt staging] --> I[dbt intermediate<br/>pre-play state, team form] --> M[dbt marts<br/>facts, dims, ML features]
  M -->|contract-enforced| T[train: temporal split,<br/>guardrailed selection]
  T --> SC[score: leave-one-season-out] --> ML[(ml.pa_win_probability)]
  ML --> P2[dbt pass 2: WPA, Leverage Index,<br/>bullpen marts] --> D[Streamlit]
```

**Key numbers (real data, 2022–2026):** 12,148 games · 917,587 plate appearances · 113 dbt checks green · 120 team-seasons reconciled exactly across two independent sources · champion WP model on the held-out 2026 season: log loss 0.470, Brier 0.158 (37% skill vs. a constant), AUC 0.850, ECE 1.0%.

## Decisions at a glance

| Area | Choice | Why | Trade-off accepted |
|---|---|---|---|
| Source | MLB Stats API `/api/v1/schedule` + `/api/v1.1/game/{gamePk}/feed/live`; Retrosheet game logs as a second source | Official, current, plate-appearance-level, free. Retrosheet is independent, so it can *validate* the API | Undocumented-in-public JSON (validated against live responses); MLBAM terms limit use to non-commercial |
| Grain of truth | Gzipped raw responses in a Hive-partitioned landing zone | Warehouse is disposable: rebuild without re-hitting the API; replay after logic changes | 1.6 GB on disk for 5 seasons |
| Warehouse | DuckDB file | Zero-ops, columnar, fast enough (dbt pass 1 on 918k PAs: 21 s), and dbt-duckdb is mature | Single writer, no concurrency; see "Porting to Snowflake" |
| Raw modeling | JSON columns (schema-on-read), split at natural grain: one game document + one row per play | Mirrors a Snowflake VARIANT + FLATTEN pattern. Splitting was forced by a measured failure (below) | Loader does one structural step (array → rows) |
| Transform | dbt with staging → intermediate → marts, two passes | Lineage, tests, docs for free; the second pass is needed because model scores are an input to analytics marts | Orchestration has to sequence dbt → Python → dbt |
| Model | Histogram gradient boosting with monotonic constraints, early-stopped on a game-grouped holdout | Best on the slices that matter (late/close, extras) at equal overall accuracy | Less interpretable than the logistic runner-up |
| Validation | Season-level temporal split; game-clustered bootstrap CIs | Tests on a future season; PAs within a game share an outcome, so row-level CIs would be several times too narrow | Only one test season per run |
| Serving | Streamlit reading DuckDB read-only | Fast to build, easy to run locally | Not deployed; warehouse too large to ship as-is |

## Ingestion

- **Endpoints.** One schedule call per season (`sportId=1&season=YYYY&gameType=R`), then one live-feed call per completed game. The client uses a pooled `requests.Session`, `urllib3.Retry` with exponential backoff that honors `Retry-After` on 429/5xx, a thread-safe minimum interval between calls, and 4 worker threads. A real 12,148-game backfill completed with 0 failures; transient connection resets were retried transparently.
- **Real-world quirks handled.** A postponed game appears twice in the schedule under the same `gamePk`, and its `abstractGameState` is `"Final"` even though it was not played. Completion is therefore keyed on `codedGameState = 'F'` (covers "Final" and "Completed Early"), and staging de-duplicates listings while keeping a `was_postponed` flag. Retrosheet changed the Athletics' code from `OAK` to `ATH` in 2025, so the team crosswalk seed carries validity ranges (type-2 style).
- **Idempotency.** Landing writes are atomic (temp file + rename). The loader skips files whose sha256 matches the last load and upserts by natural key in a transaction, so re-running any step is safe and incremental by default.
- **Trimming.** The full feed (~890 KB, mostly pitch-by-pitch events) stays in the landing zone; the warehouse receives an explicit allow-list of fields (~63 KB, 1/14 the size), so an API change can never silently alter what is loaded.

**A measured design correction.** The first version stored one ~60 KB JSON document per game and extracted ~30 fields in staging. DuckDB exhausted 4.7 GB of memory on just 1,800 games: it parses JSON per expression, per 2,048-row vector, so cost scales with fields × rows-per-vector × document size. Splitting each feed at load time into a ~1 KB game document plus one ~0.8 KB row per play fixed it outright (full 12k-game build: 21 s). The same split is what you would do in Snowflake with `LATERAL FLATTEN` at load.

## Data model (dbt)

| Layer | Models | Notes |
|---|---|---|
| Sources | `raw.mlb_schedule_games`, `raw.mlb_game_feeds`, `raw.mlb_game_plays`, `raw.retrosheet_game_logs`, `ml.*` | Python owns `raw` and `ml`; dbt owns everything else |
| Staging | `stg_mlb__schedule`, `stg_mlb__games`, `stg_mlb__plays`, `stg_retrosheet__game_logs`, `stg_ml__pa_win_probability` | Typing, renaming, de-dup; one model per source entity |
| Intermediate | `int_plays__game_state`, `int_games__team_form`, `int_pitching__appearances`; post-model: `int_plays__win_probability`, `int_leverage__state_table` | The interesting SQL lives here |
| Marts | core: `dim_teams`, `dim_players`, `dim_games`, `fct_plate_appearances` (incremental) · history: `mart_team_season_history` · ml: `ml_wp_features` (contract) · analytics: `fct_pa_win_probability`, `fct_pitching_appearances`, `mart_bullpen_usage`, `mart_team_bullpen_alignment` | Facts at plate-appearance and pitcher-appearance grain |

**Pre-play state reconstruction.** The API reports state *after* each play (outs, score, `postOnFirst/Second/Third`). The state before plate appearance *n* is the post-play state of *n−1* in the same half-inning (outs, runners) or game (score), computed with window functions. The first PA of a half-inning starts empty, except in regular-season extra innings from 2020 on, where a runner starts on second. "Extra" is measured against the game's `scheduledInnings`, which also handles 2020–21 seven-inning doubleheaders. Two dbt unit tests pin this logic down.

**Point-in-time features.** Team form entering a game uses only games that finished earlier that season (window frame ending at `1 preceding`), shrunk toward .500 with 25 pseudo-games. Because every row depends only on its own game and earlier games, `fct_plate_appearances` can be built incrementally (append by load time). The one exception is back-loading a game older than games already loaded; that requires `--full-refresh`, which the model's header documents.

**Feature contract.** `ml_wp_features` has an enforced dbt contract (names, types, not-null). It is the interface between analytics engineering and ML: a breaking change fails `dbt build` instead of failing training later.

## Modeling

**Target and grain.** P(home team wins | state before the plate appearance). State: inning, half, outs, base occupancy, score differential, scheduled innings, extra-inning/automatic-runner flags, and point-in-time team form.

**Candidates.**
1. *Lookup table*: empirical home-win rate by (inning, half, outs, bases, run diff ±6), with hierarchical Beta shrinkage toward coarser cells. The classic "Tango table"; no assumptions.
2. *Logistic, time-scaled lead*: if the remaining run margin behaves like a random walk, P(win) ≈ Φ(lead / σ√t). The model uses `expected lead / √(half-innings left)` (expected lead = current lead ± run expectancy for the base-out state, learned from data), a cubic term, and team form whose weight fades as the game shortens. 7 features.
3. *Histogram gradient boosting*: raw state plus the learned features, with monotonic constraints (more home lead can never lower home WP), early-stopped on a 10% holdout of *games* (sklearn's built-in early stopping samples rows, which leaks a game's outcome across the split). Three hyperparameter settings.
4. Each boosted model with *isotonic calibration* fit on held-out games.

Learned features (the run-expectancy table) are sklearn transformers fit on the training fold only.

**Protocol.** Train 2022–24 (550k PAs), validate 2025, test 2026 (2,429 games). The validation season is split by game into a calibration half and a selection half. Selection uses validation only; the test season is evaluated once, for reporting.

**Results (test season 2026).**

| Model | Log loss (all) | Late & close | Extra innings | Brier | ECE |
|---|---|---|---|---|---|
| **HGB (champion)** | **0.4699** | **0.5720** | **0.5592** | 0.1577 | 1.0% |
| Logistic, time-scaled | 0.4713 | 0.5869 | 0.6087 | 0.1581 | 0.7% |
| Lookup table | 0.4742 | 0.5772 | 0.5623 | 0.1591 | 0.9% |
| HGB + isotonic | 0.4727 | n/a | n/a | 0.1589 | 2.5% |

Paired, game-clustered differences for the champion: −0.0043 vs. lookup (95% CI −0.0068 to −0.0016) and −0.0014 vs. logistic (−0.0030 to +0.0002, so a tie overall). Mean pregame home WP 0.520 vs. an actual 2026 home win rate of 0.529.

**Three findings worth discussing in an interview.**
- *The 7-feature logistic model won overall validation log loss.* The random-walk insight captures most of the signal, and early innings (which dominate PA counts) benefit from its smooth team-form term. It is materially worse late-and-close and in extra innings, the states where leverage and WPA live.
- *Guardrailed model selection.* Selection is now "lowest overall validation log loss among models within 2% of the best on the late-and-close and extra-inning slices." Candidly: the slice gap was first noticed on the test season, which is a form of test-set peeking. Before changing the rule, the same gap was confirmed on the validation season (late-and-close 0.573 logistic vs. 0.560 HGB; extras 0.612 vs. 0.541), so the decision is reproducible from validation data alone. The selection report is saved with each run (`selection.json`).
- *Calibration made things worse.* The boosted models are already well calibrated under log loss; an isotonic map fit on half a season adds step-function noise (+0.0027 log loss, CI excludes 0). Measured, so rejected.

**Scoring.** Analytics marts use leave-one-season-out scores: each season is scored by the champion recipe refit on the other four, so a game's outcome never leaks into its own WP curve. A full-data refit (`champion_full.joblib`) is kept for scoring new games. The registry is file-based: immutable run folders, a JSON champion pointer, and the champion *spec* (recipe) stored with the pickle so refits are reproducible.

## Leverage Index and the bullpen question

- **WPA.** Post-play WP is the next PA's pre-play WP (or the final outcome after the last play). WPA therefore telescopes: per game it sums to outcome minus pregame WP, which a singular dbt test asserts for all 12,148 games.
- **Leverage Index** (Tango): expected absolute WP swing of the next PA in a state, divided by the average swing. States are (inning ≤ 9+, half, outs, bases, run diff ±4). Sparse cells are shrunk toward their parent cell (empirical Bayes, 30 pseudo-PAs), then renormalized so the PA-weighted mean is exactly 1. Sanity checks against Tango's published table: bottom 9th, tied, empty, 0 out = 2.80 (Tango ≈ 2.4); bottom 9th, down 1, bases loaded, 2 out = 9.3 (≈ 10.9); first PA of the game = 1.03 (≈ 0.9). The 9+ bucket includes automatic-runner extra innings, which plausibly pushes late-tie values up versus pre-2020 tables.
- **Leverage alignment.** For each team-season, the Spearman rank correlation (average ranks for ties) between reliever quality and average LI on entry, among relievers with 20+ appearances. Quality is K-BB%: it stabilizes quickly and, unlike ERA or WPA, is not mechanically driven by the leverage a pitcher is used in. Yankees: 0.05 (2022, 28th of 30) → 0.37 → 0.38 → 0.59 → 0.62 (2026, 8th of 30).

## Testing strategy

| Layer | What | Where |
|---|---|---|
| Unit (pytest, 43) | API client request shapes and error handling, postponed-game rule, rate limiter, trimming allow-list, loader idempotency/upserts/checksum skips, Retrosheet parsing, simulator invariants, feature transformers, metrics and cluster bootstrap, every model family, monotonicity, split integrity, selection rule | `tests/` |
| dbt data tests (111) | Keys, relationships, accepted values/ranges, contract | `transform/models/**/_*.yml` |
| dbt unit tests (2) | Pre-play state reconstruction; automatic runner in extras | `_intermediate__models.yml` |
| Business invariants | Last-play score = line score; scores never decrease; WPA telescopes; every PA scored; mean LI = 1; Retrosheet = API W-L | `transform/tests/` |
| End to end (4) | Full pipeline on simulated data, incremental no-op, dashboard queries, headless render of every page | `tests/test_end_to_end.py` |

The simulator exists so all of the above runs offline and deterministically in CI. It writes exactly the JSON shapes the real endpoints return and Retrosheet-format logs for the same games.

## Operational notes

- **One process, one DuckDB handle.** dbt-duckdb caches its DuckDB instance for the life of the process. `pinstripe run` calls dbt and then trains in the same process, and DuckDB refuses a second connection to the same file with a different configuration. `pipeline.run_dbt` releases dbt's handle after every invocation (a guarded touch of an adapter internal, documented in code).
- **Observability.** `key=value` structured logs at every step; `raw.load_audit` records every file loaded with its checksum; `ml.model_runs` / `ml.model_metrics` / `ml.calibration_bins` record every training run in the warehouse.
- **Porting to Snowflake** (the natural production target): swap the profile to dbt-snowflake; raw JSON columns become `VARIANT`; DuckDB `payload ->> '$.a.b'` becomes `payload:a:b::string`; `arg_max`/`any_value`/`count(*) filter` have direct equivalents (`max_by`, `any_value`, `count_if`). Landing zone → external stage, loader → `COPY INTO` or Snowpipe, orchestration → ADF or Airflow calling the same `pinstripe` steps.

## Assumptions and limitations

- Regular season only (postseason has different rules, e.g. no automatic runner, and different leverage).
- A plate appearance is credited to the pitcher who finished it; a mid-PA pitching change credits the reliever. Exact attribution needs `playEvents`, which the trim drops.
- The automatic runner is applied by rule (regular season, 2020+, inning > scheduled), not read from the feed.
- WP is team-agnostic beyond in-season team form; it does not know who is batting or pitching. That is deliberate for leverage (LI should describe the situation, not the players).
- K-BB% within the same season is a noisy quality measure for relievers with 20–30 appearances; alignment values for a single team-season carry real uncertainty.
