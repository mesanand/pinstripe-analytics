import numpy as np
import pytest

from pinstripe.modeling.evaluation import log_loss_per_row
from pinstripe.modeling.models import (
    LookupTableModel,
    candidate_specs,
    fit_model,
    game_hash_fraction,
)
from pinstripe.modeling.train import make_splits


def test_game_hash_is_deterministic_and_uniformish(toy_features):
    a = game_hash_fraction(toy_features["game_pk"])
    b = game_hash_fraction(toy_features["game_pk"])
    assert np.array_equal(a, b)
    per_game = game_hash_fraction(toy_features["game_pk"].drop_duplicates())
    assert 0.35 < per_game.mean() < 0.65


def test_lookup_table_falls_back_to_coarser_cells(toy_features):
    m = LookupTableModel(prior_strength=10).fit(toy_features, toy_features["home_win"])
    p = m.predict_proba(toy_features)[:, 1]
    assert ((p > 0) & (p < 1)).all()
    unseen = toy_features.iloc[:1].copy()
    unseen["home_score_diff"] = 40  # clipped into the +6 bucket
    assert 0 < m.predict_proba(unseen)[0, 1] < 1


@pytest.mark.parametrize("family", ["lookup", "logistic", "hgb"])
def test_every_family_beats_a_coin_flip_out_of_sample(toy_features, family):
    spec = next(s for s in candidate_specs([{"learning_rate": 0.1, "max_leaf_nodes": 15, "min_samples_leaf": 50}], 80)
                if s["family"] == family and not s["calibrate"])
    train = toy_features[toy_features.season < 2024]
    test = toy_features[toy_features.season == 2024]
    model = fit_model(spec, train, random_state=0)
    p = model.predict(test)
    assert log_loss_per_row(test.home_win.to_numpy(), p).mean() < np.log(2)


def test_hgb_is_monotone_in_the_lead(toy_features):
    spec = {"name": "h", "family": "hgb", "params": {"max_iter": 60, "min_samples_leaf": 50}, "calibrate": False}
    model = fit_model(spec, toy_features, random_state=0)
    row = toy_features.iloc[[100]].copy()
    probs = []
    for diff in range(-4, 5):
        row["home_score_diff"] = diff
        probs.append(model.predict(row)[0])
    assert all(b >= a - 1e-12 for a, b in zip(probs, probs[1:], strict=False))
    assert model.info["best_iteration"] >= 1


def test_isotonic_variant_uses_held_out_games_when_no_calibration_frame(toy_features):
    spec = {"name": "h_iso", "family": "hgb", "params": {"max_iter": 40, "min_samples_leaf": 50}, "calibrate": True}
    model = fit_model(spec, toy_features, random_state=0)
    assert model.calibrator is not None


def test_temporal_split_keeps_seasons_and_games_apart(toy_features):
    splits, meta = make_splits(toy_features, min_seasons=3, calib_frac=0.5)
    assert meta["strategy"] == "temporal_by_season"
    assert set(splits["train"].season) == {2022} and set(splits["test"].season) == {2024}
    assert set(splits["valid_calib"].game_pk).isdisjoint(splits["valid_select"].game_pk)


def test_grouped_split_fallback_never_splits_a_game(toy_features):
    splits, meta = make_splits(toy_features, min_seasons=10, calib_frac=0.5)
    assert meta["strategy"].startswith("grouped")
    seen = [set(df.game_pk) for df in splits.values()]
    for i in range(len(seen)):
        for j in range(i + 1, len(seen)):
            assert seen[i].isdisjoint(seen[j])


def test_champion_selection_respects_slice_guardrails():
    from pinstripe.modeling.train import select_champion

    valid = {
        # wins overall, but is far worse late and close -> must be excluded
        "linear": {"all": 0.4656, "late_and_close": 0.5732, "extra_innings": 0.6120},
        "boosted": {"all": 0.4660, "late_and_close": 0.5597, "extra_innings": 0.5407},
        "lookup": {"all": 0.4671, "late_and_close": 0.5534, "extra_innings": 0.5515},
    }
    champ, report = select_champion(valid, ["late_and_close", "extra_innings"], tolerance=0.02)
    assert champ == "boosted"
    assert "linear" in report["late_and_close"]["failing"]
    assert not report["fallback_used"]
    # with no guardrails it is plain lowest overall log loss
    assert select_champion(valid, [], tolerance=0.02)[0] == "linear"
    # if every candidate fails some guardrail, fall back to overall log loss
    champ, report = select_champion(valid, ["late_and_close", "extra_innings"], tolerance=0.0)
    assert report["fallback_used"] and champ == "linear"
