"""Monte Carlo baseball simulator that writes MLB-Stats-API-shaped landing files.

Why this exists: CI runners (and reviewers without a week of patience) should
be able to run the *entire* pipeline - extract layout, load, dbt, training,
scoring, dashboard queries - offline and deterministically. The simulator
emits exactly the JSON shapes the real ``/schedule`` and ``/feed/live``
endpoints return (only the fields the pipeline reads are populated), plus
Retrosheet-format game logs for the same games so the cross-source
reconciliation test has something to reconcile.

It is deliberately simple (plate-appearance outcome model, rule-based runner
advancement, a bullpen manager that uses its best relievers in close late
games) but it reproduces the structure that matters for the modeling story:
home-field edge, base-out run expectancy, walk-offs, extra innings with the
automatic runner, and reliever leverage. Never mistake its outputs for MLB facts.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from pinstripe.ingest import landing
from pinstripe.logging_utils import get_logger, kv

log = get_logger(__name__)

# (mlb_team_id, abbreviation, name, league, retro_code_pre_2025, retro_code_2025_on)
TEAMS = [
    (108, "LAA", "Los Angeles Angels", "AL", "ANA", "ANA"),
    (109, "AZ", "Arizona Diamondbacks", "NL", "ARI", "ARI"),
    (110, "BAL", "Baltimore Orioles", "AL", "BAL", "BAL"),
    (111, "BOS", "Boston Red Sox", "AL", "BOS", "BOS"),
    (112, "CHC", "Chicago Cubs", "NL", "CHN", "CHN"),
    (113, "CIN", "Cincinnati Reds", "NL", "CIN", "CIN"),
    (114, "CLE", "Cleveland Guardians", "AL", "CLE", "CLE"),
    (115, "COL", "Colorado Rockies", "NL", "COL", "COL"),
    (116, "DET", "Detroit Tigers", "AL", "DET", "DET"),
    (117, "HOU", "Houston Astros", "AL", "HOU", "HOU"),
    (118, "KC", "Kansas City Royals", "AL", "KCA", "KCA"),
    (119, "LAD", "Los Angeles Dodgers", "NL", "LAN", "LAN"),
    (120, "WSH", "Washington Nationals", "NL", "WAS", "WAS"),
    (121, "NYM", "New York Mets", "NL", "NYN", "NYN"),
    (133, "ATH", "Athletics", "AL", "OAK", "ATH"),
    (134, "PIT", "Pittsburgh Pirates", "NL", "PIT", "PIT"),
    (135, "SD", "San Diego Padres", "NL", "SDN", "SDN"),
    (136, "SEA", "Seattle Mariners", "AL", "SEA", "SEA"),
    (137, "SF", "San Francisco Giants", "NL", "SFN", "SFN"),
    (138, "STL", "St. Louis Cardinals", "NL", "SLN", "SLN"),
    (139, "TB", "Tampa Bay Rays", "AL", "TBA", "TBA"),
    (140, "TEX", "Texas Rangers", "AL", "TEX", "TEX"),
    (141, "TOR", "Toronto Blue Jays", "AL", "TOR", "TOR"),
    (142, "MIN", "Minnesota Twins", "AL", "MIN", "MIN"),
    (143, "PHI", "Philadelphia Phillies", "NL", "PHI", "PHI"),
    (144, "ATL", "Atlanta Braves", "NL", "ATL", "ATL"),
    (145, "CWS", "Chicago White Sox", "AL", "CHA", "CHA"),
    (146, "MIA", "Miami Marlins", "NL", "MIA", "MIA"),
    (147, "NYY", "New York Yankees", "AL", "NYA", "NYA"),
    (158, "MIL", "Milwaukee Brewers", "NL", "MIL", "MIL"),
]

# Baseline plate-appearance outcome probabilities (roughly modern MLB rates).
BASE_RATES = {
    "strikeout": 0.225,
    "walk": 0.085,
    "hit_by_pitch": 0.011,
    "single": 0.140,
    "double": 0.044,
    "triple": 0.004,
    "home_run": 0.031,
    "field_out": 0.460,
}
EVENT_LABELS = {
    "strikeout": "Strikeout", "walk": "Walk", "hit_by_pitch": "Hit By Pitch", "single": "Single",
    "double": "Double", "triple": "Triple", "home_run": "Home Run", "field_out": "Groundout",
    "grounded_into_double_play": "Grounded Into DP", "sac_fly": "Sac Fly",
}


@dataclass
class Pitcher:
    pid: int
    name: str
    quality: float  # >0 is better than average
    role: str       # SP / CL / SU / RP


@dataclass
class Team:
    team_id: int
    abbr: str
    name: str
    league: str
    retro_pre: str
    retro_post: str
    offense: float
    batters: list[tuple[int, str, str]] = field(default_factory=list)  # (id, name, bat side)
    starters: list[Pitcher] = field(default_factory=list)
    bullpen: list[Pitcher] = field(default_factory=list)
    rotation_idx: int = 0

    def retro_code(self, season: int) -> str:
        return self.retro_post if season >= 2025 else self.retro_pre


def _build_league(rng: np.random.Generator) -> dict[int, Team]:
    league: dict[int, Team] = {}
    next_pid = 600000
    for team_id, abbr, name, lg, rpre, rpost in TEAMS:
        boost = 0.08 if team_id == 147 else 0.0  # give the focus team a pulse
        t = Team(team_id, abbr, name, lg, rpre, rpost, offense=float(rng.normal(boost, 0.07)))
        for i in range(13):
            t.batters.append((next_pid, f"{abbr} Batter {i + 1}", "L" if rng.random() < 0.4 else "R"))
            next_pid += 1
        for i in range(5):
            t.starters.append(Pitcher(next_pid, f"{abbr} Starter {i + 1}", float(rng.normal(boost / 2, 0.08)), "SP"))
            next_pid += 1
        qualities = sorted(rng.normal(0.0, 0.10, size=8), reverse=True)
        for i, q in enumerate(qualities):
            role = "CL" if i == 0 else ("SU" if i <= 2 else "RP")
            t.bullpen.append(Pitcher(next_pid, f"{abbr} Reliever {i + 1}", float(q), role))
            next_pid += 1
        league[team_id] = t
    return league


def _outcome_probs(offense: float, pitcher_quality: float, home_batting: bool) -> tuple[list[str], np.ndarray]:
    edge = offense - pitcher_quality + (0.02 if home_batting else 0.0)
    names = list(BASE_RATES)
    p = np.array([BASE_RATES[n] for n in names], dtype=float)
    on_base = {"walk", "hit_by_pitch", "single", "double", "triple", "home_run"}
    for i, n in enumerate(names):
        if n in on_base:
            p[i] *= np.exp(edge * (1.6 if n == "home_run" else 1.0))
        elif n == "strikeout":
            p[i] *= np.exp(-edge)
    return names, p / p.sum()


class GameSim:
    def __init__(self, rng: np.random.Generator, season: int, game_pk: int, home: Team, away: Team,
                 start: dt.datetime, scheduled_innings: int = 9) -> None:
        self.rng, self.season, self.game_pk = rng, season, game_pk
        self.home, self.away = home, away
        self.start = start
        self.scheduled_innings = scheduled_innings
        self.plays: list[dict] = []
        self.score = {"home": 0, "away": 0}
        self.hits = {"home": 0, "away": 0}
        self.line = {"home": [], "away": []}
        self.lineup_pos = {"home": 0, "away": 0}
        self.clock = start
        self.pitchers: dict[str, Pitcher] = {}
        self.pitcher_bf: dict[str, int] = {}
        self.pitcher_runs: dict[str, int] = {}
        self.used: dict[str, set[int]] = {"home": set(), "away": set()}
        self.starters: dict[str, Pitcher] = {}
        for side, team in (("home", home), ("away", away)):
            sp = team.starters[team.rotation_idx % len(team.starters)]
            team.rotation_idx += 1
            self.starters[side] = sp
            self._set_pitcher(side, sp)

    def _set_pitcher(self, side: str, p: Pitcher) -> None:
        self.pitchers[side] = p
        self.pitcher_bf[side] = 0
        self.pitcher_runs[side] = 0
        self.used[side].add(p.pid)

    def _maybe_change_pitcher(self, fielding: str, inning: int, at_inning_start: bool) -> None:
        team = self.home if fielding == "home" else self.away
        cur = self.pitchers[fielding]
        lead = self.score[fielding] - self.score["away" if fielding == "home" else "home"]
        tired = cur.role == "SP" and (self.pitcher_bf[fielding] >= self.rng.integers(22, 29) or self.pitcher_runs[fielding] >= 5)
        reliever_done = cur.role != "SP" and at_inning_start and self.pitcher_bf[fielding] >= 3
        if not (tired or reliever_done):
            return
        available = [p for p in team.bullpen if p.pid not in self.used[fielding]]
        if not available:
            return
        if inning >= 9 and 1 <= lead <= 3:
            choice = next((p for p in available if p.role == "CL"), None)
        elif inning >= 7 and abs(lead) <= 2:
            choice = next((p for p in available if p.role in ("SU", "CL")), None)
        else:
            choice = None
        if choice is None:
            mop = [p for p in available if p.role == "RP"] or available
            choice = mop[int(self.rng.integers(0, len(mop)))]
        self._set_pitcher(fielding, choice)

    def _advance(self, outcome: str, bases: list[int | None], batter_id: int, outs: int) -> tuple[list, int, int, str]:
        """Return (new_bases, runs, outs_added, final_event_type)."""
        b1, b2, b3 = bases
        runs, outs_added, ev = 0, 0, outcome
        rng = self.rng
        if outcome in ("walk", "hit_by_pitch"):
            if b1 is not None:
                if b2 is not None:
                    if b3 is not None:
                        runs += 1
                    b3 = b2
                b2 = b1
            b1 = batter_id
        elif outcome == "single":
            if b3 is not None:
                runs += 1
            if b2 is not None and rng.random() < 0.6:
                runs += 1
                b3 = None
            else:
                b3 = b2
            b2, b1 = b1, batter_id
        elif outcome == "double":
            runs += sum(x is not None for x in (b2, b3))
            if b1 is not None and rng.random() < 0.45:
                runs += 1
                b3 = None
            else:
                b3 = b1
            b1, b2 = None, batter_id
        elif outcome == "triple":
            runs += sum(x is not None for x in (b1, b2, b3))
            b1, b2, b3 = None, None, batter_id
        elif outcome == "home_run":
            runs += 1 + sum(x is not None for x in (b1, b2, b3))
            b1 = b2 = b3 = None
        elif outcome == "strikeout":
            outs_added = 1
        else:  # field_out family
            outs_added = 1
            if b1 is not None and outs < 2 and rng.random() < 0.22:
                ev, outs_added = "grounded_into_double_play", 2
                b1 = None
                if outs + 2 < 3 and b3 is not None:
                    runs += 1
                    b3 = None
            elif b3 is not None and outs < 2 and rng.random() < 0.35:
                ev = "sac_fly"
                runs += 1
                b3 = None
            elif outs < 2 and rng.random() < 0.25:  # productive out moves runners up
                if b3 is not None:
                    runs += 1
                b3, b2 = b2, b1
                b1 = None
        return [b1, b2, b3], runs, outs_added, ev

    def _half_inning(self, inning: int, top: bool) -> None:
        batting, fielding = ("away", "home") if top else ("home", "away")
        team = self.away if top else self.home
        outs, runs_in_half = 0, 0
        ghost = inning > self.scheduled_innings  # automatic runner (regular season, 2020+)
        last_batter = team.batters[(self.lineup_pos[batting] - 1) % 9][0]
        bases: list[int | None] = [None, last_batter if ghost else None, None]
        self._maybe_change_pitcher(fielding, inning, at_inning_start=True)
        while outs < 3:
            if not top and inning >= self.scheduled_innings and self.score["home"] > self.score["away"]:
                break  # walk-off already happened
            self._maybe_change_pitcher(fielding, inning, at_inning_start=False)
            pitcher = self.pitchers[fielding]
            batter_id, batter_name, bat_side = team.batters[self.lineup_pos[batting] % 9]
            self.lineup_pos[batting] += 1
            names, probs = _outcome_probs(team.offense, pitcher.quality, home_batting=not top)
            outcome = names[int(self.rng.choice(len(names), p=probs))]
            bases, runs, outs_added, ev = self._advance(outcome, bases, batter_id, outs)
            outs = min(3, outs + outs_added)
            walk_off = not top and inning >= self.scheduled_innings and self.score["home"] + runs > self.score["away"]
            if walk_off and ev != "home_run":
                # walk-off: only the runs needed to win count (everyone scores on a home run)
                runs = self.score["away"] - self.score["home"] + 1
            self.score[batting] += runs
            runs_in_half += runs
            self.pitcher_bf[fielding] += 1
            self.pitcher_runs[fielding] += runs
            if ev in ("single", "double", "triple", "home_run"):
                self.hits[batting] += 1
            if outs == 3:
                bases = [None, None, None]
            self._record_play(inning, top, ev, batter_id, batter_name, bat_side, pitcher, outs, bases, runs)
        self.line[batting].append(runs_in_half)

    def _record_play(self, inning, top, ev, batter_id, batter_name, bat_side, pitcher, outs, bases, runs):
        started = self.clock
        self.clock = self.clock + dt.timedelta(seconds=int(self.rng.integers(90, 240)))
        idx = len(self.plays)
        matchup = {
            "batter": {"id": batter_id, "fullName": batter_name, "link": f"/api/v1/people/{batter_id}"},
            "batSide": {"code": bat_side, "description": "Left" if bat_side == "L" else "Right"},
            "pitcher": {"id": pitcher.pid, "fullName": pitcher.name, "link": f"/api/v1/people/{pitcher.pid}"},
            "pitchHand": {"code": "R", "description": "Right"},
            "batterHotColdZones": [], "pitcherHotColdZones": [], "splits": {},
        }
        for key, occupant in zip(("postOnFirst", "postOnSecond", "postOnThird"), bases, strict=True):
            if occupant is not None:
                matchup[key] = {"id": occupant, "fullName": f"Runner {occupant}", "link": f"/api/v1/people/{occupant}"}
        is_out = ev in ("strikeout", "field_out", "grounded_into_double_play", "sac_fly")
        self.plays.append({
            "result": {
                "type": "atBat", "event": EVENT_LABELS[ev], "eventType": ev,
                "description": f"{batter_name}: {EVENT_LABELS[ev].lower()} (synthetic).",
                "rbi": runs, "awayScore": self.score["away"], "homeScore": self.score["home"], "isOut": is_out,
            },
            "about": {
                "atBatIndex": idx, "halfInning": "top" if top else "bottom", "isTopInning": top,
                "inning": inning, "startTime": started.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                "endTime": self.clock.strftime("%Y-%m-%dT%H:%M:%S.000Z"), "isComplete": True,
                "isScoringPlay": runs > 0, "hasReview": False, "hasOut": is_out, "captivatingIndex": 0,
            },
            "count": {"balls": int(self.rng.integers(0, 4)), "strikes": int(self.rng.integers(0, 3)), "outs": outs},
            "matchup": matchup,
            "pitchIndex": [], "actionIndex": [], "runnerIndex": [], "runners": [], "playEvents": [],
            "playEndTime": self.clock.strftime("%Y-%m-%dT%H:%M:%S.000Z"), "atBatIndex": idx,
        })

    def play(self) -> None:
        inning = 1
        while True:
            self._half_inning(inning, top=True)
            if inning >= self.scheduled_innings and self.score["home"] > self.score["away"]:
                self.line["home"].append(None)  # bottom half not played ("x")
                break
            self._half_inning(inning, top=False)
            if inning >= self.scheduled_innings and self.score["home"] != self.score["away"]:
                break
            inning += 1
        self.final_inning = inning

    # ---- serialization in MLB Stats API shapes --------------------------------
    def feed(self) -> dict:
        home_won = self.score["home"] > self.score["away"]
        win_side, lose_side = ("home", "away") if home_won else ("away", "home")
        innings = []
        for i in range(len(self.line["away"])):
            innings.append({
                "num": i + 1,
                "away": {"runs": self.line["away"][i]},
                "home": {} if i >= len(self.line["home"]) or self.line["home"][i] is None else {"runs": self.line["home"][i]},
            })
        return {
            "copyright": "SYNTHETIC DATA - generated by pinstripe.synthetic.simulator, not MLB data",
            "gamePk": self.game_pk,
            "gameData": {
                "game": {"pk": self.game_pk, "type": "R", "doubleHeader": "N", "gameNumber": 1, "season": str(self.season)},
                "datetime": {"dateTime": self.start.strftime("%Y-%m-%dT%H:%M:%SZ"), "officialDate": self.start.date().isoformat(), "dayNight": "night"},
                "status": {"abstractGameState": "Final", "codedGameState": "F", "detailedState": "Final", "statusCode": "F"},
                "teams": {
                    side: {"id": t.team_id, "name": t.name, "abbreviation": t.abbr}
                    for side, t in (("home", self.home), ("away", self.away))
                },
                "venue": {"id": 9000 + self.home.team_id, "name": f"{self.home.name} Park (synthetic)"},
            },
            "liveData": {
                "plays": {"allPlays": self.plays},
                "linescore": {
                    "scheduledInnings": self.scheduled_innings,
                    "currentInning": self.final_inning,
                    "innings": innings,
                    "teams": {
                        side: {"runs": self.score[side], "hits": self.hits[side], "errors": 0, "leftOnBase": 0}
                        for side in ("home", "away")
                    },
                },
                "decisions": {
                    "winner": {"id": self.starters[win_side].pid, "fullName": self.starters[win_side].name},
                    "loser": {"id": self.starters[lose_side].pid, "fullName": self.starters[lose_side].name},
                },
            },
        }

    def schedule_listing(self, coded_state: str = "F") -> dict:
        detailed = {"F": "Final", "D": "Postponed"}[coded_state]
        final = coded_state == "F"
        return {
            "gamePk": self.game_pk, "gameType": "R", "season": str(self.season),
            "gameDate": self.start.strftime("%Y-%m-%dT%H:%M:%SZ"), "officialDate": self.start.date().isoformat(),
            "status": {"abstractGameState": "Final", "codedGameState": coded_state, "detailedState": detailed, "statusCode": coded_state},
            "teams": {
                side: {
                    "team": {"id": t.team_id, "name": t.name},
                    **({"score": self.score[side], "isWinner": self.score[side] > self.score[other]} if final else {}),
                }
                for side, t, other in (("home", self.home, "away"), ("away", self.away, "home"))
            },
            "venue": {"id": 9000 + self.home.team_id, "name": f"{self.home.name} Park (synthetic)"},
            "doubleHeader": "N", "gameNumber": 1, "scheduledInnings": self.scheduled_innings, "dayNight": "night",
        }

    def retrosheet_row(self) -> list[str]:
        row = [""] * 161
        d = self.start.date()
        away_line = "".join(str(r) for r in self.line["away"])
        home_line = "".join("x" if r is None else str(r) for r in self.line["home"])
        values = {
            0: d.strftime("%Y%m%d"), 1: "0", 2: d.strftime("%a"), 3: self.away.retro_code(self.season),
            4: self.away.league, 5: "0", 6: self.home.retro_code(self.season), 7: self.home.league, 8: "0",
            9: str(self.score["away"]), 10: str(self.score["home"]), 11: "54", 12: "N",
            16: f"SYN{self.home.team_id}", 17: "30000", 18: "180", 19: away_line, 20: home_line,
        }
        for i, v in values.items():
            row[i] = v
        return row


def _csv_line(fields: list[str]) -> str:
    return ",".join(f'"{f}"' if f and not f.lstrip("-").isdigit() else f for f in fields)


def simulate(landing_dir: Path, seasons: list[int], games_per_team: int, seed: int = 7,
             write_retrosheet: bool = True) -> dict[str, int]:
    """Simulate seasons and write schedule + feed (+ Retrosheet) landing files."""
    rng = np.random.default_rng(seed)
    stats = {"games": 0, "plays": 0}
    for season in seasons:
        league = _build_league(rng)
        team_ids = list(league)
        listings, retro_lines = [], []
        opening = dt.datetime(season, 4, 1, 23, 5)
        game_no = 0
        for day in range(games_per_team):
            order = rng.permutation(team_ids)
            for j in range(0, len(order), 2):
                home, away = league[int(order[j])], league[int(order[j + 1])]
                game_no += 1
                game_pk = season * 10000 + game_no
                start = opening + dt.timedelta(days=day, minutes=int(j))
                sim = GameSim(rng, season, game_pk, home, away, start)
                sim.play()
                if game_no % 97 == 1:  # exercise the postponed-then-made-up duplicate listing
                    rained_out = GameSim(rng, season, game_pk, home, away, start - dt.timedelta(days=1))
                    listings.append(((start - dt.timedelta(days=1)).date().isoformat(), rained_out.schedule_listing("D")))
                listings.append((start.date().isoformat(), sim.schedule_listing("F")))
                landing.write_json_gz(landing.feed_path(landing_dir, season, game_pk), sim.feed())
                retro_lines.append(_csv_line(sim.retrosheet_row()))
                stats["games"] += 1
                stats["plays"] += len(sim.plays)
        by_date: dict[str, list[dict]] = {}
        for date, listing in listings:
            by_date.setdefault(date, []).append(listing)
        schedule = {
            "copyright": "SYNTHETIC DATA",
            "totalGames": len(listings),
            "dates": [{"date": d, "games": g} for d, g in sorted(by_date.items())],
        }
        landing.write_json_gz(landing.schedule_path(landing_dir, season, ["R"]), schedule)
        if write_retrosheet:
            from pinstripe.ingest.retrosheet import game_log_path

            out = game_log_path(landing_dir, season)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text("\n".join(retro_lines) + "\n", encoding="latin-1")
        log.info(kv(event="season_simulated", season=season, games=game_no))
    return stats
