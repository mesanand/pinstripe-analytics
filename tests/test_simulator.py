from pinstripe.ingest.landing import list_feed_files, read_json_gz
from pinstripe.synthetic.simulator import simulate


def test_simulation_is_deterministic(tmp_path):
    a = simulate(tmp_path / "a", [2024], games_per_team=2, seed=5)
    b = simulate(tmp_path / "b", [2024], games_per_team=2, seed=5)
    assert a == b
    fa = read_json_gz(list_feed_files(tmp_path / "a")[0])
    fb = read_json_gz(list_feed_files(tmp_path / "b")[0])
    assert fa == fb


def test_feeds_are_internally_consistent(synthetic_landing):
    for path in list_feed_files(synthetic_landing):
        feed = read_json_gz(path)
        plays = feed["liveData"]["plays"]["allPlays"]
        line = feed["liveData"]["linescore"]["teams"]
        last = plays[-1]["result"]
        # final play score == line score (the same invariant a dbt test checks on real data)
        assert (last["homeScore"], last["awayScore"]) == (line["home"]["runs"], line["away"]["runs"])
        assert line["home"]["runs"] != line["away"]["runs"]
        assert [p["about"]["atBatIndex"] for p in plays] == list(range(len(plays)))
        assert all(0 <= p["count"]["outs"] <= 3 for p in plays)
        assert feed["gameData"]["status"]["codedGameState"] == "F"


def test_home_team_never_bats_after_winning(synthetic_landing):
    for path in list_feed_files(synthetic_landing):
        plays = read_json_gz(path)["liveData"]["plays"]["allPlays"]
        for prev, cur in zip(plays, plays[1:], strict=False):
            ninth_or_later = cur["about"]["inning"] >= 9 and not cur["about"]["isTopInning"]
            if ninth_or_later and prev["result"]["homeScore"] > prev["result"]["awayScore"]:
                raise AssertionError(f"home team batted while already winning in {path.name}")


def test_retrosheet_logs_written_for_each_game(synthetic_landing):
    text = (synthetic_landing / "retrosheet" / "gamelogs" / "gl2024.txt").read_text(encoding="latin-1")
    assert len([ln for ln in text.splitlines() if ln]) == len(list_feed_files(synthetic_landing))
