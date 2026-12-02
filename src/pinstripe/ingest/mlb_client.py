"""Thin, polite client for the public MLB Stats API (https://statsapi.mlb.com).

Endpoints used (both public and unauthenticated):

* ``GET /api/v1/schedule?sportId=1&season={season}&gameType={R}[&teamId={id}]``
  returns ``{"dates": [{"date": "YYYY-MM-DD", "games": [{"gamePk", "gameType",
  "season", "gameDate", "officialDate", "status": {"codedGameState", ...},
  "teams": {"home": {"team": {"id", "name"}, "score"}, "away": {...}},
  "venue": {...}, "doubleHeader", "gameNumber", "scheduledInnings", ...}]}]}``.
  A postponed game is listed once on its original date (codedGameState "D")
  and again on its make-up date, under the same gamePk.

* ``GET /api/v1.1/game/{gamePk}/feed/live`` returns the full game feed:
  ``gameData`` (game, datetime, status, teams, venue, players, ...) and
  ``liveData`` (``plays.allPlays[]`` with result/about/count/matchup/runners/
  playEvents per plate appearance, ``linescore`` incl. ``scheduledInnings``,
  ``decisions``, ``boxscore``).
"""

from __future__ import annotations

import threading
import time
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from pinstripe.logging_utils import get_logger, kv

log = get_logger(__name__)


class RateLimiter:
    """Enforce a minimum interval between requests across threads."""

    def __init__(self, min_interval_s: float) -> None:
        self.min_interval_s = max(0.0, float(min_interval_s))
        self._lock = threading.Lock()
        self._next_allowed = 0.0

    def wait(self) -> None:
        if self.min_interval_s <= 0:
            return
        with self._lock:
            now = time.monotonic()
            sleep_for = self._next_allowed - now
            self._next_allowed = max(now, self._next_allowed) + self.min_interval_s
        if sleep_for > 0:
            time.sleep(sleep_for)


class MlbStatsClient:
    def __init__(
        self,
        base_url: str = "https://statsapi.mlb.com",
        timeout_s: float = 30,
        max_retries: int = 5,
        min_request_interval_s: float = 0.15,
        user_agent: str = "pinstripe-analytics/0.1",
        session: requests.Session | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s
        self.rate_limiter = RateLimiter(min_request_interval_s)
        self.session = session or requests.Session()
        retry = Retry(
            total=max_retries,
            backoff_factor=1.0,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset({"GET"}),
            respect_retry_after_header=True,
            raise_on_status=False,
        )
        adapter = HTTPAdapter(max_retries=retry, pool_connections=16, pool_maxsize=16)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)
        self.session.headers.update({"User-Agent": user_agent, "Accept": "application/json"})

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        self.rate_limiter.wait()
        started = time.monotonic()
        resp = self.session.get(url, params=params, timeout=self.timeout_s)
        elapsed_ms = int((time.monotonic() - started) * 1000)
        if resp.status_code != 200:
            log.warning(kv(event="http_error", url=resp.url, status=resp.status_code, elapsed_ms=elapsed_ms))
            resp.raise_for_status()
        log.debug(kv(event="http_ok", url=resp.url, elapsed_ms=elapsed_ms, bytes=len(resp.content)))
        return resp.json()

    def schedule(self, season: int, game_types: list[str], team_id: int | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {"sportId": 1, "season": season, "gameType": ",".join(game_types)}
        if team_id is not None:
            params["teamId"] = team_id
        return self._get("/api/v1/schedule", params=params)

    def game_feed(self, game_pk: int) -> dict[str, Any]:
        return self._get(f"/api/v1.1/game/{int(game_pk)}/feed/live")


def iter_schedule_games(schedule_payload: dict[str, Any]):
    """Yield ``(schedule_date, game_dict)`` for every listing in a schedule payload."""
    for date_block in schedule_payload.get("dates", []) or []:
        for game in date_block.get("games", []) or []:
            yield date_block.get("date"), game


def is_final_listing(game: dict[str, Any]) -> bool:
    """True only for games that were actually played to completion.

    ``abstractGameState`` is "Final" for postponed games too, so it cannot be
    used; ``codedGameState == "F"`` covers Final and Completed Early only.
    """
    return (game.get("status") or {}).get("codedGameState") == "F"
