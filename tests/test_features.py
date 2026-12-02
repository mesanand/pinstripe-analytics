import numpy as np
import pytest

from pinstripe.modeling.features import (
    RE_TARGET,
    RunExpectancyEncoder,
    WinProbabilityFeatures,
    monotonic_constraints,
)


def test_run_expectancy_learns_by_base_out_state(toy_features):
    enc = RunExpectancyEncoder(min_count=1).fit(toy_features)
    expected = toy_features[(toy_features.outs == 0) & (toy_features.base_state == 7)][RE_TARGET].mean()
    assert enc.table_[0, 7] == pytest.approx(expected)
    assert enc.table_.shape == (3, 8)


def test_run_expectancy_transform_does_not_need_the_target(toy_features):
    enc = RunExpectancyEncoder().fit(toy_features)
    out = enc.transform(toy_features.drop(columns=[RE_TARGET]))
    assert {"run_expectancy", "expected_home_diff"} <= set(out.columns)
    bottom = out[out.is_bottom == 1].iloc[0]
    top = out[out.is_bottom == 0].iloc[0]
    assert bottom.expected_home_diff == pytest.approx(bottom.home_score_diff + bottom.run_expectancy)
    assert top.expected_home_diff == pytest.approx(top.home_score_diff - top.run_expectancy)


def test_fit_requires_target():
    import pandas as pd

    with pytest.raises(ValueError):
        RunExpectancyEncoder().fit(pd.DataFrame({"outs": [0], "base_state": [0]}))


def test_time_scaled_lead_grows_as_the_game_shortens(toy_features):
    enc = RunExpectancyEncoder().fit(toy_features)
    df = enc.transform(toy_features).iloc[:2].copy()
    df["expected_home_diff"] = 1.0
    df["half_innings_left"] = [18, 1]
    out = WinProbabilityFeatures(kind="linear").fit(df).transform(df)
    assert out["time_scaled_lead"].iloc[1] == pytest.approx(1.0)
    assert out["time_scaled_lead"].iloc[0] == pytest.approx(1 / np.sqrt(18))


def test_feature_kinds_and_constraints():
    assert list(WinProbabilityFeatures(kind="tree").get_feature_names_out()) == WinProbabilityFeatures.TREE
    cst = dict(zip(WinProbabilityFeatures.TREE, monotonic_constraints(WinProbabilityFeatures.TREE), strict=True))
    assert cst["home_score_diff"] == 1 and cst["away_form_win_pct"] == -1 and cst["outs"] == 0
    with pytest.raises(ValueError):
        WinProbabilityFeatures(kind="nope").fit(None)
