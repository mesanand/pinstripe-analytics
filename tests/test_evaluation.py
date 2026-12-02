import numpy as np
import pytest

from pinstripe.modeling.evaluation import (
    cluster_bootstrap_mean,
    evaluate_predictions,
    expected_calibration_error,
    log_loss_per_row,
    paired_log_loss_difference,
)


def test_log_loss_known_values():
    assert log_loss_per_row(np.array([1.0]), np.array([0.5]))[0] == pytest.approx(np.log(2))
    assert log_loss_per_row(np.array([0.0]), np.array([0.0]))[0] < 1e-9  # clipping avoids log(0)


def test_ece_is_small_for_calibrated_and_large_for_overconfident():
    rng = np.random.default_rng(1)
    p = rng.uniform(0, 1, 200_000)
    y = (rng.uniform(0, 1, p.size) < p).astype(float)
    assert expected_calibration_error(y, p) < 0.01
    overconfident = np.clip((p - 0.5) * 2 + 0.5, 0, 1)
    assert expected_calibration_error(y, overconfident) > 0.1


def test_cluster_bootstrap_is_wider_than_a_naive_row_bootstrap_when_rows_are_correlated():
    rng = np.random.default_rng(2)
    groups = np.repeat(np.arange(300), 80)          # 300 games x 80 PAs that share an outcome
    per_game = rng.normal(0, 1, 300)
    values = per_game[groups] + rng.normal(0, 0.1, groups.size)
    _, lo_c, hi_c = cluster_bootstrap_mean(values, groups, n_iter=300, seed=0)
    _, lo_r, hi_r = cluster_bootstrap_mean(values, np.arange(values.size), n_iter=300, seed=0)
    assert (hi_c - lo_c) > 4 * (hi_r - lo_r)


def test_evaluate_predictions_and_paired_difference():
    rng = np.random.default_rng(3)
    groups = np.repeat(np.arange(200), 20)
    p_true = rng.uniform(0.05, 0.95, 200)[groups]
    y = (rng.uniform(size=groups.size) < p_true).astype(float)
    good = evaluate_predictions(y, p_true, groups, n_boot=50)
    bad = evaluate_predictions(y, np.full_like(p_true, 0.5), groups, n_boot=50)
    assert good["log_loss"][0] < bad["log_loss"][0]
    assert good["log_loss"][1] <= good["log_loss"][0] <= good["log_loss"][2]
    assert good["n_games"][0] == 200
    diff, lo, hi = paired_log_loss_difference(y, p_true, np.full_like(p_true, 0.5), groups, n_boot=50)
    assert diff < 0 and hi < 0
