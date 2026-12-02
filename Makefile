# Pinstripe Analytics - common tasks. Run `make help` for the list.
PYTHON ?= python
SYN := PINSTRIPE_CONFIG=config/pipeline.synthetic.yaml

.PHONY: help install demo all extract retrosheet load transform train score score-new export-serving dashboard dashboard-demo test test-all lint docs clean clean-synthetic

help:  ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

install:  ## Install the package with dashboard + dev extras (editable)
	$(PYTHON) -m pip install -e ".[dashboard,dev]"

demo: clean-synthetic  ## Full pipeline on simulated data (no network, ~1-2 min)
	$(SYN) pinstripe run --synthetic

dashboard-demo:  ## Dashboard on the simulated warehouse
	$(SYN) streamlit run dashboard/app.py

all:  ## Full pipeline on real MLB data (first run downloads ~12k games; resumable)
	pinstripe extract
	pinstripe retrosheet
	pinstripe load
	pinstripe transform --stage pre
	pinstripe train
	pinstripe score
	pinstripe transform --stage post

extract:  ## MLB Stats API -> landing zone (skips games already downloaded)
	pinstripe extract

retrosheet:  ## Retrosheet game logs -> landing zone
	pinstripe retrosheet

load:  ## Landing zone -> DuckDB raw schema
	pinstripe load

transform:  ## dbt build, both passes
	pinstripe transform --stage all

train:  ## Train + evaluate models, register champion
	pinstripe train

score:  ## Score all plate appearances (leave-one-season-out)
	pinstripe score

score-new:  ## Score only unscored plate appearances with the champion (incremental)
	pinstripe score --new-only

export-serving:  ## Slim DuckDB with only what the dashboard reads (for deployment)
	pinstripe export-serving

dashboard:  ## Dashboard on the real-data warehouse
	streamlit run dashboard/app.py

test:  ## Fast unit tests
	$(PYTHON) -m pytest

test-all:  ## Unit + end-to-end tests
	$(PYTHON) -m pytest -m "slow or not slow"

lint:  ## Ruff lint
	ruff check src tests dashboard scripts

docs:  ## dbt docs site for the real-data warehouse (serve with: dbt docs serve --project-dir transform)
	PINSTRIPE_DUCKDB_PATH=$(CURDIR)/data/warehouse/pinstripe.duckdb dbt docs generate --project-dir transform --profiles-dir transform

clean-synthetic:  ## Remove simulated data and its warehouse
	rm -rf data/synthetic

clean:  ## Remove build artifacts (keeps downloaded landing data)
	rm -rf transform/target transform/logs transform/dbt_packages .pytest_cache .ruff_cache
