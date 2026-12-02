"""Shared fixtures. Everything is generated locally; no test touches the network."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from pinstripe.config import REPO_ROOT, load_settings
from pinstripe.synthetic.simulator import simulate


def write_config(tmp_path: Path, seasons: list[int], games_per_team: int = 8, extra: dict | None = None) -> Path:
    base = yaml.safe_load((REPO_ROOT / "config" / "pipeline.synthetic.yaml").read_text())
    base["paths"] = {"landing_dir": str(tmp_path / "landing"), "artifacts_dir": str(tmp_path / "artifacts")}
    base["warehouse"] = {"path": str(tmp_path / "warehouse.duckdb")}
    base["ingest"]["seasons"] = seasons
    base["synthetic"] = {"seasons": seasons, "games_per_team": games_per_team, "seed": 11, "write_retrosheet": True}
    base["retrosheet"]["years"] = seasons
    base["modeling"]["bootstrap_iterations"] = 20
    base["modeling"]["hgb_max_iter"] = 60
    base["dbt"]["vars"]["reliever_min_appearances"] = 1
    for section, values in (extra or {}).items():
        base.setdefault(section, {}).update(values)
    path = tmp_path / "pipeline.yaml"
    path.write_text(yaml.safe_dump(base))
    return path


@pytest.fixture
def make_settings(tmp_path):
    def _make(seasons=(2024,), games_per_team=8, extra=None):
        return load_settings(write_config(tmp_path, list(seasons), games_per_team, extra), environ={})

    return _make


@pytest.fixture(scope="session")
def synthetic_landing(tmp_path_factory) -> Path:
    """One small simulated season in the landing-zone layout (shared, read-only)."""
    root = tmp_path_factory.mktemp("landing")
    simulate(root, seasons=[2024], games_per_team=6, seed=3, write_retrosheet=True)
    return root


@pytest.fixture(scope="session")
def sample_feed(synthetic_landing) -> dict:
    from pinstripe.ingest.landing import list_feed_files, read_json_gz

    return read_json_gz(list_feed_files(synthetic_landing)[0])


@pytest.fixture
def toy_features() -> pd.DataFrame:
    """A feature frame shaped like ml_features.ml_wp_features with a plausible label process."""
    rng = np.random.default_rng(0)
    rows = []
    for g in range(600):
        season = 2022 + g % 3
        strength = rng.normal(0, 0.3)
        diff = 0
        for i in range(60):
            inning = min(9, 1 + i // 7)
            is_bottom = (i // 3) % 2
            outs = i % 3
            base_state = int(rng.integers(0, 8))
            if rng.random() < 0.12:
                diff += 1 if is_bottom else -1
            rows.append({
                "play_id": f"{g}-{i:03d}", "game_pk": 10_000 + g, "season": season, "at_bat_index": i,
                "inning": inning, "is_bottom": is_bottom, "outs": outs,
                "on_1b": base_state & 1, "on_2b": (base_state >> 1) & 1, "on_3b": (base_state >> 2) & 1,
                "base_state": base_state, "home_score_diff": diff, "scheduled_innings": 9,
                "half_innings_left": max(1, 18 - (2 * (inning - 1) + is_bottom)), "is_extra_innings": 0,
                "is_ghost_runner_half": 0, "home_form_win_pct": 0.5 + strength / 10, "away_form_win_pct": 0.5,
                "form_run_diff_pg_gap": strength, "target_runs_rest_of_half": int(rng.poisson(0.5 + 0.2 * base_state.bit_count())),
                "_latent": diff + strength,
            })
    df = pd.DataFrame(rows)
    final = df.groupby("game_pk")["_latent"].transform("last")
    noise = df.groupby("game_pk")["game_pk"].transform(lambda s: rng.normal(0, 1.5))
    df["home_win"] = ((final + noise + 0.15) > 0).astype(int)
    return df.drop(columns="_latent")
