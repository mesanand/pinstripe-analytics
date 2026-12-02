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

``new_only=True`` (``pinstripe score --new-only``)
    Incremental: score only plate appearances that have no row in
    ``ml.pa_win_probability`` yet, with ``champion_full.joblib``, and append
    them. Existing scores are never touched. Implies ``champion`` mode for the
    new rows; out-of-fold scores already written for past seasons are kept.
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


def _write_scores(settings: Settings, scores: pd.DataFrame, replace: bool = True) -> None:
    with warehouse.session(settings.warehouse_path) as con:
        warehouse.ensure_ml_schema(con)
        con.execute("begin")
        try:
            if replace:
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


def _unscored(settings: Settings, df: pd.DataFrame) -> pd.DataFrame:
    """Rows of ``df`` with no score in ``ml.pa_win_probability`` yet."""
    with warehouse.session(settings.warehouse_path) as con:
        warehouse.ensure_ml_schema(con)
        scored = con.execute("select game_pk, at_bat_index from ml.pa_win_probability").df()
    if scored.empty:
        return df
    keys = pd.MultiIndex.from_frame(scored[["game_pk", "at_bat_index"]].astype("int64"))
    mask = ~pd.MultiIndex.from_frame(df[["game_pk", "at_bat_index"]].astype("int64")).isin(keys)
    return df[mask]


def score_new(settings: Settings) -> pd.DataFrame:
    """Append champion scores for plate appearances that are not scored yet."""
    champ = registry.current_champion(settings.artifacts_dir)
    run_id, name = champ["run_id"], champ["model_name"]
    with warehouse.session(settings.warehouse_path, read_only=True) as con:
        df = load_features(con)
    todo = _unscored(settings, df)
    if todo.empty:
        log.info(kv(event="scoring_done", rows=0, mode="champion", new_only=True, run_id=run_id))
        return todo.iloc[:0][["game_pk", "at_bat_index"]].assign(pre_home_wp=[])
    model = registry.load_model(registry.run_dir(settings.artifacts_dir, run_id) / "champion_full.joblib")
    scores = todo[["game_pk", "at_bat_index"]].assign(
        pre_home_wp=model.predict(todo), model_name=name, model_run_id=run_id, scoring_mode="champion"
    )
    _write_scores(settings, scores, replace=False)
    log.info(kv(event="scoring_done", rows=len(scores), mode="champion", new_only=True, games=todo["game_pk"].nunique(),
                run_id=run_id))
    return scores


def score(settings: Settings, mode: str | None = None, new_only: bool = False) -> pd.DataFrame:
    if new_only:
        return score_new(settings)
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
