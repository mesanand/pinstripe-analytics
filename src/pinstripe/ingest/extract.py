"""Extract step: API -> landing zone (gzipped JSON). Idempotent and resumable."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

from pinstripe.config import Settings
from pinstripe.ingest import landing
from pinstripe.ingest.mlb_client import MlbStatsClient, is_final_listing, iter_schedule_games
from pinstripe.ingest.trim import trim_feed
from pinstripe.logging_utils import get_logger, kv

log = get_logger(__name__)


@dataclass
class ExtractSummary:
    requested: int = 0
    downloaded: int = 0
    skipped_existing: int = 0
    failed: list[tuple[int, str]] = field(default_factory=list)


def build_client(settings: Settings) -> MlbStatsClient:
    cfg = settings.ingest
    return MlbStatsClient(
        base_url=cfg["base_url"],
        timeout_s=cfg.get("timeout_s", 30),
        max_retries=cfg.get("max_retries", 5),
        min_request_interval_s=cfg.get("min_request_interval_s", 0.15),
        user_agent=cfg.get("user_agent", "pinstripe-analytics/0.1"),
    )


def extract_schedules(settings: Settings, client: MlbStatsClient, seasons: list[int] | None = None) -> list[tuple[int, int]]:
    """Download one schedule per season; return de-duplicated (season, game_pk) of completed games.

    Schedules are always re-fetched (one cheap call per season) because they
    change while a season is in progress.
    """
    cfg = settings.ingest
    seasons = seasons or list(cfg["seasons"])
    game_types = list(cfg.get("game_types", ["R"]))
    final_games: dict[int, int] = {}
    for season in seasons:
        payload = client.schedule(season=season, game_types=game_types, team_id=cfg.get("team_id"))
        path = landing.schedule_path(settings.landing_dir, season, game_types)
        landing.write_json_gz(path, payload)
        listings = 0
        for _, game in iter_schedule_games(payload):
            listings += 1
            if is_final_listing(game):
                final_games[int(game["gamePk"])] = int(season)
        log.info(kv(event="schedule_extracted", season=season, listings=listings, path=path))
    return sorted((s, pk) for pk, s in final_games.items())


def _fetch_one(client: MlbStatsClient, settings: Settings, season: int, game_pk: int) -> None:
    feed = client.game_feed(game_pk)
    if not settings.ingest.get("store_full_payload", True):
        feed = trim_feed(feed)
    landing.write_json_gz(landing.feed_path(settings.landing_dir, season, game_pk), feed)


def extract_feeds(
    settings: Settings,
    client: MlbStatsClient,
    games: list[tuple[int, int]],
    refresh: bool = False,
) -> ExtractSummary:
    """Download game feeds for completed games, skipping ones already landed."""
    summary = ExtractSummary(requested=len(games))
    todo = []
    for season, game_pk in games:
        if not refresh and landing.feed_path(settings.landing_dir, season, game_pk).exists():
            summary.skipped_existing += 1
        else:
            todo.append((season, game_pk))
    log.info(kv(event="feed_extract_start", requested=len(games), todo=len(todo), skipped=summary.skipped_existing))

    workers = max(1, int(settings.ingest.get("max_workers", 4)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_fetch_one, client, settings, s, pk): pk for s, pk in todo}
        for i, fut in enumerate(as_completed(futures), start=1):
            pk = futures[fut]
            try:
                fut.result()
                summary.downloaded += 1
            except Exception as exc:  # one bad game must not abort a 12k-game backfill
                summary.failed.append((pk, repr(exc)))
                log.warning(kv(event="feed_failed", game_pk=pk, error=repr(exc)))
            if i % 250 == 0:
                log.info(kv(event="feed_extract_progress", done=i, total=len(todo), failed=len(summary.failed)))
    log.info(kv(event="feed_extract_done", downloaded=summary.downloaded, failed=len(summary.failed)))
    return summary
