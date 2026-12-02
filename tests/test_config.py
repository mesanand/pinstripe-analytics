from pathlib import Path

from pinstripe.config import REPO_ROOT, load_settings


def test_default_config_loads_and_resolves_paths():
    s = load_settings(REPO_ROOT / "config" / "pipeline.yaml", environ={})
    assert s.focus_team_id == 147
    assert s.warehouse_path.is_absolute()
    assert s.warehouse_path.is_relative_to(REPO_ROOT)
    assert s.ingest["game_types"] == ["R"]


def test_env_overrides_are_typed(tmp_path):
    s = load_settings(
        REPO_ROOT / "config" / "pipeline.yaml",
        environ={
            "PINSTRIPE__WAREHOUSE__PATH": str(tmp_path / "x.duckdb"),
            "PINSTRIPE__INGEST__SEASONS": "[2024]",
            "PINSTRIPE__INGEST__MAX_WORKERS": "2",
            "UNRELATED": "ignored",
        },
    )
    assert s.warehouse_path == Path(tmp_path / "x.duckdb")
    assert s.ingest["seasons"] == [2024]
    assert s.ingest["max_workers"] == 2
