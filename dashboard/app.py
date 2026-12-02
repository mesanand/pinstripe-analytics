"""Pinstripe Analytics dashboard.

    streamlit run dashboard/app.py

Reads the DuckDB warehouse read-only. The path comes from $PINSTRIPE_DUCKDB_PATH,
else from the pipeline config ($PINSTRIPE_CONFIG or config/pipeline.yaml).

For a hosted deployment, $PINSTRIPE_DUCKDB_PATH may be an https:// URL to a
serving file built by `pinstripe export-serving` (e.g. a GitHub release asset);
it is downloaded once per process and cached.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))
import data  # noqa: E402

st.set_page_config(page_title="Pinstripe Analytics", page_icon="⚾", layout="wide")


@st.cache_resource(show_spinner="Downloading warehouse...")
def _download(url: str) -> str:
    import tempfile
    import urllib.request

    target = Path(tempfile.gettempdir()) / "pinstripe_serving.duckdb"
    tmp = target.with_suffix(".part")
    with urllib.request.urlopen(url, timeout=120) as resp, tmp.open("wb") as fh:  # noqa: S310 (operator-set URL)
        while chunk := resp.read(1 << 20):
            fh.write(chunk)
    os.replace(tmp, target)
    return str(target)


def _warehouse_path() -> str:
    configured = os.environ.get("PINSTRIPE_DUCKDB_PATH")
    if configured:
        return _download(configured) if configured.startswith("https://") else configured
    from pinstripe.config import load_settings

    return str(load_settings().warehouse_path)


@st.cache_resource
def get_con(path: str):
    return data.connect(path)


path = _warehouse_path()
if not Path(path).exists():
    st.error(f"Warehouse not found at `{path}`. Run `make demo` (synthetic) or `make all` (real data) first.")
    st.stop()
con = get_con(path)
team = data.focus_team(con)
seasons = data.available_seasons(con)
if not seasons:
    st.error("No scored plate appearances yet. Run the full pipeline (`pinstripe run`).")
    st.stop()

st.sidebar.title("⚾ Pinstripe Analytics")
st.sidebar.caption(f"Warehouse: `{Path(path).name}`")
page = st.sidebar.radio("Page", ["Game explorer", "Bullpen leverage", "Model card", "Franchise history"])
season = st.sidebar.selectbox("Season", seasons, index=0)
run = data.latest_run(con)
if run:
    st.sidebar.caption(f"Model: **{run['champion']}** · run `{run['run_id']}`")

abbr = team.get("abbreviation", "Focus team")

# --------------------------------------------------------------------------- game explorer
if page == "Game explorer":
    st.title(f"{abbr} win probability, play by play")
    games = data.focus_games(con, season)
    if games.empty:
        st.info("No games for this season.")
        st.stop()
    games["label"] = games.apply(
        lambda r: f"{r.official_date:%b %d} {'vs' if r.is_home else '@'} {r.opponent}  "
                  f"{'W' if r.runs_for > r.runs_against else 'L'} {r.runs_for}-{r.runs_against}"
                  f"{'  (extras)' if r.went_extra_innings else ''}",
        axis=1,
    )
    pick = st.radio("Sort games by", ["Date", "Biggest single swing", "Comebacks (lowest WP in a win)"], horizontal=True)
    if pick == "Biggest single swing":
        games = games.sort_values("biggest_swing", ascending=False)
    elif pick.startswith("Comebacks"):
        games = games[games.runs_for > games.runs_against].sort_values("min_wp")
    choice = st.selectbox("Game", games["label"].tolist())
    game_pk = int(games.loc[games["label"] == choice, "game_pk"].iloc[0])
    curve = data.game_wp_curve(con, game_pk)

    line = (
        alt.Chart(curve)
        .mark_line(interpolate="step-after", strokeWidth=2.5, color="#0C2340")
        .encode(
            x=alt.X("pa_number:Q", title="Plate appearance"),
            y=alt.Y("focus_team_post_wp:Q", title=f"{abbr} win probability", scale=alt.Scale(domain=[0, 1]),
                    axis=alt.Axis(format="%")),
            tooltip=["inning", "half", "score_before", "event", "description",
                     alt.Tooltip("focus_team_post_wp:Q", format=".1%"), alt.Tooltip("leverage_index:Q", format=".2f")],
        )
    )
    half = alt.Chart(pd.DataFrame({"y": [0.5]})).mark_rule(strokeDash=[4, 4], color="#999").encode(y="y:Q")
    st.altair_chart((half + line).properties(height=380), width="stretch")

    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Biggest plays")
        top = curve.reindex(curve["focus_team_wpa"].abs().sort_values(ascending=False).index).head(6)
        st.dataframe(
            top[["inning", "half", "score_before", "event", "focus_team_wpa", "leverage_index", "description"]]
            .style.format({"focus_team_wpa": "{:+.1%}", "leverage_index": "{:.2f}"}),
            hide_index=True, width="stretch",
        )
    with c2:
        st.subheader("Leverage through the game")
        st.altair_chart(
            alt.Chart(curve).mark_area(opacity=0.6, color="#C4CED4")
            .encode(x=alt.X("pa_number:Q", title="Plate appearance"), y=alt.Y("leverage_index:Q", title="Leverage Index"))
            .properties(height=250),
            width="stretch",
        )

# --------------------------------------------------------------------------- bullpen
elif page == "Bullpen leverage":
    st.title(f"Did {abbr} give the big moments to their best relievers?")
    usage = data.bullpen_usage(con, season, team["team_id"])
    align = data.league_alignment(con, season)
    me = align[align["is_focus_team"]]
    if not me.empty and pd.notna(me["leverage_alignment"].iloc[0]):
        r = me.iloc[0]
        a, b, c = st.columns(3)
        a.metric("Leverage alignment (Spearman)", f"{r.leverage_alignment:+.2f}",
                 help="Rank correlation between reliever K-BB% and average Leverage Index on entry.")
        b.metric("League rank", f"{int(r.alignment_rank_in_season)} / {int(r.teams_in_season)}")
        c.metric("Top-3 relievers' share of high-leverage outings", f"{r.top3_share_of_high_leverage:.0%}")

    st.subheader("Reliever skill vs. leverage on entry")
    if usage.empty:
        st.info("No reliever appearances for this season.")
    else:
        st.altair_chart(
            alt.Chart(usage)
            .mark_circle(opacity=0.85, stroke="#0C2340", strokeWidth=0.5)
            .encode(
                x=alt.X("k_minus_bb_pct:Q", title="K-BB% (skill)", axis=alt.Axis(format="%")),
                y=alt.Y("avg_entry_leverage_index:Q", title="Avg Leverage Index on entry (usage)"),
                size=alt.Size("appearances:Q", title="Appearances"),
                color=alt.Color("total_wpa:Q", title="WPA", scale=alt.Scale(scheme="redblue", domainMid=0)),
                tooltip=["pitcher_name", "appearances", alt.Tooltip("k_minus_bb_pct:Q", format=".1%"),
                         alt.Tooltip("avg_entry_leverage_index:Q", format=".2f"), alt.Tooltip("total_wpa:Q", format="+.2f")],
            )
            .properties(height=420),
            width="stretch",
        )
        st.dataframe(
            usage.style.format({
                "k_pct": "{:.1%}", "bb_pct": "{:.1%}", "k_minus_bb_pct": "{:.1%}", "runs_allowed_per_9": "{:.2f}",
                "avg_entry_leverage_index": "{:.2f}", "avg_leverage_faced": "{:.2f}", "high_leverage_share": "{:.0%}",
                "total_wpa": "{:+.2f}",
            }),
            hide_index=True, width="stretch",
        )
    st.subheader("League view: leverage alignment by team")
    if not align.empty:
        st.altair_chart(
            alt.Chart(align.dropna(subset=["leverage_alignment"]))
            .mark_bar()
            .encode(
                x=alt.X("leverage_alignment:Q", title="Spearman(K-BB%, entry LI)"),
                y=alt.Y("abbreviation:N", sort="-x", title=None),
                color=alt.condition(alt.datum.is_focus_team, alt.value("#0C2340"), alt.value("#C4CED4")),
                tooltip=["abbreviation", "qualified_relievers", alt.Tooltip("leverage_alignment:Q", format="+.2f"),
                         "highest_leverage_reliever"],
            )
            .properties(height=max(300, 18 * len(align))),
            width="stretch",
        )

# --------------------------------------------------------------------------- model card
elif page == "Model card":
    st.title("Model card: win probability")
    if not run:
        st.info("No training run recorded.")
        st.stop()
    st.markdown(
        f"**Champion:** `{run['champion']}` · **Split:** {run['split_strategy']} · "
        f"train {run['train_seasons']} → validate {run['valid_seasons']} → test {run['test_seasons']} "
        f"({run['n_test_games']:,} test games)"
    )
    board = data.model_leaderboard(con, run["run_id"])
    st.subheader("Leaderboard (selected on validation, reported on the held-out test season)")
    st.dataframe(board.style.format(precision=4), hide_index=True, width="stretch")
    st.caption("Log-loss CIs: 95% game-clustered bootstrap (plate appearances within a game share one outcome).")

    rel = data.reliability(con, run["run_id"])
    diag = alt.Chart(pd.DataFrame({"x": [0, 1], "y": [0, 1]})).mark_line(strokeDash=[4, 4], color="#999").encode(x="x", y="y")
    pts = (
        alt.Chart(rel)
        .mark_line(point=True)
        .encode(
            x=alt.X("mean_pred:Q", title="Predicted home win probability", scale=alt.Scale(domain=[0, 1])),
            y=alt.Y("frac_pos:Q", title="Observed home win rate", scale=alt.Scale(domain=[0, 1])),
            color=alt.Color("model_name:N", title="Model"),
            tooltip=["model_name", alt.Tooltip("mean_pred:Q", format=".3f"), alt.Tooltip("frac_pos:Q", format=".3f"), "n"],
        )
    )
    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Reliability (test season)")
        st.altair_chart((diag + pts).properties(height=400), width="stretch")
    with c2:
        st.subheader("Leverage Index: bases empty, 0 outs")
        grid = data.leverage_grid(con)
        st.altair_chart(
            alt.Chart(grid)
            .mark_rect()
            .encode(
                x=alt.X("home_run_diff:O", title="Home run differential (capped ±4)"),
                y=alt.Y("inning:O", title="Inning (9 = 9th+)"),
                color=alt.Color("leverage_index:Q", scale=alt.Scale(scheme="oranges"), title="LI"),
                tooltip=["inning", "half", "home_run_diff", alt.Tooltip("leverage_index:Q", format=".2f"), "n_pas"],
            )
            .properties(width=180, height=300)
            .facet(column=alt.Column("half:N", title=None)),
        )

# --------------------------------------------------------------------------- history
else:
    st.title(f"{team.get('team_name', abbr)}: record vs. run differential")
    hist = data.team_history(con, team["team_id"])
    if hist.empty:
        st.info("No season history loaded.")
        st.stop()
    hist["expected_wins"] = (hist["pythag_win_pct"] * (hist["wins"] + hist["losses"])).round(1)
    long = hist.melt(id_vars=["season"], value_vars=["wins", "expected_wins"], var_name="series", value_name="value")
    st.altair_chart(
        alt.Chart(long).mark_line(point=True)
        .encode(x=alt.X("season:O", title="Season"), y=alt.Y("value:Q", title="Wins"),
                color=alt.Color("series:N", title=None))
        .properties(height=360),
        width="stretch",
    )
    st.dataframe(hist, hide_index=True, width="stretch")
    st.caption(
        "Pythagorean expectation uses exponent 1.83. Retrosheet and MLB Stats API records are reconciled "
        "by a dbt test wherever both sources cover a season. Retrosheet data: obtained free of charge from and "
        "copyrighted by Retrosheet (www.retrosheet.org)."
    )
