import time

import pytest
import requests

from pinstripe.ingest.mlb_client import MlbStatsClient, RateLimiter, is_final_listing, iter_schedule_games


class FakeResponse:
    def __init__(self, payload, status=200, url="https://statsapi.mlb.com/x"):
        self._payload, self.status_code, self.url = payload, status, url
        self.content = b"{}"

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")


class FakeSession(requests.Session):
    def __init__(self, responses):
        super().__init__()
        self.responses = list(responses)
        self.calls = []

    def get(self, url, params=None, timeout=None, **kwargs):
        self.calls.append((url, params, timeout))
        return self.responses.pop(0)


def test_schedule_request_uses_documented_parameters():
    session = FakeSession([FakeResponse({"dates": []})])
    client = MlbStatsClient(min_request_interval_s=0, session=session)
    client.schedule(season=2024, game_types=["R"], team_id=147)
    url, params, timeout = session.calls[0]
    assert url == "https://statsapi.mlb.com/api/v1/schedule"
    assert params == {"sportId": 1, "season": 2024, "gameType": "R", "teamId": 147}
    assert timeout == 30


def test_game_feed_uses_v1_1_live_feed_endpoint():
    session = FakeSession([FakeResponse({"gamePk": 746418})])
    client = MlbStatsClient(min_request_interval_s=0, session=session)
    assert client.game_feed(746418)["gamePk"] == 746418
    assert session.calls[0][0] == "https://statsapi.mlb.com/api/v1.1/game/746418/feed/live"


def test_http_errors_are_raised():
    session = FakeSession([FakeResponse({}, status=404)])
    client = MlbStatsClient(min_request_interval_s=0, session=session)
    with pytest.raises(requests.HTTPError):
        client.game_feed(1)


def test_postponed_listing_is_not_final_even_though_abstract_state_says_final():
    # Real API behaviour: a postponed game has abstractGameState "Final" and codedGameState "D".
    postponed = {"status": {"abstractGameState": "Final", "codedGameState": "D", "detailedState": "Postponed"}}
    completed_early = {"status": {"abstractGameState": "Final", "codedGameState": "F", "detailedState": "Completed Early"}}
    assert not is_final_listing(postponed)
    assert is_final_listing(completed_early)


def test_iter_schedule_games_flattens_dates():
    payload = {"dates": [{"date": "2024-04-12", "games": [{"gamePk": 1}]}, {"date": "2024-04-13", "games": [{"gamePk": 1}, {"gamePk": 2}]}]}
    assert [(d, g["gamePk"]) for d, g in iter_schedule_games(payload)] == [("2024-04-12", 1), ("2024-04-13", 1), ("2024-04-13", 2)]


def test_rate_limiter_spaces_requests():
    limiter = RateLimiter(0.05)
    start = time.monotonic()
    for _ in range(4):
        limiter.wait()
    assert time.monotonic() - start >= 0.14
