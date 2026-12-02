"""Score every plate appearance with the champion and write ``ml.pa_win_probability``.

Modes
-----
``oof`` (default)
    Leave-one-season-out: each season is scored by the champion recipe refit
    on all *other* seasons. The analytics marts (WPA, leverage, bullpen usage)
    are descriptive, and scoring a season with a model that trained on it
    would leak each game's outcome into its own WP curve. Out-of-fold scores
    avoid that at the cost of one refit per season.
``champion``
    Use the champion refit on every season (``champion_full.joblib``). This is
    what you would use to score *new* games, e.g. a nightly incremental load.
"""

from __future__ import annotations

import pandas as pd

from pinstripe import warehouse
from pinstripe.config import Settings
from pinstripe.logging_utils import get_logger, kv
from pinstripe.modeling import registry
from pinstripe.modeling.features import load_features
from pinstripe.modeling.models import fit_model

log = get_logger(__name__)


def _write_scores(settings: Settings, scores: pd.DataFrame) -> None:
    with warehouse.session(settings.warehouse_path) as con:
        warehouse.ensure_ml_schema(con)
        con.execute("begin")
        try:
            con.execute("delete from ml.pa_win_probability")
            con.register("scores_df", scores)
            con.execute(
                """
                insert into ml.pa_win_probability (game_pk, at_bat_index, pre_home_wp, model_name, model_run_id, scoring_mode)
                select game_pk, at_bat_index, pre_home_wp, model_name, model_run_id, scoring_mode from scores_df
                """
            )
            con.execute("commit")
        except Exception:
            con.execute("rollback")
            raise


def score(settings: Settings, mode: str | None = None) -> pd.DataFrame:
    mode = mode or settings.modeling.get("score_mode", "oof")
    champ = registry.current_champion(settings.artifacts_dir)
    run_id, name, spec = champ["run_id"], champ["model_name"], champ["spec"]
    seed = int(settings.modeling.get("random_seed", 0))

    with warehouse.session(settings.warehouse_path, read_only=True) as con:
        df = load_features(con)

    seasons = sorted(df["season"].unique().tolist())
    parts = []
    if mode == "oof" and len(seasons) >= 2:
        for season in seasons:
            train_df, score_df = df[df["season"] != season], df[df["season"] == season]
            model = fit_model(spec, train_df, calib=None, random_state=seed)
            parts.append(score_df[["game_pk", "at_bat_index"]].assign(pre_home_wp=model.predict(score_df)))
            log.info(kv(event="oof_season_scored", season=season, rows=len(score_df)))
    else:
        if mode == "oof":
            log.warning(kv(event="oof_unavailable", reason="fewer than 2 seasons", fallback="champion"))
            mode = "champion"
        model = registry.load_model(registry.run_dir(settings.artifacts_dir, run_id) / "champion_full.joblib")
        parts.append(df[["game_pk", "at_bat_index"]].assign(pre_home_wp=model.predict(df)))

    scores = pd.concat(parts, ignore_index=True).assign(model_name=name, model_run_id=run_id, scoring_mode=mode)
    _write_scores(settings, scores)
    log.info(kv(event="scoring_done", rows=len(scores), mode=mode, model=name, run_id=run_id))
    return scores
