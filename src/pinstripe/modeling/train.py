"""Train, compare and select a win-probability model.

Protocol (the part that keeps the reported numbers honest):

1. **Temporal split by season.** Train on all but the last two seasons,
   validate on the second-to-last, test on the last. Whole seasons keep every
   game (and its correlated plate appearances) on one side, and testing on the
   *future* season measures what we actually care about: does a model fit on
   past seasons hold up on a new one (run environment and rules drift, e.g.
   the 2023 pitch clock).
2. **The validation season is split by game** into a calibration half (fits
   isotonic maps) and a selection half (picks the champion), so calibrated
   candidates are never selected on the data they were calibrated on.
3. **The champion is chosen on validation data only**: lowest overall log
   loss among candidates that pass slice guardrails (within a tolerance of the
   best model on late-and-close and extra-inning states, where leverage and
   WPA live). The test season is scored once, for reporting, with
   game-clustered bootstrap CIs.
4. The champion's *spec* is refit on all seasons for production scoring.

With fewer than ``min_seasons_for_temporal_split`` seasons (e.g. a quick
synthetic run), the same protocol runs on a 60/20/20 split of games instead.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid

import pandas as pd

from pinstripe import warehouse
from pinstripe.config import Settings
from pinstripe.logging_utils import get_logger, kv
from pinstripe.modeling import registry
from pinstripe.modeling.evaluation import (
    SLICES,
    evaluate_predictions,
    log_loss_per_row,
    paired_log_loss_difference,
    reliability_table,
)
from pinstripe.modeling.features import LABEL, load_features
from pinstripe.modeling.models import candidate_specs, fit_model, game_hash_fraction, with_isotonic

log = get_logger(__name__)


def make_splits(df: pd.DataFrame, min_seasons: int, calib_frac: float) -> tuple[dict[str, pd.DataFrame], dict]:
    seasons = sorted(df["season"].unique().tolist())
    if len(seasons) >= min_seasons:
        train = df[df["season"].isin(seasons[:-2])]
        valid = df[df["season"] == seasons[-2]]
        test = df[df["season"] == seasons[-1]]
        meta = {"strategy": "temporal_by_season", "train": seasons[:-2], "valid": [seasons[-2]], "test": [seasons[-1]]}
    else:
        u = game_hash_fraction(df["game_pk"], salt="split")
        train, valid, test = df[u < 0.6], df[(u >= 0.6) & (u < 0.8)], df[u >= 0.8]
        meta = {"strategy": "grouped_by_game_60_20_20", "train": seasons, "valid": seasons, "test": seasons}
    calib_mask = game_hash_fraction(valid["game_pk"], salt="calib_select") < calib_frac
    splits = {
        "train": train,
        "valid_calib": valid[calib_mask],
        "valid_select": valid[~calib_mask],
        "test": test,
    }
    for name, part in splits.items():
        if part.empty:
            raise RuntimeError(f"split {name!r} is empty; need more data")
    return splits, meta


def select_champion(
    valid_slices: dict[str, dict[str, float]],
    guardrail_slices: list[str],
    tolerance: float,
) -> tuple[str, dict]:
    """Pick the lowest overall validation log loss among candidates that pass slice guardrails.

    A WP model feeds leverage and WPA, which are dominated by late, close
    games. Overall log loss is dominated by early innings (most plate
    appearances happen there), so a model can win overall while being
    noticeably worse exactly where the downstream analytics are most
    sensitive. A candidate is eligible only if, on every guardrail slice, its
    validation log loss is within ``tolerance`` (relative) of the best
    candidate on that slice. If nothing passes, fall back to overall log loss.
    """
    eligible = set(valid_slices)
    report: dict[str, dict] = {}
    for sl in guardrail_slices:
        scores = {m: v[sl] for m, v in valid_slices.items() if sl in v}
        if not scores:
            continue
        best = min(scores.values())
        limit = best * (1 + tolerance)
        failing = {m for m, v in scores.items() if v > limit}
        report[sl] = {"best": best, "limit": limit, "failing": sorted(failing)}
        eligible -= failing
    pool = eligible or set(valid_slices)
    champion = min(pool, key=lambda m: valid_slices[m]["all"])
    report["eligible"] = sorted(eligible)
    report["fallback_used"] = not eligible
    return champion, report


def _metric_rows(run_id: str, model: str, split: str, slice_name: str, metrics: dict) -> list[dict]:
    return [
        {"run_id": run_id, "model_name": model, "split": split, "slice": slice_name, "metric": m,
         "value": v[0], "ci_low": v[1], "ci_high": v[2]}
        for m, v in metrics.items()
    ]


def train(settings: Settings) -> dict:
    cfg = settings.modeling
    seed = int(cfg.get("random_seed", 0))
    n_boot = int(cfg.get("bootstrap_iterations", 300))
    run_id = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
    out_dir = registry.run_dir(settings.artifacts_dir, run_id)

    with warehouse.session(settings.warehouse_path, read_only=True) as con:
        df = load_features(con)
    splits, split_meta = make_splits(
        df, int(cfg.get("min_seasons_for_temporal_split", 3)), float(cfg.get("calibration_holdout_frac", 0.5))
    )
    log.info(kv(event="train_start", run_id=run_id, rows=len(df), **{f"n_{k}": len(v) for k, v in splits.items()}))

    specs = candidate_specs(cfg.get("hgb_grid", [{}]), int(cfg.get("hgb_max_iter", 500)))
    fitted: dict = {}
    valid_scores: dict[str, float] = {}
    valid_slices: dict[str, dict[str, float]] = {}
    for spec in specs:
        base_name = spec["name"].removesuffix("_isotonic")
        if spec.get("calibrate") and base_name in fitted:
            # Same booster as the uncalibrated candidate; only the isotonic map is new.
            model = with_isotonic(fitted[base_name], splits["valid_calib"], spec)
        else:
            model = fit_model(spec, splits["train"], calib=splits["valid_calib"], random_state=seed)
        vs = splits["valid_select"]
        p = model.predict(vs)
        losses = log_loss_per_row(vs[LABEL].to_numpy(), p)
        fitted[spec["name"]] = model
        valid_slices[spec["name"]] = {
            sl: float(losses[fn(vs).to_numpy()].mean()) for sl, fn in SLICES.items() if fn(vs).sum() >= 50
        }
        valid_scores[spec["name"]] = valid_slices[spec["name"]]["all"]
        log.info(kv(event="candidate_scored", model=spec["name"], valid_log_loss=round(valid_scores[spec["name"]], 5),
                    valid_late_close=round(valid_slices[spec["name"]].get("late_and_close", float("nan")), 5),
                    best_iter=model.info.get("best_iteration", "-")))

    selection_cfg = cfg.get("selection", {}) or {}
    champion_name, selection_report = select_champion(
        valid_slices,
        list(selection_cfg.get("guardrail_slices", ["late_and_close", "extra_innings"])),
        float(selection_cfg.get("tolerance", 0.02)),
    )
    champion = fitted[champion_name]
    log.info(kv(event="champion_selected", model=champion_name, valid_log_loss=round(valid_scores[champion_name], 5),
                eligible=",".join(selection_report["eligible"])))

    # ---- test-season evaluation (reporting only) -----------------------------
    test = splits["test"]
    y_test, g_test = test[LABEL].to_numpy(), test["game_pk"].to_numpy()
    metric_rows, calib_rows, test_preds = [], [], {}
    for name, model in fitted.items():
        p = model.predict(test)
        test_preds[name] = p
        for slice_name, fn in SLICES.items():
            mask = fn(test).to_numpy()
            if mask.sum() < 50:
                continue
            ev = evaluate_predictions(y_test[mask], p[mask], g_test[mask], n_boot=n_boot, seed=seed)
            metric_rows += _metric_rows(run_id, name, "test", slice_name, ev)
        for slice_name, value in valid_slices[name].items():
            metric_rows += _metric_rows(run_id, name, "valid_select", slice_name, {"log_loss": (value, None, None)})
        rel = reliability_table(y_test, p, n_bins=20)
        calib_rows += [{"run_id": run_id, "model_name": name, "split": "test", "bin": int(r.bin),
                        "mean_pred": r.mean_pred, "frac_pos": r.frac_pos, "n": int(r.n)} for r in rel.itertuples()]
    for other in test_preds:
        if other != champion_name:
            d = paired_log_loss_difference(y_test, test_preds[champion_name], test_preds[other], g_test, n_boot, seed)
            metric_rows += _metric_rows(run_id, champion_name, "test", "all", {f"log_loss_minus_{other}": d})

    # Sanity anchor: average WP before the first pitch should reflect home-field edge.
    first_pa = test.groupby("game_pk")["at_bat_index"].transform("min") == test["at_bat_index"]
    pregame_wp = float(test_preds[champion_name][first_pa.to_numpy()].mean())
    metric_rows += _metric_rows(run_id, champion_name, "test", "first_pa", {
        "mean_pregame_home_wp": (pregame_wp, None, None),
        "actual_home_win_rate": (float(test.loc[first_pa, LABEL].mean()), None, None),
    })

    metrics = pd.DataFrame(metric_rows)
    calib = pd.DataFrame(calib_rows)

    # ---- refit champion recipe on all seasons for production scoring ---------
    # The spec already carries the early-stopped iteration count; refitting re-runs early stopping on all data.
    full_model = fit_model(champion.spec, df, calib=None, random_state=seed)

    registry.save_model(out_dir / "champion.joblib", champion)
    registry.save_model(out_dir / "champion_full.joblib", full_model)
    registry.save_json(out_dir / "champion_spec.json", champion.spec)
    registry.save_json(out_dir / "metrics.json", metric_rows)
    registry.save_json(out_dir / "split.json", split_meta)
    registry.save_json(out_dir / "selection.json", {"valid_slices": valid_slices, **selection_report, "champion": champion_name})
    leaderboard = (
        metrics[(metrics["split"] == "test") & (metrics["slice"] == "all") & metrics["metric"].isin(["log_loss", "brier", "ece", "auc"])]
        .pivot_table(index="model_name", columns="metric", values="value")
        .join(pd.Series(valid_scores, name="valid_log_loss"))
        .sort_values("valid_log_loss")
    )
    leaderboard.to_csv(out_dir / "model_comparison.csv")
    calib.to_csv(out_dir / "reliability.csv", index=False)
    registry.promote(settings.artifacts_dir, run_id, champion_name, champion.spec)

    with warehouse.session(settings.warehouse_path) as con:
        warehouse.ensure_ml_schema(con)
        con.execute(
            "insert into ml.model_runs values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [run_id, dt.datetime.now(dt.UTC).replace(tzinfo=None), champion_name, split_meta["strategy"],
             json.dumps(split_meta["train"]), json.dumps(split_meta["valid"]), json.dumps(split_meta["test"]),
             len(splits["train"]), len(test), int(test["game_pk"].nunique()),
             json.dumps({"valid_log_loss": valid_scores, "valid_slices": valid_slices, "selection": selection_report,
                        "champion_spec": champion.spec, "champion_info": champion.info})],
        )
        con.register("metrics_df", metrics)
        con.execute("insert into ml.model_metrics select run_id, model_name, split, slice, metric, value, ci_low, ci_high from metrics_df")
        con.register("calib_df", calib)
        con.execute("insert into ml.calibration_bins select run_id, model_name, split, bin, mean_pred, frac_pos, n from calib_df")

    print("\n" + leaderboard.round(5).to_string() + "\n")
    log.info(kv(event="train_done", run_id=run_id, champion=champion_name, artifacts=out_dir))
    return {"run_id": run_id, "champion": champion_name, "leaderboard": leaderboard, "split": split_meta}
