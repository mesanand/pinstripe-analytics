# Pinstripe Analytics

[![ci](https://github.com/mesanand/pinstripe-analytics/actions/workflows/ci.yml/badge.svg)](https://github.com/mesanand/pinstripe-analytics/actions/workflows/ci.yml)
[![dbt docs](https://img.shields.io/badge/dbt%20docs-lineage%20%26%20tests-FF694B)](https://mesanand.github.io/pinstripe-analytics/)

**MLB win probability, leverage, and Yankees bullpen usage, built as a production-style data pipeline.**

Pinstripe ingests every regular-season plate appearance from the public MLB Stats API (plus Retrosheet game logs for cross-checking), models it in DuckDB with dbt, trains and validates a win-probability model in scikit-learn, derives Tom Tango's Leverage Index from that model, and uses it to answer one question about the Yankees:

> **Did the Yankees hand the biggest moments to their best relievers?**

```
MLB Stats API ─┐                       ┌─ dbt pass 1 ─┐              ┌─ dbt pass 2 ──────────────┐
               ├─> landing zone ─> raw ┤  staging     ├─> sklearn ─> │ WP · WPA · Leverage Index │─> Streamlit
Retrosheet ────┘   (gz JSON)   (DuckDB)│  marts       │   train/score│ bullpen usage marts       │
                                       └─ ML features ┘   ml.*       └───────────────────────────┘
```

## Results on real data (2022–2026, run end to end)

| | |
|---|---|
| Data | **12,148 games · 917,587 plate appearances** · 5 seasons · 0 failed API calls |
| Data quality | **113 dbt checks** (111 data tests + 2 unit tests) pass, incl. exact W-L reconciliation of **120 team-seasons** across Retrosheet and the MLB API |
| Model (held-out 2026 season) | log loss **0.470** (95% game-clustered CI 0.459–0.485) · Brier **0.158** (**37% skill** over a constant home-field baseline) · AUC **0.850** · calibration error **1.0%** |
| vs. baselines | beats the empirical "Tango table" lookup by 0.0043 log loss (CI excludes 0); ties a 7-feature logistic model overall but is **2.5% better late-and-close** and **8% better in extra innings**, the states that drive leverage |
| Leverage Index | PA-weighted mean exactly 1.00; key cells line up with Tango's published tables (bottom 9th, tied, bases empty: 2.8) |
| Yankees finding | Bullpen "leverage alignment" (rank correlation of reliever K-BB% with leverage on entry) rose from **0.05 in 2022 (28th of 30)** to **0.62 in 2026 (8th of 30)**; the top three relievers took **58%** of high-leverage outings in 2026 vs. 20% in 2024 |

Full methodology and trade-offs: [ARCHITECTURE.md](ARCHITECTURE.md). Status and next steps: [HANDOFF.md](HANDOFF.md).

## Quickstart (offline, about 1 minute)

Runs the *real* pipeline on simulated games written in the exact MLB API schema. No network needed.

```bash
python -m venv .venv && source .venv/bin/activate     # Python 3.11+
make install                                           # pip install -e ".[dashboard,dev]"
make demo                                              # simulate -> load -> dbt -> train -> score -> dbt
make dashboard-demo                                    # open http://localhost:8501
```

## Full run on real MLB data

```bash
make all          # extract -> retrosheet -> load -> transform(pre) -> train -> score -> transform(post)
make dashboard
```

The first `extract` downloads ~12,000 game feeds (about 30 minutes at a polite ~6 requests/second, 1.6 GB gzipped). It is resumable: re-running skips games already in the landing zone, and `load` skips files whose checksum hasn't changed. Edit `config/pipeline.yaml` to change seasons, the focus team (`focus_team_id`), or the model grid. Any key can be overridden with an environment variable, e.g. `PINSTRIPE__INGEST__SEASONS="[2025, 2026]"`.

| Step | Command | Real-data runtime (2 vCPU) |
|---|---|---|
| Extract | `pinstripe extract` | ~31 min (first run only) |
| Retrosheet | `pinstripe retrosheet` | ~5 s |
| Load | `pinstripe load` | ~3 min full, seconds incremental |
| dbt pass 1 | `pinstripe transform --stage pre` | ~21 s (99 nodes) |
| Train | `pinstripe train` | ~4 min (8 candidates, 550k training rows) |
| Score | `pinstripe score` | ~75 s (leave-one-season-out) |
| dbt pass 2 | `pinstripe transform --stage post` | ~9 s (35 nodes) |

## Dashboard

`streamlit run dashboard/app.py` (reads the warehouse read-only):

- **Game explorer**: step chart of Yankees win probability through any game, the biggest plays by WPA, and leverage over time. Sort by biggest swing or biggest comeback.
- **Bullpen leverage**: each reliever's skill (K-BB%) against usage (leverage on entry), sized by appearances and colored by WPA; the team's league rank in leverage alignment.
- **Model card**: leaderboard (selected on validation, reported on the held-out season with CIs), reliability diagram, Leverage Index heat map.
- **Franchise history**: wins vs. Pythagorean expectation, reconciled across both sources.

Screenshots from the real-data warehouse (2026 season, champion run `20261201T214338Z-833ae4`;
regenerate with `python scripts/capture_screenshots.py --warehouse data/warehouse/pinstripe_serving.duckdb`):

| Game explorer | Bullpen leverage |
|---|---|
| ![Game explorer](docs/img/game-explorer.png) | ![Bullpen leverage](docs/img/bullpen-leverage.png) |
| **Model card** | **Franchise history** |
| ![Model card](docs/img/model-card.png) | ![Franchise history](docs/img/franchise-history.png) |

### Deploying the dashboard

The full warehouse is hundreds of MB; the dashboard needs a few. `pinstripe export-serving` writes
`data/warehouse/pinstripe_serving.duckdb` with only the tables the dashboard reads (play-level data
for the focus team's games only). Point the app at it with `PINSTRIPE_DUCKDB_PATH`, which may be a
local path or an `https://` URL (downloaded once per process).

On Streamlit Community Cloud: entry point `dashboard/app.py` (dependencies in `dashboard/requirements.txt`),
and set `PINSTRIPE_DUCKDB_PATH` in the app's secrets to the `serving-latest` release asset URL that the
nightly workflow publishes.

## Nightly refresh

`.github/workflows/nightly.yml` runs daily during the season: `extract` (current season, skips landed games)
-> `load` (checksum-incremental) -> dbt pass 1 (incremental fact) -> `dbt source freshness` ->
`score --new-only` (champion model, appends only unscored plate appearances) -> dbt pass 2 -> `export-serving`.
Landing zone, warehouse and model registry persist in the Actions cache; the first run backfills and trains.
Set the repository variable `PUBLISH_SERVING=true` to publish the serving file for the hosted dashboard.
Run it by hand with `retrain` checked to retrain and re-score every season.

## Testing

```bash
make test        # 43 fast unit tests (no network, ~10 s)
make test-all    # + 6 end-to-end tests: full pipeline on simulated data and a headless render of every dashboard page
make lint        # ruff
```

dbt tests run inside `dbt build`: generic tests (unique, not_null, relationships, accepted values/ranges), an enforced model contract on the ML feature table, two dbt unit tests for the trickiest SQL (pre-play state reconstruction, extra-inning automatic runner), and singular tests for business invariants: final play score equals line score, WPA sums to outcome minus pregame WP for every game, mean Leverage Index is 1, and cross-source W-L reconciliation. CI (`.github/workflows/ci.yml`) runs lint, unit tests, and the whole pipeline on simulated data, then publishes the dbt docs site to GitHub Pages.

## Project layout

```
config/                 pipeline.yaml (real data), pipeline.synthetic.yaml (offline/CI)
src/pinstripe/
  ingest/               MLB Stats API client, landing zone, trimming, loaders, Retrosheet
  synthetic/            simulator that writes MLB-schema landing files
  modeling/             features, candidate models, evaluation, train, score, registry
  pipeline.py, cli.py   orchestration + `pinstripe` command
  serving.py            slim read-only export for the deployed dashboard
transform/              dbt project: staging -> intermediate -> marts (core, history, ml, analytics)
dashboard/              Streamlit app + its queries
tests/                  pytest suite
```

## Data sources and terms

- **MLB Stats API** (`statsapi.mlb.com`): public and unauthenticated, but content is © MLB Advanced Media, L.P., and use is subject to the terms at http://gdx.mlb.com/components/copyright.txt. This project is for personal, non-commercial analysis. Downloaded data is not committed to the repository.
- **Retrosheet**: The information used here was obtained free of charge from and is copyrighted by Retrosheet. Interested parties may contact Retrosheet at "www.retrosheet.org".
- **Simulated data** (`make demo`, CI) is generated by `pinstripe.synthetic` and is clearly labeled; it is not MLB data.
