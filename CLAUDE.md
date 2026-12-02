# CLAUDE.md: working notes for AI coding sessions on this repo

Read this before making changes. Read HANDOFF.md for what's done and what's next.

## What this is
MLB win-probability, leverage, and Yankees bullpen-usage analytics.
`MLB Stats API + Retrosheet -> landing zone (gz JSON) -> DuckDB raw -> dbt -> sklearn -> ml.* -> dbt -> Streamlit`.

## Commands
- `make install`: editable install with dashboard + dev extras
- `make demo`: full pipeline on simulated data, no network (use this to verify any change)
- `make test` (fast) / `make test-all` (adds end-to-end, about 1 min)
- `make lint`: ruff
- `make all`: real data (first run downloads ~12k games at ~6/s; resumable, skips files already landed)
- `pinstripe transform --stage pre|post|all [--full-refresh]`

## Invariants (don't break these)
1. **Two dbt passes.** Everything downstream of `ml.*` sources is tagged `post_model`
   (folder config in `transform/dbt_project.yml`, or `{{ config(tags=['post_model']) }}` in singular tests).
   A new model that reads `stg_ml__*` or anything in `marts/analytics` must carry that tag.
2. **Schema ownership.** Python owns `raw` and `ml` (DDL in `src/pinstripe/warehouse.py`); dbt owns
   everything else. Never create dbt models in `raw`/`ml`, and never write dbt-owned schemas from Python.
3. **`ml_wp_features` has an enforced contract.** Changing a column means updating
   `transform/models/marts/ml/_ml__models.yml` and `src/pinstripe/modeling/features.py` together.
4. **No leakage.** Learned features are fit inside sklearn pipelines on the training fold only.
   Team form uses prior games only. The champion is selected on validation, never on test.
5. **The API reports post-play state.** Pre-play state is reconstructed in `int_plays__game_state`.
   Filter completed games with `codedGameState = 'F'`, never `abstractGameState` (postponed games say "Final").
6. **DuckDB JSON.** Keep JSON documents small per row (game-level doc + one row per play). Many
   `->>` extractions from one large document blow memory (DuckDB parses per expression, per 2,048-row vector).
7. **dbt-duckdb holds its DuckDB handle in-process.** `pipeline.run_dbt` releases it after each call;
   keep that, or in-process `pinstripe run` and the e2e tests fail with "different configuration".

## Conventions
- dbt: `stg_<source>__<entity>`, `int_<entity>__<verb/desc>`, `fct_`/`dim_`/`mart_` in marts. Generic tests
  use the dbt 1.11 `arguments:` syntax. Custom generic tests live in `transform/macros/tests/` (no dbt packages,
  so `dbt build` needs no network).
- Python: ruff (line length 110), type hints, `key=value` log lines via `pinstripe.logging_utils.kv`.
- Tests never hit the network. Use the simulator (`pinstripe.synthetic.simulator`) for fixtures.

## Git
- Include the human author on commits (the repo owner's preference is to be listed as an author;
  ask at session start whether to also add Claude as co-author). Never make Claude-only commits.
