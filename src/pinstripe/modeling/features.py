"""Feature engineering for the win-probability models.

Raw, row-local features come from the contract-enforced dbt model
``ml_features.ml_wp_features``. This module adds the features that must be
*learned* from data, as scikit-learn transformers, so they are fit on the
training fold only:

* ``RunExpectancyEncoder`` learns the classic RE24 table (expected runs for
  the rest of the half-inning by outs x base state) and turns the current
  score into an *expected* score at the end of the half-inning.
* ``WinProbabilityFeatures`` derives the time-scaled lead used by the
  logistic model. If the remaining scoring margin behaves like a random walk,
  P(home win) ~ Phi(lead / (sigma * sqrt(time left))). That makes
  ``lead / sqrt(half_innings_left)`` the single most informative transform,
  and lets a *linear* model capture most of the structure.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.base import BaseEstimator, TransformerMixin

ID_COLUMNS = ["play_id", "game_pk", "season", "at_bat_index"]
LABEL = "home_win"
RE_TARGET = "target_runs_rest_of_half"

STATE_COLUMNS = [
    "inning", "is_bottom", "outs", "on_1b", "on_2b", "on_3b", "base_state",
    "home_score_diff", "scheduled_innings", "half_innings_left", "is_extra_innings",
    "is_ghost_runner_half",
]
FORM_COLUMNS = ["home_form_win_pct", "away_form_win_pct", "form_run_diff_pg_gap"]
RAW_FEATURES = STATE_COLUMNS + FORM_COLUMNS

FEATURE_QUERY = f"""
select {", ".join(ID_COLUMNS + RAW_FEATURES + [RE_TARGET, LABEL])}
from ml_features.ml_wp_features
order by game_pk, at_bat_index
"""


def load_features(con) -> pd.DataFrame:
    df = con.execute(FEATURE_QUERY).df()
    if df.empty:
        raise RuntimeError("ml_features.ml_wp_features is empty - run `pinstripe transform --stage pre` first")
    return df


class RunExpectancyEncoder(BaseEstimator, TransformerMixin):
    """Learn mean runs-rest-of-half by (outs, base_state); add expected end-of-half lead.

    ``fit`` needs the ``target_runs_rest_of_half`` column; ``transform`` never
    reads it, so the encoder is safe to apply to new games.
    """

    def __init__(self, min_count: int = 50) -> None:
        self.min_count = min_count

    def fit(self, X: pd.DataFrame, y=None):
        if RE_TARGET not in X:
            raise ValueError(f"RunExpectancyEncoder.fit needs column {RE_TARGET!r}")
        grouped = X.groupby(["outs", "base_state"])[RE_TARGET].agg(["mean", "count"])
        self.global_mean_ = float(X[RE_TARGET].mean())
        table = np.full((3, 8), self.global_mean_)
        for (outs, base), row in grouped.iterrows():
            if row["count"] >= self.min_count:
                table[int(outs), int(base)] = row["mean"]
        self.table_ = table
        return self

    def transform(self, X: pd.DataFrame) -> pd.DataFrame:
        out = X.copy()
        outs = out["outs"].to_numpy(dtype=int).clip(0, 2)
        base = out["base_state"].to_numpy(dtype=int).clip(0, 7)
        re = self.table_[outs, base]
        sign = np.where(out["is_bottom"].to_numpy() == 1, 1.0, -1.0)  # runs help the home team in the bottom half
        out["run_expectancy"] = re
        out["expected_home_diff"] = out["home_score_diff"].to_numpy(dtype=float) + sign * re
        return out


class WinProbabilityFeatures(BaseEstimator, TransformerMixin):
    """Select/derive the final model matrix.

    ``kind="linear"`` produces a compact, interpretable design for logistic
    regression; ``kind="tree"`` passes the raw state plus learned features to
    gradient boosting, which finds interactions on its own.
    """

    LINEAR = [
        "time_scaled_lead", "time_scaled_lead_cubed", "expected_home_diff_clipped",
        "is_bottom", "is_extra_innings", "form_gap_time_weighted", "home_edge_time_weighted",
    ]
    TREE = [
        "inning", "is_bottom", "outs", "on_1b", "on_2b", "on_3b", "home_score_diff",
        "half_innings_left", "is_extra_innings", "is_ghost_runner_half",
        "run_expectancy", "expected_home_diff", "time_scaled_lead",
        "home_form_win_pct", "away_form_win_pct", "form_run_diff_pg_gap",
    ]

    def __init__(self, kind: str = "tree") -> None:
        self.kind = kind

    def fit(self, X: pd.DataFrame, y=None):
        if self.kind not in ("linear", "tree"):
            raise ValueError(f"unknown kind {self.kind!r}")
        self.is_fitted_ = True  # stateless, but sklearn's check_is_fitted needs a trailing-underscore attribute
        return self

    def get_feature_names_out(self, input_features=None):
        return np.array(self.LINEAR if self.kind == "linear" else self.TREE)

    def transform(self, X: pd.DataFrame) -> pd.DataFrame:
        out = X.copy()
        time_left = out["half_innings_left"].to_numpy(dtype=float).clip(min=1.0)
        out["time_scaled_lead"] = out["expected_home_diff"] / np.sqrt(time_left)
        out["time_scaled_lead_cubed"] = np.clip(out["time_scaled_lead"], -4, 4) ** 3
        out["expected_home_diff_clipped"] = out["expected_home_diff"].clip(-8, 8)
        # Pre-game team quality matters most early in the game and fades to zero.
        weight = np.sqrt(time_left / 18.0)
        out["form_gap_time_weighted"] = (
            (out["home_form_win_pct"] - out["away_form_win_pct"]).fillna(0.0) * weight
        )
        out["home_edge_time_weighted"] = weight
        cols = self.LINEAR if self.kind == "linear" else self.TREE
        return out[cols].astype(float)


def monotonic_constraints(columns: list[str]) -> list[int]:
    """+1 where more of the feature can only help the home team, else 0 (unconstrained)."""
    increasing = {"home_score_diff", "expected_home_diff", "time_scaled_lead", "home_form_win_pct", "form_run_diff_pg_gap"}
    decreasing = {"away_form_win_pct"}
    return [1 if c in increasing else (-1 if c in decreasing else 0) for c in columns]
