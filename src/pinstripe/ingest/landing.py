"""Landing zone layout: immutable, gzipped API responses partitioned Hive-style.

    {landing}/mlb/schedule/season=2024/schedule_2024_R.json.gz
    {landing}/mlb/game_feed/season=2024/game_pk=746418.json.gz
    {landing}/retrosheet/gamelogs/gl2024.txt

The landing zone is the replay source of truth: the warehouse can always be
rebuilt from it without re-hitting the API.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any


def schedule_path(landing_dir: Path, season: int, game_types: list[str]) -> Path:
    tag = "-".join(sorted(game_types))
    return landing_dir / "mlb" / "schedule" / f"season={season}" / f"schedule_{season}_{tag}.json.gz"


def feed_path(landing_dir: Path, season: int, game_pk: int) -> Path:
    return landing_dir / "mlb" / "game_feed" / f"season={season}" / f"game_pk={int(game_pk)}.json.gz"


def write_json_gz(path: Path, payload: dict[str, Any]) -> None:
    """Atomic write: a crash mid-download never leaves a truncated file behind."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gz:
            gz.write(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def read_json_gz(path: Path) -> dict[str, Any]:
    with gzip.open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def list_feed_files(landing_dir: Path, seasons: list[int] | None = None) -> list[Path]:
    root = landing_dir / "mlb" / "game_feed"
    if not root.exists():
        return []
    files = sorted(root.glob("season=*/game_pk=*.json.gz"))
    if seasons is not None:
        wanted = {f"season={s}" for s in seasons}
        files = [f for f in files if f.parent.name in wanted]
    return files


def list_schedule_files(landing_dir: Path) -> list[Path]:
    root = landing_dir / "mlb" / "schedule"
    return sorted(root.glob("season=*/schedule_*.json.gz")) if root.exists() else []


def season_from_partition(path: Path) -> int:
    return int(path.parent.name.split("=", 1)[1])
