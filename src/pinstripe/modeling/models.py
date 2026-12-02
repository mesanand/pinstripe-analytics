"""Candidate win-probability models behind one small interface.

Every candidate is described by a JSON-serializable *spec*
(``{"name", "family", "params", "calibrate"}``) and fit with ``fit_model``.
Specs (not pickles) are what the registry stores as the champion's recipe,
which is what makes leave-one-season-out refits and full-data refits
reproducible.

Families
--------
``lookup``    Empirical WP table over (inning, half, outs, bases, run diff), with
              hierarchical Beta smoothing. The "Tango table" every WP model is
              compared against; zero modeling assumptions.
``logistic``  Logistic regression on a handful of engineered features
              (time-scaled lead, expected end-of-half run differential, team form).
              Interpretable and hard to overfit.
``hgb``       Histogram gradient boosting with monotonic constraints (more
              lead can never lower home WP), early-stopped on a game-grouped
              holdout. Optionally isotonic-calibrated on held-out games.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import log_loss
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from pinstripe.modeling.features import (
    LABEL,
    RunExpectancyEncoder,
    WinProbabilityFeatures,
    monotonic_constraints,
)

EPS = 1e-4


def game_hash_fraction(game_pk: pd.Series, salt: str = "") -> np.ndarray:
    """Deterministic pseudo-random number in [0, 1) per game (stable across runs and machines)."""
    return np.array(
        [int(hashlib.md5(f"{salt}{int(g)}".encode()).hexdigest()[:8], 16) / 0xFFFFFFFF for g in game_pk],
        dtype=float,
    )


# --------------------------------------------------------------------------- lookup
class LookupTableModel:
    """Empirical WP by game state with hierarchical shrinkage.

    Level 2 cell: (inning<=9 bucket, half, outs, base_state, diff clipped to +/-6)
    Level 1 cell: (inning bucket, half, diff)  -- prior for level 2
    Level 0     : global home win rate         -- prior for level 1
    """

    def __init__(self, prior_strength: float = 20.0, diff_cap: int = 6) -> None:
        self.prior_strength = prior_strength
        self.diff_cap = diff_cap

    def _keys(self, X: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
        inning = X["inning"].clip(upper=10).astype(int).astype(str)  # 10 = any extra inning
        half = X["is_bottom"].astype(int).astype(str)
        diff = X["home_score_diff"].clip(-self.diff_cap, self.diff_cap).astype(int).astype(str)
        lvl1 = inning + "|" + half + "|" + diff
        lvl2 = lvl1 + "|" + X["outs"].astype(int).astype(str) + "|" + X["base_state"].astype(int).astype(str)
        return lvl1, lvl2

    def fit(self, X: pd.DataFrame, y: np.ndarray):
        y = np.asarray(y, dtype=float)
        self.global_ = float(y.mean())
        lvl1, lvl2 = self._keys(X)
        k = self.prior_strength
        s1 = pd.DataFrame({"k": lvl1, "y": y}).groupby("k")["y"].agg(["sum", "count"])
        self.lvl1_ = ((s1["sum"] + k * self.global_) / (s1["count"] + k)).to_dict()
        s2 = pd.DataFrame({"k": lvl2, "k1": lvl1, "y": y}).groupby(["k", "k1"])["y"].agg(["sum", "count"]).reset_index()
        prior = s2["k1"].map(self.lvl1_)
        s2["p"] = (s2["sum"] + k * prior) / (s2["count"] + k)
        self.lvl2_ = dict(zip(s2["k"], s2["p"], strict=True))
        return self

    def predict_proba(self, X: pd.DataFrame) -> np.ndarray:
        lvl1, lvl2 = self._keys(X)
        p1 = lvl1.map(self.lvl1_).fillna(self.global_)
        p = lvl2.map(self.lvl2_).fillna(p1).to_numpy(dtype=float)
        p = np.clip(p, EPS, 1 - EPS)
        return np.column_stack([1 - p, p])


# --------------------------------------------------------------------------- wrapper
@dataclass
class WPModel:
    spec: dict[str, Any]
    estimator: Any
    calibrator: IsotonicRegression | None = None
    info: dict[str, Any] = field(default_factory=dict)

    def predict(self, df: pd.DataFrame) -> np.ndarray:
        p = self.estimator.predict_proba(df)[:, 1]
        if self.calibrator is not None:
            p = self.calibrator.predict(p)
        return np.clip(p, EPS, 1 - EPS)


def _build_pipeline(spec: dict[str, Any], random_state: int) -> Any:
    family, params = spec["family"], dict(spec.get("params", {}))
    if family == "lookup":
        return LookupTableModel(**params)
    if family == "logistic":
        return Pipeline([
            ("run_expectancy", RunExpectancyEncoder()),
            ("features", WinProbabilityFeatures(kind="linear")),
            ("scale", StandardScaler()),
            ("clf", LogisticRegression(C=params.get("C", 1.0), max_iter=2000)),
        ])
    if family == "hgb":
        cols = list(WinProbabilityFeatures.TREE)
        return Pipeline([
            ("run_expectancy", RunExpectancyEncoder()),
            ("features", WinProbabilityFeatures(kind="tree")),
            ("clf", HistGradientBoostingClassifier(
                loss="log_loss",
                learning_rate=params.get("learning_rate", 0.05),
                max_leaf_nodes=params.get("max_leaf_nodes", 31),
                min_samples_leaf=params.get("min_samples_leaf", 200),
                l2_regularization=params.get("l2_regularization", 1.0),
                max_iter=params.get("max_iter", 500),
                monotonic_cst=monotonic_constraints(cols),
                early_stopping=False,
                random_state=random_state,
            )),
        ])
    raise ValueError(f"unknown model family {family!r}")


def _hgb_best_iteration(spec: dict[str, Any], train: pd.DataFrame, random_state: int) -> tuple[int, list[float]]:
    """Early stopping on a game-grouped holdout (10% of training games).

    sklearn's built-in early stopping samples *rows*, which puts plate
    appearances from the same game on both sides and stops too late.
    """
    holdout = game_hash_fraction(train["game_pk"], salt="es") < 0.10
    fit_df, val_df = train.loc[~holdout], train.loc[holdout]
    pipe = _build_pipeline(spec, random_state)
    pipe.fit(fit_df, fit_df[LABEL].to_numpy())
    Xv = pipe[:-1].transform(val_df)
    yv = val_df[LABEL].to_numpy()
    losses = [log_loss(yv, np.clip(p[:, 1], EPS, 1 - EPS), labels=[0, 1]) for p in pipe[-1].staged_predict_proba(Xv)]
    return int(np.argmin(losses)) + 1, losses


def fit_model(
    spec: dict[str, Any],
    train: pd.DataFrame,
    calib: pd.DataFrame | None = None,
    random_state: int = 0,
) -> WPModel:
    """Fit a candidate from its spec.

    If ``spec["calibrate"]`` is true, an isotonic map is fit on ``calib``; when no
    calibration frame is supplied, 15% of the training games are held out for it.
    """
    spec = dict(spec)
    info: dict[str, Any] = {}
    if spec.get("calibrate") and calib is None:
        held = game_hash_fraction(train["game_pk"], salt="calib") < 0.15
        train, calib = train.loc[~held], train.loc[held]

    if spec["family"] == "hgb":
        best_iter, losses = _hgb_best_iteration(spec, train, random_state)
        spec = {**spec, "params": {**spec.get("params", {}), "max_iter": best_iter}}
        info["best_iteration"] = best_iter
        info["early_stopping_curve"] = [round(x, 6) for x in losses[:: max(1, len(losses) // 50)]]

    est = _build_pipeline(spec, random_state)
    est.fit(train, train[LABEL].to_numpy())
    model = WPModel(spec=spec, estimator=est, info=info)
    if spec.get("calibrate"):
        model = with_isotonic(model, calib, spec)
    return model


def with_isotonic(base: WPModel, calib: pd.DataFrame, spec: dict[str, Any] | None = None) -> WPModel:
    """Return a copy of ``base`` with an isotonic map fit on ``calib`` (held-out games)."""
    raw = base.estimator.predict_proba(calib)[:, 1]
    iso = IsotonicRegression(y_min=EPS, y_max=1 - EPS, out_of_bounds="clip", increasing=True)
    iso.fit(raw, calib[LABEL].to_numpy())
    new_spec = dict(spec or base.spec)
    new_spec["calibrate"] = True
    if "params" in base.spec:  # keep the early-stopped iteration count of the base fit
        new_spec["params"] = dict(base.spec["params"])
    return WPModel(spec=new_spec, estimator=base.estimator, calibrator=iso, info=dict(base.info))


def candidate_specs(hgb_grid: list[dict[str, Any]], hgb_max_iter: int) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = [
        {"name": "lookup_table", "family": "lookup", "params": {"prior_strength": 20.0}, "calibrate": False},
        {"name": "logistic_time_scaled", "family": "logistic", "params": {"C": 1.0}, "calibrate": False},
    ]
    for i, params in enumerate(hgb_grid):
        p = {**params, "max_iter": hgb_max_iter}
        specs.append({"name": f"hgb_g{i}", "family": "hgb", "params": p, "calibrate": False})
        specs.append({"name": f"hgb_g{i}_isotonic", "family": "hgb", "params": p, "calibrate": True})
    return specs
