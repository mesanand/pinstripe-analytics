"""A deliberately small, file-based model registry.

    artifacts/models/runs/<run_id>/
        champion.joblib          champion fit on the training split (what was evaluated)
        champion_full.joblib     champion refit on every season (for scoring new games)
        champion_spec.json       the recipe: family + hyper-parameters + calibration flag
        metrics.json             every candidate x split x slice x metric, with CIs
        model_comparison.csv     human-readable leaderboard
        reliability.csv          calibration bins per model
    artifacts/models/champion.json   pointer to the current champion run

MLflow would add a UI and a server to run; for a single-user batch pipeline a
JSON pointer plus immutable run folders gives the same guarantees
(reproducible, auditable, roll-back = repoint) with nothing to operate.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import joblib


def runs_dir(artifacts_dir: Path) -> Path:
    return artifacts_dir / "models" / "runs"


def run_dir(artifacts_dir: Path, run_id: str) -> Path:
    path = runs_dir(artifacts_dir) / run_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")


def save_model(path: Path, model: Any) -> None:
    joblib.dump(model, path, compress=3)


def load_model(path: Path) -> Any:
    return joblib.load(path)


def promote(artifacts_dir: Path, run_id: str, model_name: str, spec: dict[str, Any]) -> Path:
    pointer = artifacts_dir / "models" / "champion.json"
    pointer.parent.mkdir(parents=True, exist_ok=True)
    save_json(pointer, {"run_id": run_id, "model_name": model_name, "spec": spec})
    return pointer


def current_champion(artifacts_dir: Path) -> dict[str, Any]:
    pointer = artifacts_dir / "models" / "champion.json"
    if not pointer.exists():
        raise FileNotFoundError(f"no champion registered at {pointer}; run `pinstripe train` first")
    return json.loads(pointer.read_text(encoding="utf-8"))
