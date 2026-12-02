"""Project a full game feed down to the fields the warehouse models use.

A full ``feed/live`` response is ~0.9 MB of JSON, mostly pitch-by-pitch
``playEvents``, hot/cold zones and box-score detail. The warehouse only needs
plate-appearance-level state, so loading the trimmed payload keeps DuckDB
small (~60 KB per game) while the untouched original stays in the landing
zone for replay. The projection is explicit (an allow-list), so a new field
in the API never silently changes what is loaded.
"""

from __future__ import annotations

from typing import Any

TRIM_VERSION = 1


def _pick(d: dict[str, Any] | None, keys: tuple[str, ...]) -> dict[str, Any]:
    d = d or {}
    return {k: d[k] for k in keys if k in d}


def _person(p: dict[str, Any] | None) -> dict[str, Any] | None:
    return _pick(p, ("id", "fullName")) if p else None


def _trim_play(play: dict[str, Any]) -> dict[str, Any]:
    matchup = play.get("matchup") or {}
    trimmed_matchup: dict[str, Any] = {
        "batter": _person(matchup.get("batter")),
        "batSide": _pick(matchup.get("batSide"), ("code",)),
        "pitcher": _person(matchup.get("pitcher")),
        "pitchHand": _pick(matchup.get("pitchHand"), ("code",)),
    }
    # postOnFirst/Second/Third are only present when a runner occupies the base after the play.
    for base_key in ("postOnFirst", "postOnSecond", "postOnThird"):
        if matchup.get(base_key):
            trimmed_matchup[base_key] = _person(matchup[base_key])
    return {
        "result": _pick(
            play.get("result"),
            ("type", "event", "eventType", "description", "rbi", "awayScore", "homeScore", "isOut"),
        ),
        "about": _pick(
            play.get("about"),
            ("atBatIndex", "halfInning", "isTopInning", "inning", "startTime", "endTime",
             "isComplete", "isScoringPlay", "hasOut", "captivatingIndex"),
        ),
        "count": _pick(play.get("count"), ("balls", "strikes", "outs")),
        "matchup": trimmed_matchup,
    }


def trim_feed(feed: dict[str, Any]) -> dict[str, Any]:
    game_data = feed.get("gameData") or {}
    live = feed.get("liveData") or {}
    teams = game_data.get("teams") or {}
    linescore = live.get("linescore") or {}
    return {
        "_trim_version": TRIM_VERSION,
        "gamePk": feed.get("gamePk"),
        "gameData": {
            "game": _pick(game_data.get("game"), ("pk", "type", "doubleHeader", "gameNumber", "season")),
            "datetime": _pick(game_data.get("datetime"), ("dateTime", "officialDate", "dayNight")),
            "status": _pick(game_data.get("status"), ("abstractGameState", "codedGameState", "detailedState", "statusCode")),
            "teams": {
                side: _pick(teams.get(side), ("id", "name", "abbreviation", "teamName", "locationName"))
                for side in ("home", "away")
            },
            "venue": _pick(game_data.get("venue"), ("id", "name")),
        },
        "liveData": {
            "linescore": {
                "scheduledInnings": linescore.get("scheduledInnings"),
                "currentInning": linescore.get("currentInning"),
                "teams": {
                    side: _pick((linescore.get("teams") or {}).get(side), ("runs", "hits", "errors", "leftOnBase"))
                    for side in ("home", "away")
                },
            },
            "decisions": {
                k: _person(v) for k, v in (live.get("decisions") or {}).items() if k in ("winner", "loser", "save")
            },
            "plays": {"allPlays": [_trim_play(p) for p in (live.get("plays") or {}).get("allPlays", []) or []]},
        },
    }
