"""Evaluation metrics for probabilistic predictions.

Win probability is a *probability* product - fans and front offices read
"72%" literally - so the primary metric is log loss (a proper scoring rule),
with Brier score and expected calibration error (ECE) alongside. AUC is
reported but secondary: it ignores calibration entirely.

Plate appearances within a game share one label, so they are not independent
draws. Confidence intervals therefore come from a *cluster* bootstrap that
resamples whole games; a naive row bootstrap would make intervals several
times too narrow.
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

EPS = 1e-12


def log_loss_per_row(y: np.ndarray, p: np.ndarray) -> np.ndarray:
    p = np.clip(p, EPS, 1 - EPS)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def brier_per_row(y: np.ndarray, p: np.ndarray) -> np.ndarray:
    return (p - y) ** 2


def expected_calibration_error(y: np.ndarray, p: np.ndarray, n_bins: int = 20) -> float:
    table = reliability_table(y, p, n_bins)
    weights = table["n"] / table["n"].sum()
    return float((weights * (table["mean_pred"] - table["frac_pos"]).abs()).sum())


def reliability_table(y: np.ndarray, p: np.ndarray, n_bins: int = 20) -> pd.DataFrame:
    bins = np.minimum((p * n_bins).astype(int), n_bins - 1)
    df = pd.DataFrame({"bin": bins, "p": p, "y": y})
    out = df.groupby("bin").agg(mean_pred=("p", "mean"), frac_pos=("y", "mean"), n=("y", "size")).reset_index()
    return out


def _group_index(groups: np.ndarray) -> tuple[np.ndarray, int]:
    _, inverse = np.unique(groups, return_inverse=True)
    return inverse, int(inverse.max()) + 1


def cluster_bootstrap_mean(
    per_row: np.ndarray, groups: np.ndarray, n_iter: int = 300, seed: int = 0, alpha: float = 0.05
) -> tuple[float, float, float]:
    """Point estimate and percentile CI of a row-mean metric, resampling whole groups."""
    inverse, n_groups = _group_index(groups)
    sums = np.bincount(inverse, weights=per_row, minlength=n_groups)
    counts = np.bincount(inverse, minlength=n_groups).astype(float)
    rng = np.random.default_rng(seed)
    draws = np.empty(n_iter)
    for i in range(n_iter):
        idx = rng.integers(0, n_groups, size=n_groups)
        draws[i] = sums[idx].sum() / counts[idx].sum()
    point = float(per_row.mean())
    lo, hi = np.quantile(draws, [alpha / 2, 1 - alpha / 2])
    return point, float(lo), float(hi)


def evaluate_predictions(
    y: np.ndarray,
    p: np.ndarray,
    groups: np.ndarray,
    n_boot: int = 300,
    seed: int = 0,
) -> dict[str, tuple[float, float | None, float | None]]:
    """All headline metrics for one model on one dataset. Values are (point, ci_low, ci_high)."""
    y = np.asarray(y, dtype=float)
    p = np.asarray(p, dtype=float)
    out: dict[str, tuple[float, float | None, float | None]] = {
        "log_loss": cluster_bootstrap_mean(log_loss_per_row(y, p), groups, n_boot, seed),
        "brier": cluster_bootstrap_mean(brier_per_row(y, p), groups, n_boot, seed),
        "ece": (expected_calibration_error(y, p), None, None),
        "n_rows": (float(len(y)), None, None),
        "n_games": (float(len(np.unique(groups))), None, None),
    }
    if 0 < y.mean() < 1:
        out["auc"] = (float(roc_auc_score(y, p)), None, None)
    return out


def paired_log_loss_difference(
    y: np.ndarray, p_a: np.ndarray, p_b: np.ndarray, groups: np.ndarray, n_boot: int = 300, seed: int = 0
) -> tuple[float, float, float]:
    """Mean log-loss of A minus B with a game-clustered CI. Negative = A is better."""
    diff = log_loss_per_row(y, p_a) - log_loss_per_row(y, p_b)
    return cluster_bootstrap_mean(diff, groups, n_boot, seed)


SLICES: dict[str, Callable[[pd.DataFrame], pd.Series]] = {
    "all": lambda d: pd.Series(True, index=d.index),
    "innings_1_3": lambda d: d["inning"] <= 3,
    "innings_4_6": lambda d: d["inning"].between(4, 6),
    "late_and_close": lambda d: (d["inning"] >= 7) & (d["home_score_diff"].abs() <= 1),
    "extra_innings": lambda d: d["is_extra_innings"] == 1,
}
