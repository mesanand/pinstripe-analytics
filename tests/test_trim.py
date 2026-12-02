import json

from pinstripe.ingest.trim import TRIM_VERSION, trim_feed


def test_trim_keeps_state_fields_and_drops_pitch_detail(sample_feed):
    trimmed = trim_feed(sample_feed)
    assert trimmed["_trim_version"] == TRIM_VERSION
    assert trimmed["gamePk"] == sample_feed["gamePk"]
    play = trimmed["liveData"]["plays"]["allPlays"][0]
    assert set(play) == {"result", "about", "count", "matchup"}
    assert "playEvents" not in play and "runners" not in play
    assert {"atBatIndex", "inning", "isTopInning"} <= set(play["about"])
    assert {"awayScore", "homeScore", "eventType"} <= set(play["result"])
    assert trimmed["liveData"]["linescore"]["scheduledInnings"] == 9
    assert len(json.dumps(trimmed)) < len(json.dumps(sample_feed))


def test_post_on_base_keys_only_present_when_occupied(sample_feed):
    raw_plays = sample_feed["liveData"]["plays"]["allPlays"]
    trimmed_plays = trim_feed(sample_feed)["liveData"]["plays"]["allPlays"]
    for raw, trimmed in zip(raw_plays, trimmed_plays, strict=True):
        for key in ("postOnFirst", "postOnSecond", "postOnThird"):
            assert (key in trimmed["matchup"]) == bool(raw["matchup"].get(key))


def test_trim_tolerates_missing_sections():
    trimmed = trim_feed({"gamePk": 1, "gameData": {}, "liveData": {}})
    assert trimmed["liveData"]["plays"]["allPlays"] == []
    assert trimmed["gameData"]["teams"] == {"home": {}, "away": {}}
